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
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
)

const (
	// messageBudget is the shared table's message budget, not a copy of it: a relay site
	// that drifted to a private constant would disagree with these expectations as soon
	// as the table changed. The cut appends ellipsis, so a bounded message is at most
	// messageBudget+len(ellipsis) bytes.
	messageBudget = safetext.MessageBytes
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

// TX12: pinned to the shared helper and the shared budget, not to a restatement of their
// arithmetic: each input is relayed exactly as safetext.Bound renders it at
// safetext.MessageBytes. A byte-identical private copy of the helper cannot be told apart
// by behavior; what this catches is a relay site drifting from the table — its own
// budget, its own cut, or an encoder other than the shared one.
func TestAPIMessageIsTheSharedBoundOfTheJSONMessage(t *testing.T) {
	t.Parallel()

	for _, message := range []string{
		strings.Repeat("a", 5000),
		"denied \u200f" + strings.Repeat("r", 400),
		strings.Repeat("a", messageBudget-1) + strings.Repeat("€", 10),
	} {
		got := apiErrorMessage(t, jsonMessage(t, message))
		if want := safetext.Bound(message, safetext.MessageBytes); got != want {
			t.Errorf("Message = %q, want safetext.Bound's %q", got, want)
		}
	}
	got := apiErrorMessage(t, jsonMessage(t, strings.Repeat("a", 5000)))
	if want := strings.Repeat("a", messageBudget) + ellipsis; got != want {
		t.Errorf("Message = %q (%d bytes), want exactly the budget plus the ellipsis", got, len(got))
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

	// The non-JSON branch goes through the same helper.
	body := "proxy \u200e" + strings.Repeat("x", messageBudget-8) + strings.Repeat("€", 10)
	if got, want := apiErrorMessage(t, body), safetext.Bound(body, safetext.MessageBytes); got != want {
		t.Errorf("non-JSON Message = %q, want safetext.Bound's %q", got, want)
	}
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

// #265 B5: the untyped branch is bounded on its own path — every fixture above carries a
// type, so removing this branch's bound would otherwise go unnoticed.
func TestGraphQLUntypedErrorIsBounded(t *testing.T) {
	t.Parallel()

	body, err := json.Marshal(map[string]any{"data": nil, "errors": []map[string]string{
		{"message": "\x1b[2J" + strings.Repeat("u", 5000)},
	}})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"POST /graphql": {Status: http.StatusOK, Body: string(body)},
	}}
	err = newClient(t, transport).MarkPullRequestReady(context.Background(), "PR_kwABC")
	var gqlErr *ghapi.GraphQLError
	if !errors.As(err, &gqlErr) || len(gqlErr.Messages) != 1 {
		t.Fatalf("MarkPullRequestReady() error = %v, want one GraphQL error", err)
	}
	if want := "�[2J" + strings.Repeat("u", messageBudget-len("�[2J")) + ellipsis; gqlErr.Messages[0] != want {
		t.Errorf("message = %q, want the encoded prefix cut to the budget", gqlErr.Messages[0])
	}
}

// The cap keeps the first errors GitHub reported, in its order: the first is usually the
// cause and the rest its consequences.
func TestGraphQLErrorKeepsTheFirstMessagesInOrder(t *testing.T) {
	t.Parallel()

	errs := make([]map[string]string, 8)
	for i := range errs {
		errs[i] = map[string]string{"message": fmt.Sprintf("error %d", i)}
	}
	body, err := json.Marshal(map[string]any{"data": nil, "errors": errs})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"POST /graphql": {Status: http.StatusOK, Body: string(body)},
	}}
	err = newClient(t, transport).MarkPullRequestReady(context.Background(), "PR_kwABC")
	want := "the GitHub GraphQL API returned errors: error 0; error 1; error 2; error 3; error 4 (and 3 more)"
	if err == nil || err.Error() != want {
		t.Errorf("error = %v, want %q", err, want)
	}
}

