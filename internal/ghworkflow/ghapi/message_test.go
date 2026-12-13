package ghapi_test

// Regression tests for #265 (and #254 residual C): every remote-supplied message the
// client relays is sanitized, valid UTF-8, and bounded to the documented budget of 200
// bytes plus the 3-byte ellipsis. Each case would pass unbounded text through if the
// bound it names were removed.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

const (
	// messageBudget is maxMessageBytes; the cut appends ellipsis, so a bounded message is
	// at most messageBudget+len(ellipsis) bytes.
	messageBudget = 200
	ellipsis      = "…"
	mergeSHA      = "0123456789abcdef0123456789abcdef01234567"
)

func jsonMessage(t *testing.T, message string) string {
	t.Helper()
	body, err := json.Marshal(map[string]string{"message": message})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	return string(body)
}

// apiErrorMessage serves body as a 403 on the issue-types read and returns the relayed
// APIError.Message.
func apiErrorMessage(t *testing.T, body string) string {
	t.Helper()
	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"GET " + typesPath: {Status: http.StatusForbidden, Body: body},
	}}
	_, err := newClient(t, transport).ListIssueTypes(context.Background(), "L3DigitalNet")
	var apiErr *ghapi.APIError
	if !errors.As(err, &apiErr) {
		t.Fatalf("ListIssueTypes() error = %v, want an *ghapi.APIError", err)
	}
	return apiErr.Message
}

func assertBounded(t *testing.T, got string) {
	t.Helper()
	if len(got) > messageBudget+len(ellipsis) {
		t.Errorf("message is %d bytes, want at most %d: %q", len(got), messageBudget+len(ellipsis), got)
	}
	if !utf8.ValidString(got) {
		t.Errorf("message is not valid UTF-8: %q", got)
	}
}

func TestAPIMessageBoundsTheJSONBranch(t *testing.T) {
	t.Parallel()

	got := apiErrorMessage(t, jsonMessage(t, strings.Repeat("a", 5000)))
	if want := strings.Repeat("a", messageBudget) + ellipsis; got != want {
		t.Errorf("Message = %q (%d bytes), want exactly the 200-byte budget plus the ellipsis", got, len(got))
	}
}

// A 3-byte rune at bytes 199-201 straddles the cut, so only the back-up loop keeps the
// result valid UTF-8. A run of 2-byte `é` would land exactly on byte 200 and never
// exercise it; that case is pinned separately so the two are not confused.
func TestAPIMessageCutBacksUpToARuneBoundary(t *testing.T) {
	t.Parallel()

	straddling := strings.Repeat("a", messageBudget-1) + strings.Repeat("€", 10)
	got := apiErrorMessage(t, jsonMessage(t, straddling))
	if want := strings.Repeat("a", messageBudget-1) + ellipsis; got != want {
		t.Errorf("Message = %q, want the straddling rune dropped whole", got)
	}
	assertBounded(t, got)

	aligned := apiErrorMessage(t, jsonMessage(t, strings.Repeat("é", 300)))
	if want := strings.Repeat("é", messageBudget/2) + ellipsis; aligned != want {
		t.Errorf("Message = %q, want 100 whole runes of é plus the ellipsis", aligned)
	}
	assertBounded(t, aligned)
}

func TestAPIMessageBoundsTheNonJSONBranch(t *testing.T) {
	t.Parallel()

	page := "<html>" + strings.Repeat("<p>proxy error</p>", 500) + "</html>"
	got := apiErrorMessage(t, page)
	if want := page[:messageBudget] + ellipsis; got != want {
		t.Errorf("Message = %q, want the first 200 bytes plus the ellipsis", got)
	}
}

// A non-JSON body is the one source that is not decoded by encoding/json, so it is the
// one that can carry bytes that are not UTF-8 at all.
func TestAPIMessageReplacesInvalidUTF8InANonJSONBody(t *testing.T) {
	t.Parallel()

	got := apiErrorMessage(t, "bad gateway \xff\xfe from \x1b[31mproxy")
	if want := "bad gateway � from �[31mproxy"; got != want {
		t.Errorf("Message = %q, want %q", got, want)
	}
	assertBounded(t, got)

	// The invalid byte sits right at the cut, where the back-up loop alone would keep it.
	long := strings.Repeat("a", messageBudget-1) + "\xff" + strings.Repeat("b", 100)
	got = apiErrorMessage(t, long)
	assertBounded(t, got)
	if strings.Contains(got, "\xff") {
		t.Errorf("Message = %q, want the invalid byte replaced", got)
	}
}

func TestGraphQLErrorIsBoundedPerMessageCountAndTotal(t *testing.T) {
	t.Parallel()

	const reported = 50
	errs := make([]map[string]string, reported)
	for i := range errs {
		errs[i] = map[string]string{"type": "FORBIDDEN", "message": fmt.Sprintf("%02d %s", i, strings.Repeat("x", 1000))}
	}
	body, err := json.Marshal(map[string]any{"data": nil, "errors": errs})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"POST /graphql": {Status: http.StatusOK, Body: string(body)},
	}}

	err = newClient(t, transport).MarkPullRequestReady(context.Background(), "PR_kwABC")
	var gqlErr *ghapi.GraphQLError
	if !errors.As(err, &gqlErr) {
		t.Fatalf("MarkPullRequestReady() error = %v, want a *ghapi.GraphQLError", err)
	}
	const maxErrors = 5
	if len(gqlErr.Messages) != maxErrors || gqlErr.Omitted != reported-maxErrors {
		t.Errorf("kept %d messages and omitted %d, want %d and %d",
			len(gqlErr.Messages), gqlErr.Omitted, maxErrors, reported-maxErrors)
	}
	for _, message := range gqlErr.Messages {
		assertBounded(t, message)
	}
	// The whole relayed line: prefix, five bounded messages and their separators, and
	// the omitted-count suffix. 50 unbounded errors would be ~50 KB.
	text := err.Error()
	limit := len("the GitHub GraphQL API returned errors: ") +
		maxErrors*(messageBudget+len(ellipsis)) + (maxErrors-1)*len("; ") + len(" (and 45 more)")
	if len(text) > limit {
		t.Errorf("Error() is %d bytes, want at most %d", len(text), limit)
	}
	if !strings.HasSuffix(text, " (and 45 more)") {
		t.Errorf("Error() = %q, want the omitted count reported", text)
	}
}

// #265: a 2xx `merged: false` carries GitHub's reason in `message`, which mutate relays
// into a step and the error printed to stderr.
func TestMergeResultMessageIsBounded(t *testing.T) {
	t.Parallel()

	body, err := json.Marshal(map[string]any{
		"sha": "", "merged": false, "message": "\x1b[2J" + strings.Repeat("m", 5000),
	})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"PUT /repos/L3DigitalNet/project-standards/pulls/7/merge": {Status: http.StatusOK, Body: string(body)},
	}}

	result, err := newClient(t, transport).MergePullRequest(context.Background(),
		"L3DigitalNet", "project-standards", 7, ghapi.MergeMethodSquash, mergeSHA, "", "")
	if err != nil {
		t.Fatalf("MergePullRequest() error = %v, want nil", err)
	}
	if result.Merged {
		t.Fatal("Merged = true, want false")
	}
	assertBounded(t, result.Message)
	if strings.Contains(result.Message, "\x1b") {
		t.Errorf("Message = %q, want the escape sequence encoded", result.Message)
	}
}
