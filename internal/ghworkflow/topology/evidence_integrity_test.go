package topology_test

// #261 round 2 regression suite (verification findings E1-E8). Every case drives the real
// loader and engine through the fake transport; each one cleared, or changed verdict with
// input order, at cdd73a75. The rule they pin: evidence the tool cannot classify, or a
// read whose completeness it cannot prove, never clears a requirement.

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/topology"
)

func ok(body string) ghtest.Response { return ghtest.Response{Status: http.StatusOK, Body: body} }

var (
	checksRoute   = repoPath + "/commits/" + headSHA + "/check-runs"
	statusRoute   = repoPath + "/commits/" + headSHA + "/status"
	workflowRoute = repoPath + "/actions/runs"
	// newerPass and olderFail are one workflow's runs on the head; the newer success is
	// current whenever both are eligible.
	newerPass = actionsRun(20, "success", "2026-09-30T11:00:00Z", 2, 200)
	olderFail = actionsRun(10, "failure", "2026-09-30T10:00:00Z", 1, 100)
	bothPR    = []workflowRun{
		{200, branchPolicyWorkflow, 2, "pull_request"},
		{100, branchPolicyWorkflow, 1, "pull_request"},
	}
)

func status(id int64, state, created string) map[string]any {
	out := map[string]any{"id": id, "context": "Branch policy", "state": state}
	if created != "" {
		out["created_at"] = created
	}
	return out
}