// A GraphQLError assembled outside the client still renders within budget, because
// Error() re-applies both bounds instead of trusting its fields.
func TestGraphQLErrorRenderingIsBoundedForAnyValue(t *testing.T) {
	t.Parallel()

	messages := make([]string, 40)
	for i := range messages {
		messages[i] = strings.Repeat("z", 3000)
	}
	text := (&ghapi.GraphQLError{Messages: messages}).Error()
	if !strings.HasSuffix(text, " (and 35 more)") {
		t.Errorf("Error() does not report the 35 messages past the cap: %q", text[len(text)-40:])
	}
	if limit := 64 + 5*(messageBudget+len(ellipsis)+2) + 16; len(text) > limit {
		t.Errorf("Error() is %d bytes, want at most %d", len(text), limit)
	}
}

// #265 B3: a rejected login is echoed in the refusal, and the value is by definition not
// a valid login — a hostile /user answer can be any length and carry any bytes.
func TestRejectedLoginIsBoundedInTheRefusal(t *testing.T) {
	t.Parallel()

	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"GET /user": {Status: http.StatusOK, Body: jsonLogin(t, "x\nFORGED "+strings.Repeat("l", 5000))},
	}}
	_, err := newClient(t, transport).AuthenticatedLogin(context.Background())
	if !errors.Is(err, ghapi.ErrInvalidIdentity) {
		t.Fatalf("AuthenticatedLogin() error = %v, want ErrInvalidIdentity", err)
	}
	if text := err.Error(); len(text) > 400 || strings.Contains(text, "\n") {
		t.Errorf("refusal is %d bytes or carries a newline: %q", len(text), text)
	}
}

func jsonLogin(t *testing.T, login string) string {
	t.Helper()
	body, err := json.Marshal(map[string]string{"login": login})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	return string(body)
}

// #265 B3: a refused or unusable pagination link is quoted in the error, and the Link
// header is server-controlled text of any length.
func TestPaginationLinkIsBoundedInTheRefusal(t *testing.T) {
	t.Parallel()

	for name, target := range map[string]string{
		"off origin": "https://exfiltrate.test/" + strings.Repeat("p", 5000),
		// url.Parse's own error quotes the whole input; only its cause may be relayed.
		"unparsable": "https://api.github.test/%zz" + strings.Repeat("p", 5000),
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
				"GET " + typesPath: {Status: http.StatusOK, Body: "[]",
					Header: http.Header{"Link": []string{"<" + target + `>; rel="next"`}}},
			}}
			_, err := newClient(t, transport).ListIssueTypes(context.Background(), "L3DigitalNet")
			if err == nil {
				t.Fatal("ListIssueTypes() = nil, want the pagination link refused")
			}
			if text := err.Error(); len(text) > 500 {
				t.Errorf("error is %d bytes, want the link bounded: %q", len(text), text[:120])
			}
		})
	}
}

// APIError.URL can be a server-supplied pagination link; Error() bounds it for display
// while the field keeps the original for any caller that inspects it.
func TestAPIErrorURLIsBoundedForDisplay(t *testing.T) {
	t.Parallel()

	long := "https://api.github.test/next?" + strings.Repeat("q", 5000)
	apiErr := &ghapi.APIError{Status: http.StatusForbidden, URL: long, Message: "denied"}
	if text := apiErr.Error(); len(text) > 300 {
		t.Errorf("Error() is %d bytes, want the URL bounded", len(text))
	}
	if apiErr.URL != long {
		t.Error("Error() altered the URL field, which must keep the original")
	}
	reqErr := &ghapi.RequestError{Method: http.MethodPatch, Status: http.StatusForbidden, URL: long, Message: "denied"}
	if text := reqErr.Error(); len(text) > 300 {
		t.Errorf("RequestError.Error() is %d bytes, want the URL bounded", len(text))
	}
}
