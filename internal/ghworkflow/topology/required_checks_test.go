package topology_test

// #261 regression suite: required-check selection for a PR head is order-independent.
//
// Every case drives the real loader (topology.LoadWith) and the real engine through the
// fake transport, because the defect lived in the seam between them: the decoder dropped
// run identity, the loader copied runs in API order, and the engine let the last same-name
// run win. A test of any one layer alone passed while the gate failed both ways.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/topology"
)

const (
	repoPath = "/repos/L3DigitalNet/example-repo"
	// headSHA is the head both #134 and #137 shared in the observed incident.
	headSHA = "9e31f9e9ac8795ac7e145c774f1a6caee61ff3d9"
	// actionsApp is the GitHub Actions app ID on github.com, the app every run in the
	// live snapshot came from and the app the consumer's protection pins.
	actionsApp = 15368
	// branchPolicyWorkflow stands in for branch-policy.yml's workflow ID: every run in the
	// live snapshot is that one workflow, re-triggered by PR events on one SHA.
	branchPolicyWorkflow = 7001
)

// run is one fixture check run. started "" is a null started_at.
type run struct {
	id         int64
	name       string
	status     string
	conclusion string
	started    string
	app        int64
	slug       string
	suite      int64
	wfRun      int64
	// url overrides the details_url derived from wfRun; htmlURL sets html_url.
	url     string
	htmlURL string
	// noApp omits the app object entirely (round 3, EV2); emptyApp sends `"app":{}`.
	noApp    bool
	emptyApp bool
}

func (r run) json() map[string]any {
	out := map[string]any{
		"id": r.id, "name": r.name, "status": r.status, "check_suite": map[string]any{"id": r.suite},
	}
	switch {
	case r.emptyApp:
		out["app"] = map[string]any{}
	case !r.noApp:
		app := map[string]any{"id": r.app}
		if r.slug != "" {
			app["slug"] = r.slug
		}
		out["app"] = app
	}
	if r.htmlURL != "" {
		out["html_url"] = r.htmlURL
	}
	if r.conclusion != "" {
		out["conclusion"] = r.conclusion
	}
	if r.started != "" {
		out["started_at"] = r.started
	}
	// github.test is the web host of the test client's API base (api.github.test), so
	// these are same-repository job URLs the fallback association accepts.
	if r.wfRun != 0 {
		out["details_url"] = fmt.Sprintf("https://github.test/L3DigitalNet/example-repo/actions/runs/%d/job/%d", r.wfRun, r.id)
	}
	if r.url != "" {
		out["details_url"] = r.url
	}
	return out
}

// actionsRun builds a Branch policy run from GitHub Actions.
func actionsRun(id int64, conclusion, started string, suite, wfRun int64) run {
	status := "completed"
	if conclusion == "" {
		status = "queued"
	}
	return run{id: id, name: "Branch policy", status: status, conclusion: conclusion, started: started,
		app: actionsApp, slug: "github-actions", suite: suite, wfRun: wfRun}
}

// workflowRun is one fixture Actions workflow run.
type workflowRun struct {
	id, workflow, suite int64
	event               string
}

// liveSnapshot is the 2026-10-03 refetch of the incident commit reduced to its five
// Branch policy runs, in the API's own newest-first order: three newer successes, then the
// two older failures. Positions 0 and 1 share a completed_at, which is why ordering is by
// started_at. Last-wins over this order picks position 12 and refuses the merge.
func liveSnapshot() ([]run, []workflowRun) {
	runs := []run{
		actionsRun(110058138893, "success", "2026-09-30T19:24:00Z", 99576949426, 36765390861),
		actionsRun(110058121306, "success", "2026-09-30T19:23:58Z", 99576934708, 36765385547),
		actionsRun(110054595174, "success", "2026-09-30T19:15:05Z", 99573959334, 36764343052),
		actionsRun(108713508836, "failure", "2026-09-27T21:37:42Z", 98431639051, 36352419665),
		actionsRun(108713215912, "failure", "2026-09-27T21:35:58Z", 98431372516, 36352300001),
	}
	workflows := []workflowRun{
		{36765390861, branchPolicyWorkflow, 99576949426, "pull_request"},
		{36765385547, branchPolicyWorkflow, 99576934708, "pull_request"},
		{36764343052, branchPolicyWorkflow, 99573959334, "pull_request"},
		{36352419665, branchPolicyWorkflow, 98431639051, "pull_request"},
		{36352300001, branchPolicyWorkflow, 98431372516, "pull_request"},
	}
	return runs, workflows
}

