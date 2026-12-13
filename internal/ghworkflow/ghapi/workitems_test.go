package ghapi_test

import (
	"context"
	"errors"
	"io"
	"net/http"
	"slices"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

// #261: the expected app of a required check is decoded from both authorities — classic
// protection's `checks[].app_id` and a ruleset's `integration_id` — and a context both
// require is kept once per authority. Through payload 1.10 only the bare context names
// were decoded, so an app pin could never be honored.
func TestBranchEnforcementDecodesRequiredCheckApps(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name       string
		rules      string
		protection string
		want       []ghapi.RequiredCheck
	}{
		{
			name:       "classic checks carry app_id; null is unpinned",
			rules:      `[]`,
			protection: `{"required_status_checks":{"contexts":["a","b"],"checks":[{"context":"a","app_id":15368},{"context":"b","app_id":null}]}}`,
			want:       []ghapi.RequiredCheck{{Context: "a", AppID: 15368}, {Context: "b"}},
		},
		{
			name:       "classic contexts alone are unpinned",
			rules:      `[]`,
			protection: `{"required_status_checks":{"contexts":["a"]}}`,
			want:       []ghapi.RequiredCheck{{Context: "a"}},
		},
		{
			name: "ruleset integration_id pins; both authorities kept",
			rules: `[{"type":"required_status_checks","parameters":{"required_status_checks":[
				{"context":"a","integration_id":4242},{"context":"c"}]}}]`,
			protection: `{"required_status_checks":{"checks":[{"context":"a","app_id":15368}]}}`,
			want: []ghapi.RequiredCheck{
				{Context: "a", AppID: 4242}, {Context: "c"}, {Context: "a", AppID: 15368},
			},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
				"GET " + repoRoot + "/rules/branches/main":      {Status: http.StatusOK, Body: tc.rules},
				"GET " + repoRoot + "/branches/main/protection": {Status: http.StatusOK, Body: tc.protection},
			}}
			evidence, err := newClient(t, transport).GetBranchEnforcement(context.Background(),
				"L3DigitalNet", "example-repo", "main")
			if err != nil {
				t.Fatalf("GetBranchEnforcement() error = %v", err)
			}
			if !slices.Equal(evidence.RequiredChecks, tc.want) {
				t.Errorf("RequiredChecks = %+v, want %+v", evidence.RequiredChecks, tc.want)
			}
			if len(evidence.RequiredStatusChecks) != len(tc.want) {
				t.Errorf("RequiredStatusChecks = %v, want one name per requirement", evidence.RequiredStatusChecks)
			}
		})
	}
}

// pageTwoTransport answers page one of the check-runs read and fails page two with fail.
type pageTwoTransport struct {
	page2 func() (*http.Response, error)
}

func (p pageTwoTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.URL.Query().Get("page") == "2" {
		return p.page2()
	}
	next := "https://api.github.test" + checksPath + "?per_page=100&page=2"
	header := http.Header{"Content-Type": {"application/json"}, "Link": {`<` + next + `>; rel="next"`}}
	return &http.Response{StatusCode: http.StatusOK, Header: header, Request: req,
		Body: io.NopCloser(strings.NewReader(`{"total_count":2,"check_runs":[{"id":1,"name":"a",
			"status":"completed","conclusion":"success","app":{"id":4242,"slug":"x"}}]}`))}, nil
}

// A later-page failure is a truncated read AND keeps its own class, so callers matching
// ErrUnauthorized, ErrRateLimited or a context error still recognize it (round 3, EV9).
// Only a 404 is flattened: it must not read as "the resource does not exist".
func TestLaterPageFailureKeepsItsErrorClass(t *testing.T) {
	t.Parallel()

	status := func(code int, header http.Header) func() (*http.Response, error) {
		return func() (*http.Response, error) {
			if header == nil {
				header = http.Header{}
			}
			header.Set("Content-Type", "application/json")
			return &http.Response{StatusCode: code, Header: header,
				Body: io.NopCloser(strings.NewReader(`{"message":"no"}`))}, nil
		}
	}
	rateLimited := http.Header{"Retry-After": {"0"}, "X-Ratelimit-Remaining": {"0"}}
	for _, tc := range []struct {
		name  string
		page2 func() (*http.Response, error)
		want  error
	}{
		{"unauthorized", status(http.StatusUnauthorized, nil), ghapi.ErrUnauthorized},
		{"rate limited", status(http.StatusForbidden, rateLimited), ghapi.ErrRateLimited},
		{"canceled", func() (*http.Response, error) { return nil, context.Canceled }, context.Canceled},
		{"deadline", func() (*http.Response, error) { return nil, context.DeadlineExceeded }, context.DeadlineExceeded},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, err := newClient(t, pageTwoTransport{page2: tc.page2}).ListCheckRunsForRef(
				context.Background(), "L3DigitalNet", "example-repo", "abc123")
			if !errors.Is(err, ghapi.ErrPaginationTruncated) || !errors.Is(err, tc.want) {
				t.Errorf("error = %v, want both ErrPaginationTruncated and %v", err, tc.want)
			}
		})
	}

	t.Run("not found is flattened", func(t *testing.T) {
		t.Parallel()
		_, err := newClient(t, pageTwoTransport{page2: status(http.StatusNotFound, nil)}).ListCheckRunsForRef(
			context.Background(), "L3DigitalNet", "example-repo", "abc123")
		var apiErr *ghapi.APIError
		if !errors.Is(err, ghapi.ErrPaginationTruncated) || errors.As(err, &apiErr) {
			t.Errorf("error = %v, want ErrPaginationTruncated with no reachable APIError", err)
		}
	})
}
