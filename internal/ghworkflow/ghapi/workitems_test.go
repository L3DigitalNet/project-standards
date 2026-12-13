package ghapi_test

import (
	"context"
	"net/http"
	"slices"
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