// requirement is one required check as an enforcement authority states it.
type requirement struct {
	context string
	app     int64 // 0 = unpinned
}

// fixture is one commit's evidence plus the base branch's enforcement.
type fixture struct {
	runs      []run
	workflows []workflowRun
	statuses  []map[string]any
	classic   []requirement
	rulesets  []requirement
	// pageSplit, when > 0, serves the check runs across two pages split at that index.
	pageSplit int
	// advertise overrides total_count on the check-runs pages; 0 means len(runs).
	advertise int
	// routes replaces canned responses by "METHOD /path" (round 2 malformed-read cases).
	routes map[string]ghtest.Response
	// pages serves a path page by page: index 0 is the first page, and every page but the
	// last links to the next. It takes precedence over routes and the check-runs pager.
	pages map[string][]ghtest.Response
	// pullState is the fixture PR's state; "" is open.
	pullState string
}

// distinctWorkflowRuns is the total a consistent server advertises: it counts each
// workflow run once even when a fixture repeats an id to model conflicting records.
func distinctWorkflowRuns(workflows []workflowRun) int {
	seen := map[int64]bool{}
	for _, w := range workflows {
		seen[w.id] = true
	}
	return len(seen)
}

func pullJSON(number int) string {
	return fmt.Sprintf(`{"number":%d,"node_id":"PR_%d","state":"open","draft":false,"body":"Standalone",
		"base":{"ref":"main","sha":"base"},"head":{"ref":"topic-%d","sha":%q},"mergeable":true}`,
		number, number, number, headSHA)
}

func mustJSON(t *testing.T, value any) string {
	t.Helper()
	raw, err := json.Marshal(value)
	if err != nil {
		t.Fatalf("marshal fixture: %v", err)
	}
	return string(raw)
}