// TestRound2EvidenceIntegrity covers the cases with a domain verdict.
func TestRound2EvidenceIntegrity(t *testing.T) {
	t.Parallel()

	unpinned := []requirement{{"Branch policy", 0}}
	cases := []struct {
		name string
		f    fixture
		want []string
	}{
		{
			// E1: a 200 `null` rules list once read as "known, nothing required".
			name: "E1 rules endpoint answering null is unknown enforcement",
			f: fixture{runs: []run{newerPass}, workflows: bothPR, classic: pinnedBranchPolicy,
				routes: map[string]ghtest.Response{"GET " + repoPath + "/rules/branches/main": ok("null")}},
			want: []string{"GHW-PR-MERGE-ENFORCEMENT-UNKNOWN"},
		},
		{
			name: "E1 protection endpoint answering null is unknown enforcement",
			f: fixture{runs: []run{olderFail}, workflows: bothPR,
				routes: map[string]ghtest.Response{"GET " + repoPath + "/branches/main/protection": ok("null")}},
			want: []string{"GHW-PR-MERGE-ENFORCEMENT-UNKNOWN"},
		},
		{
			// E2: a context only in `contexts` was dropped once `checks` was non-empty.
			name: "E2 classic contexts and checks are unioned",
			f: fixture{
				runs: []run{newerPass, {id: 30, name: "lint", status: "completed", conclusion: "failure",
					started: "2026-09-30T11:00:00Z", app: 4242, slug: "external-ci", suite: 9}},
				workflows: bothPR,
				routes: map[string]ghtest.Response{"GET " + repoPath + "/branches/main/protection": ok(
					`{"required_status_checks":{"contexts":["Branch policy","lint"],
					"checks":[{"context":"Branch policy","app_id":15368}]}}`)},
			},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// E4: the same run observed queued and then successful across overlapping pages.
			// The not-yet-passing observation wins in either page order (orders() below).
			name: "E4 one run id seen pending and passing resolves to pending",
			f: fixture{
				runs:      []run{actionsRun(20, "", "", 2, 200), newerPass},
				workflows: bothPR, classic: pinnedBranchPolicy, pageSplit: 1, advertise: 1,
			},
			want: []string{"GHW-PR-MERGE-CHECK-PENDING"},
		},
		{
			// E4: two records claim suite 2 with different events; neither may decide.
			name: "E4 conflicting workflow records for one suite classify nothing (dispatch last)",
			f: fixture{runs: []run{newerPass, olderFail}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{
					{200, branchPolicyWorkflow, 2, "pull_request"},
					{201, branchPolicyWorkflow, 2, "workflow_dispatch"},
					{100, branchPolicyWorkflow, 1, "pull_request"},
				}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "E4 conflicting workflow records for one suite classify nothing (dispatch first)",
			f: fixture{runs: []run{newerPass, olderFail}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{
					{201, branchPolicyWorkflow, 2, "workflow_dispatch"},
					{200, branchPolicyWorkflow, 2, "pull_request"},
					{100, branchPolicyWorkflow, 1, "pull_request"},
				}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// E5: an Actions success whose workflow run cannot be identified is
			// indistinguishable from a dispatch and cannot satisfy a pin.
			name: "E5 Actions run with no workflow record is not eligible",
			f: fixture{runs: []run{{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
				started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 2}},
				classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "E5 Actions run whose workflow lookup 404s is not eligible",
			f: fixture{runs: []run{newerPass}, classic: pinnedBranchPolicy,
				routes: map[string]ghtest.Response{"GET " + workflowRoute: {Status: http.StatusNotFound, Body: `{}`}}},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "E5 workflow record with no event is not eligible",
			f: fixture{runs: []run{newerPass}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{{200, branchPolicyWorkflow, 2, ""}}},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			// workflow_id 0 is an unknown producer: it must not merge two unrelated runs
			// into one producer where the newer one supersedes.
			name: "E5 workflow_id zero is an unknown producer, never a shared one",
			f: fixture{runs: []run{newerPass, olderFail}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{{200, 0, 2, "pull_request"}, {100, 0, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			// E6: the comparator was non-transitive; with A dated latest failing and B
			// undated success, the order once decided. Undated never wins; disagreement is
			// ambiguous in every order.
			name: "E6 undated status disagreeing with the latest dated one is ambiguous (A,B,C)",
			f: fixture{classic: unpinned, statuses: []map[string]any{
				status(1, "failure", "2026-09-30T12:00:00Z"), status(2, "success", ""),
				status(3, "success", "2026-09-30T11:00:00Z")}},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "E6 undated status disagreeing with the latest dated one is ambiguous (B,C,A)",
			f: fixture{classic: unpinned, statuses: []map[string]any{
				status(2, "success", ""), status(3, "success", "2026-09-30T11:00:00Z"),
				status(1, "failure", "2026-09-30T12:00:00Z")}},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "E6 statuses tied on time with different states are ambiguous",
			f: fixture{classic: unpinned, statuses: []map[string]any{
				status(9, "success", "2026-09-30T12:00:00Z"), status(1, "failure", "2026-09-30T12:00:00Z")}},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			// A status state outside GitHub's vocabulary was selected as failing and then
			// projected with a conclusion the engine accepts.
			name: "E6 unrecognized status state blocks",
			f: fixture{classic: unpinned, statuses: []map[string]any{
				status(1, "neutral", "2026-09-30T12:00:00Z")}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// E7: GitHub's zero time is "not started", not "the oldest run".
			name: "E7 zero started_at on a queued run blocks as pending",
			f: fixture{runs: []run{
				{id: 30, name: "Branch policy", status: "queued", started: "0001-01-01T00:00:00Z",
					app: actionsApp, slug: "github-actions", suite: 3, wfRun: 300},
				olderFail,
			}, classic: pinnedBranchPolicy, workflows: []workflowRun{
				{300, branchPolicyWorkflow, 3, "pull_request"}, {100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-PENDING"},
		},
		{
			// E7: an unmatched suite plus a job URL naming another repository's run 200 must
			// not borrow run 200's workflow and supersede the failure.
			name: "E7 job URL from another repository associates nothing",
			f: fixture{runs: []run{
				{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
					started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 7,
					url: "https://github.test/someone/else/actions/runs/200/job/20"},
				olderFail,
			}, classic: pinnedBranchPolicy, workflows: []workflowRun{
				{200, branchPolicyWorkflow, 99, "pull_request"}, {100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "E7 job URL on another host associates nothing",
			f: fixture{runs: []run{
				{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
					started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 7,
					url: "https://evil.test/L3DigitalNet/example-repo/actions/runs/200/job/20"},
				olderFail,
			}, classic: pinnedBranchPolicy, workflows: []workflowRun{
				{200, branchPolicyWorkflow, 99, "pull_request"}, {100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// The legitimate fallback still works: a same-repository job URL ties a re-run
			// attempt whose suite the workflow-runs list does not name.
			name: "E7 same-repository job URL still associates a re-run attempt",
			f: fixture{runs: []run{
				{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
					started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 7, wfRun: 200},
				olderFail,
			}, classic: pinnedBranchPolicy, workflows: []workflowRun{
				{200, branchPolicyWorkflow, 99, "pull_request"}, {100, branchPolicyWorkflow, 1, "pull_request"}}},
		},
	}

	for _, tc := range cases {
		for order, runs := range orders(tc.f.runs) {
			t.Run(tc.name+"/"+order, func(t *testing.T) {
				t.Parallel()
				f := tc.f
				f.runs = runs
				gate, transport, err := loadMerge(t, f, 137, nil)
				if err != nil {
					t.Fatalf("LoadWith() error = %v", err)
				}
				if got := checkFindings(gate); !slices.Equal(got, tc.want) {
					t.Errorf("findings = %v, want %v\nrequests: %v", got, tc.want, paths(transport))
				}
			})
		}
	}
}

// TestRound2IncompleteReadsAreOperationalErrors pins E1 (comments) and E3: a read whose
// completeness cannot be proven returns an error — no verdict at all — never "no evidence".
func TestRound2IncompleteReadsAreOperationalErrors(t *testing.T) {
	t.Parallel()

	failingStatus := `{"state":"failure","total_count":2,"statuses":[{"id":1,"context":"Branch policy","state":"failure","created_at":"2026-09-30T12:00:00Z"}]}`
	runPage := func(total string, ids ...int) string {
		body := `{` + total + `"check_runs":[`
		for i, id := range ids {
			if i > 0 {
				body += ","
			}
			body += fmt.Sprintf(`{"id":%d,"name":"Branch policy","status":"completed","conclusion":"success",
				"started_at":"2026-09-30T11:00:00Z","app":{"id":4242,"slug":"external-ci"},"check_suite":{"id":%d}}`, id, id)
		}
		return body + `]}`
	}
	external := []requirement{{"Branch policy", 4242}}

	for _, tc := range []struct {
		name string
		f    fixture
	}{
		{
			// The failing status on page one once vanished when page two answered 404.
			name: "E3 a 404 on a later status page",
			f: fixture{classic: external, runs: []run{{id: 5, name: "Branch policy", status: "completed",
				conclusion: "success", started: "2026-09-30T11:00:00Z", app: 4242, slug: "external-ci", suite: 5}},
				pages: map[string][]ghtest.Response{statusRoute: {
					ok(failingStatus), {Status: http.StatusNotFound, Body: `{"message":"Not Found"}`}}}},
		},
		{
			name: "E3 a check-runs page with no total_count",
			f: fixture{classic: external,
				pages: map[string][]ghtest.Response{checksRoute: {ok(runPage("", 5))}}},
		},
		{
			name: "E3 a total_count that changes between pages",
			f: fixture{classic: external,
				pages: map[string][]ghtest.Response{checksRoute: {
					ok(runPage(`"total_count":1,`, 5)), ok(runPage(`"total_count":3,`, 6))}}},
		},
		{
			name: "E3 a check run with no id",
			f: fixture{classic: external,
				pages: map[string][]ghtest.Response{checksRoute: {ok(runPage(`"total_count":1,`, 0))}}},
		},
		{
			name: "E1 a status list answering null",
			f: fixture{classic: external,
				routes: map[string]ghtest.Response{"GET " + statusRoute: ok("null")}},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			gate, transport, err := loadMerge(t, tc.f, 137, nil)
			if err == nil {
				t.Fatalf("LoadWith() returned findings %v and no error; want an incomplete-read error\nrequests: %v",
					checkFindings(gate), paths(transport))
			}
			if !errors.Is(err, ghapi.ErrPaginationTruncated) && !errors.Is(err, ghapi.ErrDecode) {
				t.Errorf("LoadWith() error = %v, want ErrPaginationTruncated or ErrDecode", err)
			}
		})
	}

	// E1 on the disposition path: a 200 `null` comment list once read as "no record",
	// which reported DISPOSITION-MISSING and let `close --pr` write a second record.
	t.Run("E1 a comment list answering null", func(t *testing.T) {
		t.Parallel()
		f := fixture{pullState: "closed", routes: map[string]ghtest.Response{
			"GET " + repoPath + "/issues/137/comments": ok("null"),
			"GET /user": ok(`{"login":"agent"}`),
		}}
		transport := f.transport(t)
		_, err := topology.LoadWith(context.Background(), newTestClient(t, transport),
			"L3DigitalNet", "example-repo", nil, 137, relation.PhasePostMerge, nil)
		if !errors.Is(err, ghapi.ErrDecode) {
			t.Fatalf("LoadWith(post-merge) error = %v, want ErrDecode", err)
		}
	})
}

// TestRound2CIColumnNeverPassesWhatMergeBlocks pins E8: given the same evidence and the
// head's base known to the memo, the CI column must not read `passing` where Merge blocks
// on required evidence.
func TestRound2CIColumnNeverPassesWhatMergeBlocks(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name string
		f    fixture
		want string
	}{
		{
			name: "failing same-name status beside a passing run",
			f: fixture{runs: []run{newerPass}, workflows: bothPR, classic: []requirement{{"Branch policy", 0}},
				statuses: []map[string]any{status(1, "failure", "2026-09-30T12:00:00Z")}},
			want: ghapi.CIFailing,
		},
		{
			name: "dispatch-only evidence",
			f: fixture{runs: []run{newerPass}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{{200, branchPolicyWorkflow, 2, "workflow_dispatch"}}},
			want: ghapi.CIPending,
		},
		{
			name: "wrong-app success against a pinned requirement",
			f: fixture{classic: pinnedBranchPolicy, runs: []run{{id: 9, name: "Branch policy", status: "completed",
				conclusion: "success", started: "2026-09-30T12:00:00Z", app: 4242, slug: "external-ci", suite: 9}}},
			want: ghapi.CIPending,
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			gate, _, err := loadMerge(t, tc.f, 137, nil)
			if err != nil {
				t.Fatalf("LoadWith() error = %v", err)
			}
			if len(checkFindings(gate)) == 0 {
				t.Fatalf("fixture error: Merge does not block, so the case proves nothing")
			}

			transport := tc.f.transport(t)
			client := newTestClient(t, transport)
			pre := topology.NewPrefetched()
			// The summary's own seeding: the open-PR list ties the head to its base.
			pull, err := client.GetPullRequest(context.Background(), "L3DigitalNet", "example-repo", 137)
			if err != nil {
				t.Fatalf("GetPullRequest() error = %v", err)
			}
			pre.SeedOpenPullRequests([]ghapi.PullRequest{*pull})
			state, err := topology.CIState(context.Background(), client, "L3DigitalNet", "example-repo", headSHA, pre)
			if err != nil {
				t.Fatalf("CIState() error = %v", err)
			}
			if state != tc.want {
				t.Errorf("CIState() = %q, want %q (Merge blocks with %v)", state, tc.want, checkFindings(gate))
			}
		})
	}
}
