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
	"strings"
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
			name: "E5 workflow record with no event is not eligible",
			f: fixture{runs: []run{newerPass}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{{200, branchPolicyWorkflow, 2, ""}}},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			// workflow_id 0 is an unknown producer: it must not merge two unrelated runs
			// into one producer where the newer one supersedes. Both runs are therefore
			// unclassifiable, and since one of them failed the requirement blocks (EV1).
			name: "E5 workflow_id zero is an unknown producer, never a shared one",
			f: fixture{runs: []run{newerPass, olderFail}, classic: pinnedBranchPolicy,
				workflows: []workflowRun{{200, 0, 2, "pull_request"}, {100, 0, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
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
		name  string
		f     fixture
		cause string
	}{
		{
			// The failing status on page one once vanished when page two answered 404.
			name:  "E3 a 404 on a later status page",
			cause: "page 2 of",
			f: fixture{classic: external, runs: []run{{id: 5, name: "Branch policy", status: "completed",
				conclusion: "success", started: "2026-09-30T11:00:00Z", app: 4242, slug: "external-ci", suite: 5}},
				pages: map[string][]ghtest.Response{statusRoute: {
					ok(failingStatus), {Status: http.StatusNotFound, Body: `{"message":"Not Found"}`}}}},
		},
		{
			name:  "E3 a check-runs page with no total_count",
			cause: "carries no total_count",
			f: fixture{classic: external,
				pages: map[string][]ghtest.Response{checksRoute: {ok(runPage("", 5))}}},
		},
		{
			name:  "E3 a total_count that changes between pages",
			cause: "advertised 1 entries on its first page and 3 on a later one",
			f: fixture{classic: external,
				pages: map[string][]ghtest.Response{checksRoute: {
					ok(runPage(`"total_count":1,`, 5)), ok(runPage(`"total_count":3,`, 6))}}},
		},
		{
			name:  "E3 a check run with no id",
			cause: "entry with no id",
			f: fixture{classic: external,
				pages: map[string][]ghtest.Response{checksRoute: {ok(runPage(`"total_count":1,`, 0))}}},
		},
		{
			name:  "E1 a status list answering null",
			cause: "is not a JSON object",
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
			// The specific cause is pinned, not just the class: two different defects can
			// share a sentinel, and the assertion must fail if the wrong one fires.
			if !strings.Contains(err.Error(), tc.cause) {
				t.Errorf("LoadWith() error = %v, want its cause to mention %q", err, tc.cause)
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
			// EV7: Merge reports ENFORCEMENT-UNKNOWN; the column must not read passing.
			name: "unknown enforcement for the head's base",
			f: fixture{runs: []run{newerPass}, workflows: bothPR, routes: map[string]ghtest.Response{
				"GET " + repoPath + "/rules/branches/main": ok("null")}},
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

// TestRound3EvidenceIntegrity pins the round-3 findings with a domain verdict. Each case
// cleared, or depended on response order, at d4df9aec.
func TestRound3EvidenceIntegrity(t *testing.T) {
	t.Parallel()

	unclassifiedFail := run{id: 30, name: "Branch policy", status: "completed", conclusion: "failure",
		started: "2026-09-30T12:00:00Z", app: actionsApp, slug: "github-actions", suite: 3}
	actionsIDOnly := run{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
		started: "2026-09-30T11:00:00Z", app: actionsApp, suite: 2}
	cases := []struct {
		name string
		f    fixture
		want []string
	}{
		{
			// EV1: an older classified success must not stand over a newer failure the tool
			// merely could not classify.
			name: "EV1 newer unclassifiable failure blocks an older classified success",
			f:    fixture{runs: []run{newerPass, unclassifiedFail}, workflows: bothPR, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "EV1 a passing status cannot stand in for unclassifiable failing runs",
			f: fixture{runs: []run{unclassifiedFail}, classic: []requirement{{"Branch policy", 0}},
				statuses: []map[string]any{status(1, "success", "2026-09-30T12:00:00Z")}},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			// EV2: the Actions app ID without a slug is still Actions, and needs a workflow.
			name: "EV2 Actions app id without slug is classified as Actions",
			f:    fixture{runs: []run{actionsIDOnly}, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "EV2 a failing run with no app object blocks a pinned requirement",
			f: fixture{runs: []run{newerPass, {id: 40, name: "Branch policy", status: "completed",
				conclusion: "failure", started: "2026-09-30T12:00:00Z", suite: 4, noApp: true}},
				workflows: bothPR, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			// EV3a: one run id read twice, tied on progress but naming two different suites
			// (one a dispatch): no copy is trustworthy, so it cannot supersede the failure.
			name: "EV3 one run id with two producer identities is unusable",
			f: fixture{runs: []run{newerPass, actionsRun(20, "success", "2026-09-30T11:00:00Z", 5, 500), olderFail},
				advertise: 2, classic: pinnedBranchPolicy, workflows: []workflowRun{
					{200, branchPolicyWorkflow, 2, "pull_request"}, {500, branchPolicyWorkflow, 5, "workflow_dispatch"},
					{100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// EV3b: workflow run 200 is claimed by two suites; the direct suite match must
			// not rescue a run whose job URL names it.
			name: "EV3 a conflicting workflow-run id across suites stays unusable beside a suite match",
			f: fixture{runs: []run{newerPass, olderFail}, classic: pinnedBranchPolicy, workflows: []workflowRun{
				{200, branchPolicyWorkflow, 2, "pull_request"}, {200, branchPolicyWorkflow, 6, "pull_request"},
				{100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// EV3c: the job URL names job 999, not this run (20); the suite match alone may
			// not vouch for a run whose own identity disagrees.
			name: "EV3 a job URL naming another job is a contradiction",
			f: fixture{runs: []run{{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
				started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 2,
				url: "https://github.test/L3DigitalNet/example-repo/actions/runs/200/job/999"}, olderFail},
				workflows: bothPR, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "EV3 details and html URLs naming different workflow runs are a contradiction",
			f: fixture{runs: []run{{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
				started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 7, wfRun: 200,
				htmlURL: "https://github.test/L3DigitalNet/example-repo/actions/runs/201/job/20"}, olderFail},
				classic: pinnedBranchPolicy, workflows: []workflowRun{
					{200, branchPolicyWorkflow, 99, "pull_request"}, {100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "EV13 a passing status alone never satisfies a pinned requirement",
			f: fixture{classic: pinnedBranchPolicy,
				statuses: []map[string]any{status(1, "success", "2026-09-30T12:00:00Z")}},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "EV5 a required_status_checks rule with null parameters is unknown enforcement",
			f: fixture{runs: []run{newerPass}, workflows: bothPR, routes: map[string]ghtest.Response{
				"GET " + repoPath + "/rules/branches/main": ok(`[{"type":"required_status_checks","parameters":null}]`)}},
			want: []string{"GHW-PR-MERGE-ENFORCEMENT-UNKNOWN"},
		},
		{
			name: "EV5 a null rule entry is unknown enforcement",
			f: fixture{runs: []run{newerPass}, workflows: bothPR, routes: map[string]ghtest.Response{
				"GET " + repoPath + "/rules/branches/main": ok(`[null]`)}},
			want: []string{"GHW-PR-MERGE-ENFORCEMENT-UNKNOWN"},
		},
		{
			// GitHub documents `contexts` and `checks` as required members of
			// required_status_checks, so `{}` is malformed, not "nothing required".
			name: "EV5 classic required_status_checks with neither list is unknown enforcement",
			f: fixture{runs: []run{newerPass}, workflows: bothPR, routes: map[string]ghtest.Response{
				"GET " + repoPath + "/branches/main/protection": ok(`{"required_status_checks":{}}`)}},
			want: []string{"GHW-PR-MERGE-ENFORCEMENT-UNKNOWN"},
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

// TestRound4EvidenceIntegrity pins the final-review findings G2 and G3: each case cleared
// a requirement at 6c871e16.
func TestRound4EvidenceIntegrity(t *testing.T) {
	t.Parallel()

	jobURL := func(workflowRun int64) string {
		return fmt.Sprintf("https://github.test/L3DigitalNet/example-repo/actions/runs/%d/job/20", workflowRun)
	}
	// rerun is a newer success whose own suite (7) the workflow-runs list does not name,
	// so only the job-URL fallback can classify it; it supersedes olderFail when it does.
	rerun := run{id: 20, name: "Branch policy", status: "completed", conclusion: "success",
		started: "2026-09-30T11:00:00Z", app: actionsApp, slug: "github-actions", suite: 7}
	fallbackWorkflows := []workflowRun{
		{200, branchPolicyWorkflow, 99, "pull_request"}, {100, branchPolicyWorkflow, 1, "pull_request"}}
	zeroFirst, zeroSecond := rerun, rerun
	zeroFirst.url, zeroFirst.htmlURL = jobURL(0), jobURL(200)
	zeroSecond.url, zeroSecond.htmlURL = jobURL(200), jobURL(0)
	viaURL := rerun
	viaURL.wfRun = 200
	cases := []struct {
		name string
		f    fixture
		want []string
	}{
		{
			name: "G2 an empty app object's success does not satisfy an unpinned requirement",
			f: fixture{runs: []run{{id: 40, name: "Branch policy", status: "completed", conclusion: "success",
				started: "2026-09-30T12:00:00Z", suite: 4, emptyApp: true}},
				classic: []requirement{{"Branch policy", 0}}},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "G2 an empty app object's failure blocks a pinned requirement",
			f: fixture{runs: []run{newerPass, {id: 40, name: "Branch policy", status: "completed",
				conclusion: "failure", started: "2026-09-30T12:00:00Z", suite: 4, emptyApp: true}},
				workflows: bothPR, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "G3a a job URL naming workflow run 0 first does not agree with run 200",
			f:    fixture{runs: []run{zeroFirst, olderFail}, workflows: fallbackWorkflows, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "G3a a job URL naming workflow run 0 second does not agree with run 200",
			f:    fixture{runs: []run{zeroSecond, olderFail}, workflows: fallbackWorkflows, classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// Workflow run 200 is reached only through the job URL, and its suite 99 carries
			// two disagreeing records; the direct match would refuse that suite, so the
			// fallback must too.
			name: "G3b the job-URL fallback refuses a record from a conflicting suite",
			f: fixture{runs: []run{viaURL, olderFail}, classic: pinnedBranchPolicy, workflows: []workflowRun{
				{200, branchPolicyWorkflow, 99, "pull_request"}, {201, branchPolicyWorkflow, 99, "workflow_dispatch"},
				{100, branchPolicyWorkflow, 1, "pull_request"}}},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			// Control for G3: the same fallback with a clean suite still associates.
			name: "G3 the job-URL fallback still associates through a clean suite",
			f:    fixture{runs: []run{viaURL, olderFail}, workflows: fallbackWorkflows, classic: pinnedBranchPolicy},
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

// EV8: two current statuses tied on time with states failure and error agree on the
// verdict; which one is quoted must not depend on response order.
func TestRound3TiedFailingStatusesQuoteDeterministically(t *testing.T) {
	t.Parallel()

	failure := status(1, "failure", "2026-09-30T12:00:00Z")
	errored := status(2, "error", "2026-09-30T12:00:00Z")
	var messages []string
	for _, statuses := range [][]map[string]any{{failure, errored}, {errored, failure}} {
		gate, _, err := loadMerge(t, fixture{classic: []requirement{{"Branch policy", 0}}, statuses: statuses}, 137, nil)
		if err != nil {
			t.Fatalf("LoadWith() error = %v", err)
		}
		for _, finding := range gate.Result.Findings {
			if finding.Code == "GHW-PR-MERGE-CHECK-FAILING" {
				messages = append(messages, finding.Message)
			}
		}
	}
	if len(messages) != 2 || messages[0] != messages[1] {
		t.Errorf("FAILING messages across the two orders = %q, want one identical message each", messages)
	}
}

// TestRound3IncompleteReadsAreOperationalErrors pins EV4, EV5 (comments) and EV6: each
// read proves nothing about its collection and must return a specific error, not a verdict.
func TestRound3IncompleteReadsAreOperationalErrors(t *testing.T) {
	t.Parallel()

	external := []requirement{{"Branch policy", 4242}}
	passingExternal := []run{{id: 5, name: "Branch policy", status: "completed", conclusion: "success",
		started: "2026-09-30T11:00:00Z", app: 4242, slug: "external-ci", suite: 5}}
	for _, tc := range []struct {
		name  string
		f     fixture
		want  error
		cause string
	}{
		{"EV6 a first-page 404 on commit statuses", fixture{classic: external, runs: passingExternal,
			routes: map[string]ghtest.Response{"GET " + statusRoute: {Status: http.StatusNotFound, Body: `{"message":"Not Found"}`}}},
			nil, "404"},
		{"EV6 a first-page 404 on check runs", fixture{classic: external,
			pages: map[string][]ghtest.Response{checksRoute: {{Status: http.StatusNotFound, Body: `{"message":"Not Found"}`}}}},
			nil, "404"},
		{"EV6 a 404 on the workflow-runs read", fixture{classic: pinnedBranchPolicy, runs: []run{newerPass},
			routes: map[string]ghtest.Response{"GET " + workflowRoute: {Status: http.StatusNotFound, Body: `{"message":"Not Found"}`}}},
			nil, "404"},
		{"EV4 a null statuses member", fixture{classic: external, runs: passingExternal,
			routes: map[string]ghtest.Response{"GET " + statusRoute: ok(`{"state":"pending","total_count":0,"statuses":null}`)}},
			ghapi.ErrPaginationTruncated, "no entry list"},
		{"EV4 a missing check_runs member", fixture{classic: external,
			pages: map[string][]ghtest.Response{checksRoute: {ok(`{"total_count":0}`)}}},
			ghapi.ErrPaginationTruncated, "no entry list"},
		{"EV4 a negative total", fixture{classic: external,
			pages: map[string][]ghtest.Response{checksRoute: {ok(`{"total_count":-1,"check_runs":[]}`)}}},
			ghapi.ErrPaginationTruncated, "negative total_count"},
		{"EV4 more distinct entries than the advertised total", fixture{classic: external,
			runs: append(slices.Clone(passingExternal), run{id: 6, name: "other", status: "completed", conclusion: "success",
				started: "2026-09-30T11:00:00Z", app: 4242, slug: "external-ci", suite: 6}), advertise: 1},
			ghapi.ErrPaginationTruncated, "advertised 1 entries but 2 distinct"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			gate, transport, err := loadMerge(t, tc.f, 137, nil)
			if err == nil {
				t.Fatalf("LoadWith() returned findings %v and no error\nrequests: %v", checkFindings(gate), paths(transport))
			}
			if tc.want != nil && !errors.Is(err, tc.want) {
				t.Errorf("error = %v, want %v", err, tc.want)
			}
			if !strings.Contains(err.Error(), tc.cause) {
				t.Errorf("error = %v, want its cause to mention %q", err, tc.cause)
			}
		})
	}

	t.Run("EV5 a null comment entry", func(t *testing.T) {
		t.Parallel()
		f := fixture{pullState: "closed", routes: map[string]ghtest.Response{
			"GET " + repoPath + "/issues/137/comments": ok(`[null]`),
			"GET /user": ok(`{"login":"agent"}`),
		}}
		_, err := topology.LoadWith(context.Background(), newTestClient(t, f.transport(t)),
			"L3DigitalNet", "example-repo", nil, 137, relation.PhasePostMerge, nil)
		if !errors.Is(err, ghapi.ErrDecode) || !strings.Contains(err.Error(), "null entry") {
			t.Fatalf("LoadWith(post-merge) error = %v, want ErrDecode naming the null entry", err)
		}
	})
}