func (f fixture) transport(t *testing.T) *ghtest.Transport {
	t.Helper()
	runsJSON := make([]map[string]any, 0, len(f.runs))
	for _, r := range f.runs {
		runsJSON = append(runsJSON, r.json())
	}
	total := len(f.runs)
	if f.advertise > 0 {
		total = f.advertise
	}
	workflowsJSON := make([]map[string]any, 0, len(f.workflows))
	for _, w := range f.workflows {
		workflowsJSON = append(workflowsJSON, map[string]any{
			"id": w.id, "workflow_id": w.workflow, "check_suite_id": w.suite, "event": w.event,
		})
	}
	var classicChecks []map[string]any
	var contexts []string
	for _, req := range f.classic {
		entry := map[string]any{"context": req.context, "app_id": nil}
		if req.app != 0 {
			entry["app_id"] = req.app
		}
		classicChecks = append(classicChecks, entry)
		contexts = append(contexts, req.context)
	}
	var rulesetChecks []map[string]any
	for _, req := range f.rulesets {
		entry := map[string]any{"context": req.context}
		if req.app != 0 {
			entry["integration_id"] = req.app
		}
		rulesetChecks = append(rulesetChecks, entry)
	}
	statuses := f.statuses
	if statuses == nil {
		statuses = []map[string]any{}
	}

	checksPath := repoPath + "/commits/" + headSHA + "/check-runs"
	routes := map[string]ghtest.Response{
		"GET " + repoPath + "/pulls/134": {Status: http.StatusOK, Body: pullJSON(134)},
		"GET " + repoPath + "/pulls/137": {Status: http.StatusOK, Body: pullJSON(137)},
		"POST /graphql": {Status: http.StatusOK,
			Body: `{"data":{"repository":{"pullRequest":{"id":"PR_node","mergeStateStatus":"CLEAN","reviewDecision":""}}}}`},
		"GET " + repoPath: {Status: http.StatusOK,
			Body: `{"allow_squash_merge":true,"allow_rebase_merge":false,"allow_merge_commit":false}`},
		"GET " + repoPath + "/commits/" + headSHA + "/status": {Status: http.StatusOK,
			Body: mustJSON(t, map[string]any{"state": "pending", "total_count": len(statuses), "statuses": statuses})},
		"GET " + repoPath + "/actions/runs": {Status: http.StatusOK,
			Body: mustJSON(t, map[string]any{"total_count": distinctWorkflowRuns(f.workflows), "workflow_runs": workflowsJSON})},
	}
	if len(f.rulesets) > 0 {
		routes["GET "+repoPath+"/rules/branches/main"] = ghtest.Response{Status: http.StatusOK,
			Body: mustJSON(t, []map[string]any{{"type": "required_status_checks",
				"parameters": map[string]any{"required_status_checks": rulesetChecks}}})}
	} else {
		routes["GET "+repoPath+"/rules/branches/main"] = ghtest.Response{Status: http.StatusOK, Body: "[]"}
	}
	if len(f.classic) > 0 {
		routes["GET "+repoPath+"/branches/main/protection"] = ghtest.Response{Status: http.StatusOK,
			Body: mustJSON(t, map[string]any{"required_status_checks": map[string]any{
				"contexts": contexts, "checks": classicChecks}})}
	}

	if f.pullState != "" {
		for _, number := range []int{134, 137} {
			routes["GET "+repoPath+fmt.Sprintf("/pulls/%d", number)] = ghtest.Response{Status: http.StatusOK,
				Body: strings.Replace(pullJSON(number), `"state":"open"`, fmt.Sprintf("%q:%q", "state", f.pullState), 1)}
		}
	}
	for key, response := range f.routes {
		routes[key] = response
	}

	transport := &ghtest.Transport{Routes: routes}
	transport.RouteFunc = func(req *http.Request) (ghtest.Response, bool) {
		if pages, ok := f.pages[req.URL.Path]; ok {
			index := 0
			if page := req.URL.Query().Get("page"); page != "" {
				parsed, err := strconv.Atoi(page)
				if err != nil {
					return ghtest.Response{}, false
				}
				index = parsed - 1
			}
			if index < 0 || index >= len(pages) {
				return ghtest.Response{}, false
			}
			response := pages[index]
			if index < len(pages)-1 {
				next := fmt.Sprintf("https://api.github.test%s?per_page=100&page=%d", req.URL.Path, index+2)
				response.Header = http.Header{"Link": []string{fmt.Sprintf(`<%s>; rel="next"`, next)}}
			}
			return response, true
		}
		if req.URL.Path != checksPath {
			return ghtest.Response{}, false
		}
		if f.pageSplit == 0 {
			return ghtest.Response{Status: http.StatusOK,
				Body: mustJSON(t, map[string]any{"total_count": total, "check_runs": runsJSON})}, true
		}
		if req.URL.Query().Get("page") == "2" {
			return ghtest.Response{Status: http.StatusOK,
				Body: mustJSON(t, map[string]any{"total_count": total, "check_runs": runsJSON[f.pageSplit:]})}, true
		}
		next := "https://api.github.test" + checksPath + "?per_page=100&page=2"
		return ghtest.Response{Status: http.StatusOK,
			Body:   mustJSON(t, map[string]any{"total_count": total, "check_runs": runsJSON[:f.pageSplit]}),
			Header: http.Header{"Link": []string{fmt.Sprintf(`<%s>; rel="next"`, next)}}}, true
	}
	return transport
}

func newTestClient(t *testing.T, transport http.RoundTripper) *ghapi.Client {
	t.Helper()
	client, err := ghapi.NewClient("https://api.github.test", "gho_testtoken", transport)
	if err != nil {
		t.Fatalf("NewClient() error = %v", err)
	}
	return client
}

// checkFindings returns the required-check finding codes of a Merge evaluation, sorted.
// Only this family is asserted: the fixture PR's body is a bare `Standalone`, whose own
// contract findings are not what this suite is about.
func checkFindings(gate *topology.Gate) []string {
	var codes []string
	for _, finding := range gate.Result.Findings {
		if strings.HasPrefix(finding.Code, "GHW-PR-MERGE-CHECK-") || finding.Code == "GHW-PR-MERGE-ENFORCEMENT-UNKNOWN" {
			codes = append(codes, finding.Code)
		}
	}
	slices.Sort(codes)
	return codes
}

func loadMerge(t *testing.T, f fixture, number int, pre *topology.Prefetched) (*topology.Gate, *ghtest.Transport, error) {
	t.Helper()
	transport := f.transport(t)
	gate, err := topology.LoadWith(context.Background(), newTestClient(t, transport),
		"L3DigitalNet", "example-repo", nil, number, relation.PhaseMerge, pre)
	return gate, transport, err
}

// orders replays the same evidence forwards, reversed and in a fixed shuffle, so a case
// passes only if its verdict is independent of API order.
func orders(runs []run) map[string][]run {
	reversed := slices.Clone(runs)
	slices.Reverse(reversed)
	shuffled := make([]run, 0, len(runs))
	for i := 0; i < len(runs); i += 2 {
		shuffled = append(shuffled, runs[i])
	}
	for i := 1; i < len(runs); i += 2 {
		shuffled = append(shuffled, runs[i])
	}
	slices.Reverse(shuffled)
	return map[string][]run{"forward": runs, "reversed": reversed, "shuffled": shuffled}
}

var pinnedBranchPolicy = []requirement{{"Branch policy", actionsApp}}

func TestRequiredCheckSelectionIsOrderIndependent(t *testing.T) {
	t.Parallel()

	live, liveWorkflows := liveSnapshot()
	sameWorkflow := func(ids ...[2]int64) []workflowRun {
		var out []workflowRun
		for _, pair := range ids {
			out = append(out, workflowRun{pair[0], branchPolicyWorkflow, pair[1], "pull_request"})
		}
		return out
	}

	cases := []struct {
		name string
		f    fixture
		want []string
	}{
		{
			// The incident: three newer successes listed before two older failures.
			name: "live snapshot: older failures listed after newer success clear",
			f:    fixture{runs: live, workflows: liveWorkflows, classic: pinnedBranchPolicy},
		},
		{
			// The fail-open direction: an older success must not mask a newer failure.
			name: "newer failure over older success blocks",
			f: fixture{
				runs: []run{
					actionsRun(20, "failure", "2026-09-30T10:00:00Z", 2, 200),
					actionsRun(10, "success", "2026-09-29T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{200, 2}, [2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "newer in-progress run over older success is pending",
			f: fixture{
				runs: []run{
					{id: 20, name: "Branch policy", status: "in_progress", started: "2026-09-30T10:00:00Z",
						app: actionsApp, slug: "github-actions", suite: 2, wfRun: 200},
					actionsRun(10, "success", "2026-09-29T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{200, 2}, [2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-PENDING"},
		},
		{
			// A queued run has a null started_at; it may be the newest, so it blocks.
			name: "queued run with null started_at blocks as pending",
			f: fixture{
				runs: []run{
					actionsRun(20, "", "", 2, 200),
					actionsRun(10, "success", "2026-09-29T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{200, 2}, [2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-PENDING"},
		},
		{
			// A re-run inside the old check suite supersedes that suite's earlier failure.
			// No workflow-runs entry names the suite, so supersession rests on the suite.
			name: "rerun inside an old check suite supersedes its failure",
			f: fixture{
				runs: []run{
					{id: 11, name: "Branch policy", status: "completed", conclusion: "success",
						started: "2026-09-30T10:00:00Z", app: 4242, slug: "external-ci", suite: 1},
					{id: 10, name: "Branch policy", status: "completed", conclusion: "failure",
						started: "2026-09-29T10:00:00Z", app: 4242, slug: "external-ci", suite: 1},
				},
				classic: []requirement{{"Branch policy", 4242}},
			},
		},
		{
			// Two check suites from multiple triggers of one workflow: the newest wins.
			name: "multiple check suites of one workflow: newest suite wins",
			f: fixture{
				runs: []run{
					actionsRun(30, "success", "2026-09-30T12:00:00Z", 3, 300),
					actionsRun(20, "failure", "2026-09-30T11:00:00Z", 2, 200),
					actionsRun(10, "failure", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{300, 3}, [2]int64{200, 2}, [2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
		},
		{
			// Independent workflows emitting one job name: neither provably supersedes.
			name: "independent workflows sharing a name and disagreeing are ambiguous",
			f: fixture{
				runs: []run{
					actionsRun(20, "success", "2026-09-30T11:00:00Z", 2, 200),
					actionsRun(10, "failure", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: []workflowRun{{200, 1, 2, "pull_request"}, {100, 2, 1, "pull_request"}},
				classic:   pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "equal start times with different results are ambiguous",
			f: fixture{
				runs: []run{
					actionsRun(20, "success", "2026-09-30T10:00:00Z", 2, 200),
					actionsRun(10, "failure", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{200, 2}, [2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "equal start times with agreeing results clear",
			f: fixture{
				runs: []run{
					actionsRun(20, "success", "2026-09-30T10:00:00Z", 2, 200),
					actionsRun(10, "success", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{200, 2}, [2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
		},
		{
			// A pinned requirement looks only at its app; another app's failure is not its
			// evidence.
			name: "same name from another app does not affect a pinned requirement",
			f: fixture{
				runs: []run{
					{id: 99, name: "Branch policy", status: "completed", conclusion: "failure",
						started: "2026-09-30T12:00:00Z", app: 4242, slug: "external-ci", suite: 9},
					actionsRun(10, "success", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
			},
		},
		{
			name: "same name from different apps under an unpinned requirement is ambiguous",
			f: fixture{
				runs: []run{
					{id: 99, name: "Branch policy", status: "completed", conclusion: "failure",
						started: "2026-09-30T12:00:00Z", app: 4242, slug: "external-ci", suite: 9},
					actionsRun(10, "success", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{100, 1}),
				classic:   []requirement{{"Branch policy", 0}},
			},
			want: []string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"},
		},
		{
			name: "pinned requirement with only another app's run is missing",
			f: fixture{
				runs: []run{{id: 99, name: "Branch policy", status: "completed", conclusion: "success",
					started: "2026-09-30T12:00:00Z", app: 4242, slug: "external-ci", suite: 9}},
				classic: pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			// Classic protection and a ruleset both require the context, pinned to
			// different apps; each requirement binds on its own.
			name: "conflicting app pins across authorities each bind",
			f: fixture{
				runs:      []run{actionsRun(10, "success", "2026-09-30T10:00:00Z", 1, 100)},
				workflows: sameWorkflow([2]int64{100, 1}),
				classic:   pinnedBranchPolicy,
				rulesets:  []requirement{{"Branch policy", 4242}},
			},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "missing required evidence stays fail-closed",
			f:    fixture{classic: pinnedBranchPolicy},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			// A manually dispatched run never satisfies a required check, so the older
			// pull_request failure remains the current result.
			name: "workflow_dispatch success does not supersede a failure",
			f: fixture{
				runs: []run{
					actionsRun(20, "success", "2026-09-30T11:00:00Z", 2, 200),
					actionsRun(10, "failure", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: []workflowRun{
					{200, branchPolicyWorkflow, 2, "workflow_dispatch"},
					{100, branchPolicyWorkflow, 1, "pull_request"},
				},
				classic: pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "workflow_dispatch-only evidence is missing",
			f: fixture{
				runs:      []run{actionsRun(20, "success", "2026-09-30T11:00:00Z", 2, 200)},
				workflows: []workflowRun{{200, branchPolicyWorkflow, 2, "workflow_dispatch"}},
				classic:   pinnedBranchPolicy,
			},
			want: []string{"GHW-PR-MERGE-CHECK-MISSING"},
		},
		{
			name: "failing commit status blocks despite a passing same-name run",
			f: fixture{
				runs:      []run{actionsRun(10, "success", "2026-09-30T10:00:00Z", 1, 100)},
				workflows: sameWorkflow([2]int64{100, 1}),
				statuses:  []map[string]any{{"id": 5, "context": "Branch policy", "state": "failure"}},
				classic:   []requirement{{"Branch policy", 0}},
			},
			want: []string{"GHW-PR-MERGE-CHECK-FAILING"},
		},
		{
			name: "passing commit status alone satisfies an unpinned requirement",
			f: fixture{
				statuses: []map[string]any{{"id": 5, "context": "ci/external", "state": "success"}},
				classic:  []requirement{{"ci/external", 0}},
			},
		},
		{
			name: "ruleset requirement decoded from integration_id selects its app",
			f: fixture{
				runs: []run{
					{id: 99, name: "Branch policy", status: "completed", conclusion: "failure",
						started: "2026-09-30T12:00:00Z", app: 4242, slug: "external-ci", suite: 9},
					actionsRun(10, "success", "2026-09-30T10:00:00Z", 1, 100),
				},
				workflows: sameWorkflow([2]int64{100, 1}),
				rulesets:  pinnedBranchPolicy,
			},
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
					t.Errorf("required-check findings = %v, want %v\nrequests: %v", got, tc.want, paths(transport))
				}
				// A clear case must show a passing effective entry for every requirement,
				// not merely the absence of a finding.
				if len(tc.want) == 0 {
					// Without this, a loader that projected no requirements at all would
					// pass the loop below vacuously.
					if len(gate.Topology.PullRequest.RequiredChecks) == 0 {
						t.Fatal("no effective required checks were projected for a clear case")
					}
					for _, check := range gate.Topology.PullRequest.RequiredChecks {
						if check.Missing || check.Ambiguous || check.Status != "completed" {
							t.Errorf("requirement %q is not effectively passing: %+v", check.Name, check)
						}
					}
				}
			})
		}
	}
}

func paths(transport *ghtest.Transport) []string {
	var out []string
	for _, req := range transport.Requests() {
		out = append(out, req.Method+" "+req.URL.Path)
	}
	return out
}

// The newer success and the older failure split across pages, in both orders: pagination
// joins pages in API order, so this is where a last-wins rule bit hardest.
func TestRequiredCheckSelectionAcrossPages(t *testing.T) {
	t.Parallel()

	newer := actionsRun(20, "success", "2026-09-30T11:00:00Z", 2, 200)
	older := actionsRun(10, "failure", "2026-09-30T10:00:00Z", 1, 100)
	workflows := []workflowRun{
		{200, branchPolicyWorkflow, 2, "pull_request"},
		{100, branchPolicyWorkflow, 1, "pull_request"},
	}
	for name, runs := range map[string][]run{
		"newer success on page one": {newer, older},
		"newer success on page two": {older, newer},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			gate, _, err := loadMerge(t, fixture{runs: runs, workflows: workflows, classic: pinnedBranchPolicy,
				pageSplit: 1}, 137, nil)
			if err != nil {
				t.Fatalf("LoadWith() error = %v", err)
			}
			if got := checkFindings(gate); len(got) != 0 {
				t.Errorf("required-check findings = %v, want none", got)
			}
		})
	}
}

// Overlapping pages that repeat a run must not reach the advertised total in place of the
// run that was never returned: the read fails closed rather than admitting on a short list.
func TestRequiredCheckDuplicateRunIDsAcrossPagesCannotMaskTruncation(t *testing.T) {
	t.Parallel()

	repeated := actionsRun(20, "success", "2026-09-30T11:00:00Z", 2, 200)
	_, _, err := loadMerge(t, fixture{
		runs:      []run{repeated, repeated},
		workflows: []workflowRun{{200, branchPolicyWorkflow, 2, "pull_request"}},
		classic:   pinnedBranchPolicy, pageSplit: 1, advertise: 2,
	}, 137, nil)
	if !errors.Is(err, ghapi.ErrPaginationTruncated) {
		t.Fatalf("LoadWith() error = %v, want ErrPaginationTruncated", err)
	}
}

// Two pull requests sharing a head SHA — the incident's #134 and #137 — are judged on the
// same evidence and reach the same verdict, read once through the shared memo.
func TestTwoPullRequestsSharingAHeadAgree(t *testing.T) {
	t.Parallel()

	live, workflows := liveSnapshot()
	f := fixture{runs: live, workflows: workflows, classic: pinnedBranchPolicy}
	transport := f.transport(t)
	client := newTestClient(t, transport)
	pre := topology.NewPrefetched()
	for _, number := range []int{134, 137} {
		gate, err := topology.LoadWith(context.Background(), client, "L3DigitalNet", "example-repo",
			nil, number, relation.PhaseMerge, pre)
		if err != nil {
			t.Fatalf("LoadWith(#%d) error = %v", number, err)
		}
		if got := checkFindings(gate); len(got) != 0 {
			t.Errorf("#%d required-check findings = %v, want none", number, got)
		}
	}
	for _, path := range []string{
		repoPath + "/commits/" + headSHA + "/check-runs",
		repoPath + "/actions/runs",
		repoPath + "/commits/" + headSHA + "/status",
	} {
		count := 0
		for _, req := range transport.Requests() {
			if req.URL.Path == path {
				count++
			}
		}
		if count != 1 {
			t.Errorf("%s read %d times across both gates, want 1 (NFR-008)", path, count)
		}
	}
}

// The CI summary and Merge agree on required evidence: over the incident snapshot both
// clear. They may differ only because the summary also covers checks no authority
// requires — the documented difference — which the second case pins.
func TestCISummaryAgreesWithMergeOnRequiredEvidence(t *testing.T) {
	t.Parallel()

	live, workflows := liveSnapshot()
	for _, tc := range []struct {
		name      string
		runs      []run
		summary   string
		mergeCode []string
	}{
		{name: "incident snapshot", runs: live, summary: ghapi.CIPassing},
		{
			name: "a failing non-required check",
			runs: append(slices.Clone(live), run{id: 1, name: "advisory lint", status: "completed",
				conclusion: "failure", started: "2026-09-30T19:00:00Z", app: 4242, slug: "external-ci", suite: 7}),
			summary: ghapi.CIFailing,
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := fixture{runs: tc.runs, workflows: workflows, classic: pinnedBranchPolicy}
			for _, shared := range []bool{false, true} {
				transport := f.transport(t)
				client := newTestClient(t, transport)
				var pre *topology.Prefetched
				if shared {
					// The shared path is seeded the way summary seeds it, so the head is
					// tied to its base and the column applies the same requirements Merge
					// does (round 3, EV7) rather than selecting unpinned.
					pre = topology.NewPrefetched()
					pull, err := client.GetPullRequest(context.Background(), "L3DigitalNet", "example-repo", 137)
					if err != nil {
						t.Fatalf("GetPullRequest() error = %v", err)
					}
					pre.SeedOpenPullRequests([]ghapi.PullRequest{*pull})
				}
				state, err := topology.CIState(context.Background(), client, "L3DigitalNet", "example-repo", headSHA, pre)
				if err != nil {
					t.Fatalf("CIState(shared=%v) error = %v", shared, err)
				}
				if state != tc.summary {
					t.Errorf("CIState(shared=%v) = %q, want %q", shared, state, tc.summary)
				}
			}
			gate, _, err := loadMerge(t, f, 137, nil)
			if err != nil {
				t.Fatalf("LoadWith() error = %v", err)
			}
			if got := checkFindings(gate); !slices.Equal(got, tc.mergeCode) {
				t.Errorf("Merge required-check findings = %v, want %v", got, tc.mergeCode)
			}
			if len(gate.Topology.PullRequest.RequiredChecks) == 0 {
				t.Error("Merge projected no required checks, so the agreement above is vacuous")
			}
		})
	}
}
