package ghapi

// Repository-scoped work-item reads: the issues, pull requests, and CI state the
// rendering surfaces (spec FR-019, FR-022) present. It extends this package rather than
// standing up a second HTTP client so the two structural properties the package
// documentation states — scoped writes, and every request through the injected transport —
// keep holding for all of the tool's GitHub access. Every request built here is a GET;
// nothing in this file can mutate a repository, an issue, or organization schema.

import (
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
)

// IssueTypeRef is the Issue Type attached to one issue. It is the org-level IssueType
// seen from the issue side, where only the name is load-bearing for rendering.
type IssueTypeRef struct {
	Name string `json:"name"`
}

// IssueFieldOptionRef is a selected option of a single- or multi-select Issue Field.
type IssueFieldOptionRef struct {
	Name string `json:"name"`
}

// IssueFieldValue is one Issue Field value set on an issue. The API models `value` as a
// string, a number, or an array depending on the field's data type, so it is decoded
// lazily and rendered through Display rather than assumed to be a string.
type IssueFieldValue struct {
	Name               string                `json:"issue_field_name"`
	DataType           string                `json:"data_type"`
	Value              json.RawMessage       `json:"value"`
	SingleSelectOption *IssueFieldOptionRef  `json:"single_select_option"`
	MultiSelectOptions []IssueFieldOptionRef `json:"multi_select_options"`
}

// Display renders the value as the operator sees it in GitHub, preferring the resolved
// option name over the raw value so a renamed option cannot show a stale literal.
func (v IssueFieldValue) Display() string {
	if v.SingleSelectOption != nil && v.SingleSelectOption.Name != "" {
		return v.SingleSelectOption.Name
	}
	if len(v.MultiSelectOptions) > 0 {
		names := make([]string, 0, len(v.MultiSelectOptions))
		for _, option := range v.MultiSelectOptions {
			names = append(names, option.Name)
		}
		return strings.Join(names, ", ")
	}

	var text string
	if err := json.Unmarshal(v.Value, &text); err == nil {
		return strings.TrimSpace(text)
	}
	var number float64
	if err := json.Unmarshal(v.Value, &number); err == nil {
		return strconv.FormatFloat(number, 'f', -1, 64)
	}
	return ""
}

// Issue is one repository issue. The issues endpoint also returns pull requests, which
// carry a non-nil PullRequest and must be read through the pulls endpoint instead — they
// have no Issue Type or Issue Field values, and their draft and CI state live elsewhere.
type Issue struct {
	Number      int               `json:"number"`
	Title       string            `json:"title"`
	HTMLURL     string            `json:"html_url"`
	State       string            `json:"state"`
	StateReason string            `json:"state_reason"`
	Body        string            `json:"body"`
	Type        *IssueTypeRef     `json:"type"`
	FieldValues []IssueFieldValue `json:"issue_field_values"`
	PullRequest *struct {
		URL string `json:"url"`
	} `json:"pull_request"`
}

// IsPullRequest reports whether this entry is a pull request wearing an issue's shape.
func (i Issue) IsPullRequest() bool { return i.PullRequest != nil }

// PullRequest is one repository pull request as REST reports it.
//
// The 1.7 relationship engine consumes every member here, so the shape is the REST half of
// the topology contract rather than the rendering subset 1.6 needed. Two absences are
// deliberate: `mergeStateStatus` and `reviewDecision` have no REST representation at all
// and arrive through GetPullRequestMergeState, and no member here is derived — the client
// reports what GitHub said and the engine decides what it means.
type PullRequest struct {
	Number  int    `json:"number"`
	NodeID  string `json:"node_id"`
	Title   string `json:"title"`
	HTMLURL string `json:"html_url"`
	State   string `json:"state"`
	Draft   bool   `json:"draft"`
	Body    string `json:"body"`
	// Merged and MergedAt disagree on a closed-unmerged PR only in that MergedAt is null;
	// both are carried because the list endpoint omits `merged` while the single-PR
	// endpoint sets it, so a caller reading a list must fall back to MergedAt != nil.
	Merged   bool       `json:"merged"`
	MergedAt *time.Time `json:"merged_at"`
	// MergeCommitSHA is the commit GitHub created when the pull request merged. It is
	// what binds a `Workflow-Admission: PR #N` trailer to one specific commit: without
	// the equality check, a trailer copied onto any other commit would read as an
	// admission that pull request never granted.
	MergeCommitSHA string     `json:"merge_commit_sha"`
	ClosedAt       *time.Time `json:"closed_at"`
	Base           GitRef     `json:"base"`
	Head           GitRef     `json:"head"`
	// Mergeable is a tri-state: GitHub computes it asynchronously and returns null while
	// the computation is pending. Nil means "not known yet", never "not mergeable" — a
	// caller that collapses the two admits a PR on evidence GitHub had not produced.
	Mergeable *bool `json:"mergeable"`
	// AutoMerge is non-nil exactly when auto-merge is enabled; its MergeMethod names the
	// method GitHub will use when the conditions clear.
	AutoMerge *AutoMergeRequest `json:"auto_merge"`
	Labels    []Label           `json:"labels"`
}

// GitRef is the branch end of a pull request.
type GitRef struct {
	Ref string `json:"ref"`
	SHA string `json:"sha"`
}

// AutoMergeRequest is GitHub's record of an enabled auto-merge.
type AutoMergeRequest struct {
	MergeMethod string `json:"merge_method"`
}

// Label is one label attached to a pull request or issue.
type Label struct {
	Name string `json:"name"`
}

// LabelNames returns the label names in response order.
func (p PullRequest) LabelNames() []string {
	names := make([]string, 0, len(p.Labels))
	for _, label := range p.Labels {
		names = append(names, label.Name)
	}
	return names
}

// AutoMergeEnabled reports whether auto-merge is armed, and with which method.
func (p PullRequest) AutoMergeEnabled() (bool, string) {
	if p.AutoMerge == nil {
		return false, ""
	}
	return true, p.AutoMerge.MergeMethod
}

// IsMerged reports whether the PR was merged, tolerating the list endpoint's omission of
// the `merged` member by treating a non-null `merged_at` as authoritative.
func (p PullRequest) IsMerged() bool { return p.Merged || p.MergedAt != nil }

// CI conclusions, normalized across the two independent GitHub surfaces that report
// them so callers never branch on which mechanism a repository happens to use.
const (
	CIPassing = "passing"
	CIFailing = "failing"
	CIPending = "pending"
	// CIUnknown is the honest answer when a commit carries neither check runs nor
	// commit statuses: "no CI reported", not "CI passed".
	CIUnknown = ""
)

// ListOpenIssues returns every open issue in the repository, pull requests excluded.
func (c *Client) ListOpenIssues(ctx context.Context, owner, repo string) ([]Issue, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	entries, err := getPaged[Issue](ctx, c, base+"/issues", url.Values{"state": {"open"}})
	if err != nil {
		return nil, err
	}
	issues := make([]Issue, 0, len(entries))
	for _, entry := range entries {
		if !entry.IsPullRequest() {
			issues = append(issues, entry)
		}
	}
	return issues, nil
}

// GetIssue returns one issue by number.
//
// The issues endpoint also serves pull requests, so a caller on an Issue-only route must
// reject a response whose IsPullRequest reports true (spec IR-005, closing DEV-023); this
// method reports the shape rather than deciding the route. A response about any number but
// the requested one is a *NumberMismatchError.
func (c *Client) GetIssue(ctx context.Context, owner, repo string, number int) (*Issue, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	issue, err := getObject[Issue](ctx, c, fmt.Sprintf("%s/issues/%d", base, number))
	if err != nil {
		return nil, err
	}
	if issue.Number != number {
		return nil, &NumberMismatchError{Kind: "issue", Requested: number, Got: issue.Number}
	}
	return issue, nil
}

// ListOpenPullRequests returns every open pull request in the repository, bodies included.
//
// The list response carries each PR's body, which is what lets the one-open-Final rule
// (FR-027) be answered from this single paginated read instead of one GetPullRequest per
// open PR — the round-trip discipline NFR-008 requires.
func (c *Client) ListOpenPullRequests(ctx context.Context, owner, repo string) ([]PullRequest, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	return getPaged[PullRequest](ctx, c, base+"/pulls", url.Values{"state": {"open"}})
}

// GetPullRequest returns one pull request by number.
//
// This is one REST call and it carries everything except mergeStateStatus and
// reviewDecision, which REST does not expose at all; GetPullRequestMergeState fetches
// those in one further GraphQL call. A complete Merge-phase read of one PR is therefore
// two calls, which is the number NFR-008's Merge bound is measured against. A response
// about any number but the requested one is a *NumberMismatchError, as in GetIssue.
func (c *Client) GetPullRequest(ctx context.Context, owner, repo string, number int) (*PullRequest, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	pr, err := getObject[PullRequest](ctx, c, fmt.Sprintf("%s/pulls/%d", base, number))
	if err != nil {
		return nil, err
	}
	if pr.Number != number {
		return nil, &NumberMismatchError{Kind: "pull request", Requested: number, Got: pr.Number}
	}
	return pr, nil
}

// CIState summarizes the CI verdict for a commit with no base-branch context, for a caller
// that holds no Prefetched (internal/ghworkflow/topology.CIState is the summary's path).
//
// It reads the same evidence the Merge gate selects over — check runs, the workflow runs
// when any run comes from GitHub Actions, and the commit statuses — and collapses it with
// SummarizeCI, unpinned because no enforcement was read. A truncated or malformed read is
// an error, never a smaller verdict (NFR-007). A 404 on any surface is an error too: the
// commit is known to exist, so a 404 means the evidence could not be read (EV6).
func (c *Client) CIState(ctx context.Context, owner, repo, ref string) (string, error) {
	if err := ValidateRef(ref); err != nil {
		return CIUnknown, err
	}
	runs, err := c.ListCheckRunsForRef(ctx, owner, repo, ref)
	if err != nil {
		return CIUnknown, err
	}
	var workflows []WorkflowRun
	if NeedsWorkflowRuns(runs) {
		workflows, err = c.ListWorkflowRunsForSHA(ctx, owner, repo, ref)
		if err != nil {
			return CIUnknown, err
		}
	}
	statuses, err := c.ListCommitStatusesForRef(ctx, owner, repo, ref)
	if err != nil {
		return CIUnknown, err
	}
	return SummarizeCI(CheckEvidenceSet{
		Runs: runs, Workflows: workflows, Statuses: statuses,
		Repository: owner + "/" + repo, WebHost: c.WebHost(),
	}, nil), nil
}

// CheckRun is one check run reported for a commit.
//
// The identity members are what make required-check selection order-independent (#261).
// Through payload 1.10 only name, status and conclusion were decoded, so two same-name
// runs on one commit were indistinguishable and the last one in API order decided
// admission — the endpoint lists newest first, so an older failure overwrote a newer
// success and an older success masked a newer failure. App, check suite, start time and
// the Actions job URL are the evidence SelectRequiredCheck orders by; see its contract.
type CheckRun struct {
	ID         int64  `json:"id"`
	Name       string `json:"name"`
	Status     string `json:"status"`
	Conclusion string `json:"conclusion"`
	// StartedAt is null on a queued run. Null is "not yet ordered", never "oldest": the
	// selector treats an unstarted incomplete run as pending rather than letting an older
	// completed success win over it.
	StartedAt   *time.Time `json:"started_at"`
	CompletedAt *time.Time `json:"completed_at"`
	DetailsURL  string     `json:"details_url"`
	HTMLURL     string     `json:"html_url"`
	App         *CheckApp  `json:"app"`
	CheckSuite  *struct {
		ID int64 `json:"id"`
	} `json:"check_suite"`
}

// CheckApp is the GitHub App that produced a check run. Its ID is what a required check
// pinned to an app (classic `checks[].app_id`, ruleset `integration_id`) is matched by.
type CheckApp struct {
	ID   int64  `json:"id"`
	Slug string `json:"slug"`
}

// AppID returns the producing app's ID, or 0 when the response carried none.
func (r CheckRun) AppID() int64 {
	if r.App == nil {
		return 0
	}
	return r.App.ID
}

// SuiteID returns the run's check-suite ID, or 0 when the response carried none.
func (r CheckRun) SuiteID() int64 {
	if r.CheckSuite == nil {
		return 0
	}
	return r.CheckSuite.ID
}

// actionsAppSlug and actionsAppID identify GitHub Actions. The slug is the same on every
// GitHub host; the numeric ID is github.com's (GHES assigns its own). Either one marks a
// run as an Actions run: trusting the slug alone let a run carrying the Actions app ID but
// no slug pass as a non-Actions run and satisfy a pin with no workflow classification at
// all (round 3, EV2).
const (
	actionsAppSlug = "github-actions"
	actionsAppID   = 15368
)

// hasApp reports whether the run names its producing app at all. An app object carrying
// neither an ID nor a slug (`"app":{}`) identifies nothing, so it is the same evidence as
// a missing app object: treating it as present made it a non-Actions producer, so its
// success satisfied an unpinned requirement with no classification and its failure was
// filtered out of a pinned one as "a different app".
func (r CheckRun) hasApp() bool {
	return r.App != nil && (r.App.ID != 0 || r.App.Slug != "")
}

// fromActions reports whether a run was produced by GitHub Actions, the only producer
// whose runs can be tied to a workflow (and so to an event) through the Actions API.
func (r CheckRun) fromActions() bool {
	return r.App != nil && (r.App.Slug == actionsAppSlug || r.App.ID == actionsAppID)
}

// actionsJobPath matches the path of an Actions job URL, `/{owner}/{repo}/actions/runs/
// {run_id}/job/{job_id}`, anchored so nothing can precede or follow it.
var actionsJobPath = regexp.MustCompile(`^/([^/]+/[^/]+)/actions/runs/(\d+)/job/(\d+)/?$`)

// jobRunID returns the Actions workflow-run ID a check run's job URLs name: 0 with ok true
// when the run carries no URL, and ok false when its URLs contradict the run itself.
//
// The check-runs payload names no workflow run directly; the job URL does, and it survives
// a re-run attempt that may move the run into a new check suite. Every URL present must be
// on webHost, name the evaluated repository, and name this run as its job (an Actions job
// ID is its check-run ID), and two URLs must agree. Anything else is a contradiction that
// makes the run unclassifiable — never a silent "no association", which would let the
// suite match alone vouch for a run whose own identity disagrees (round 2 E7, round 3 EV3).
func (r CheckRun) jobRunID(repository, webHost string) (int64, bool) {
	var found int64
	for _, candidate := range []string{r.DetailsURL, r.HTMLURL} {
		if candidate == "" {
			continue
		}
		if repository == "" || webHost == "" {
			return 0, false
		}
		parsed, err := url.Parse(candidate)
		if err != nil || !strings.EqualFold(parsed.Host, webHost) {
			return 0, false
		}
		match := actionsJobPath.FindStringSubmatch(parsed.Path)
		if match == nil || !strings.EqualFold(match[1], repository) {
			return 0, false
		}
		runID, runErr := strconv.ParseInt(match[2], 10, 64)
		jobID, jobErr := strconv.ParseInt(match[3], 10, 64)
		// Run ID 0 is never a real workflow run, and 0 is also this loop's "unset" value:
		// accepting it let `/runs/0/job/N` beside `/runs/200/job/N` pass as agreement when
		// the zero URL came first, so the pair is a contradiction in either order.
		if runErr != nil || jobErr != nil || runID == 0 || jobID != r.ID ||
			(found != 0 && found != runID) {
			return 0, false
		}
		found = runID
	}
	return found, true
}

// startTime is StartedAt with GitHub's zero time (`0001-01-01T00:00:00Z`) read as absent:
// a zero start is "not yet ordered", exactly like null, never "the oldest run" (E7).
func (r CheckRun) startTime() *time.Time {
	if r.StartedAt == nil || r.StartedAt.IsZero() {
		return nil
	}
	return r.StartedAt
}

// WebHost returns the host the web UI (and so Actions job URLs) lives on for this client's
// API: `api.github.com` serves `github.com`, and a GitHub Enterprise Server API under
// `https://HOST/api/v3` serves HOST.
func (c *Client) WebHost() string {
	parsed, err := url.Parse(c.baseURL)
	if err != nil {
		return ""
	}
	return strings.TrimPrefix(strings.ToLower(parsed.Hostname()), "api.")
}

// checkRunsPage is one page of the check-runs endpoint: a JSON object wrapping the list,
// with the collection size the truncation guard compares against.
type checkRunsPage struct {
	TotalCount *int        `json:"total_count"`
	CheckRuns  *[]CheckRun `json:"check_runs"`
}

// total and items satisfy getPagedEnvelope's type constraint; the generic instantiations
// are their only "call sites", which golangci-lint's `unused` pass does not follow —
// hence the suppressions. Deleting them does not remove dead code, it breaks the build.
//
//nolint:unused // satisfies the getPagedEnvelope[CheckRun, checkRunsPage] constraint.
func (p checkRunsPage) total() (int, bool) { return derefTotal(p.TotalCount) }

//nolint:unused // satisfies the getPagedEnvelope[CheckRun, checkRunsPage] constraint.
func (p checkRunsPage) items() ([]CheckRun, bool) { return derefItems(p.CheckRuns) }

// derefTotal reports an envelope's `total_count` and whether the page carried one at all;
// an absent total is an incomplete read, not a total of zero. Its only callers are the
// total() constraint methods, which golangci-lint's `unused` pass does not follow.
//
//nolint:unused // reached through the getPagedEnvelope constraint methods above.
func derefTotal(total *int) (int, bool) {
	if total == nil {
		return 0, false
	}
	return *total, true
}

// derefItems reports an envelope's collection member and whether it was present and
// non-null. `{"total_count":0,"statuses":null}` and a page with the member missing prove
// nothing about the collection, so they are incomplete reads, not empty ones (EV4). Its
// only callers are the items() constraint methods, which `unused` does not follow.
//
//nolint:unused // reached through the getPagedEnvelope constraint methods.
func derefItems[T any](items *[]T) ([]T, bool) {
	if items == nil || *items == nil {
		return nil, false
	}
	return *items, true
}

// CombinedStatus is the commit-status surface external CI services write.
type CombinedStatus struct {
	State      string `json:"state"`
	TotalCount int    `json:"total_count"`
}

// CommitStatus is one commit status. The combined-status endpoint returns only the most
// recent status per context, so supersession among same-context statuses is GitHub's own
// rule rather than an inference made here.
type CommitStatus struct {
	ID        int64      `json:"id"`
	Context   string     `json:"context"`
	State     string     `json:"state"`
	CreatedAt *time.Time `json:"created_at"`
}

type commitStatusPage struct {
	TotalCount *int            `json:"total_count"`
	Statuses   *[]CommitStatus `json:"statuses"`
}

//nolint:unused // satisfies the getPagedEnvelope[CommitStatus, commitStatusPage] constraint.
func (p commitStatusPage) total() (int, bool) { return derefTotal(p.TotalCount) }

//nolint:unused // satisfies the getPagedEnvelope[CommitStatus, commitStatusPage] constraint.
func (p commitStatusPage) items() ([]CommitStatus, bool) { return derefItems(p.Statuses) }

// WorkflowRun is one GitHub Actions workflow run, carried only for the two facts the
// check-runs payload cannot state: which workflow produced a check suite (so a newer run
// of the same workflow provably supersedes an older one) and which event triggered it (so
// manual `workflow_dispatch` runs can be excluded from required-check evidence).
type WorkflowRun struct {
	ID           int64  `json:"id"`
	WorkflowID   int64  `json:"workflow_id"`
	CheckSuiteID int64  `json:"check_suite_id"`
	Event        string `json:"event"`
}

type workflowRunsPage struct {
	TotalCount   *int           `json:"total_count"`
	WorkflowRuns *[]WorkflowRun `json:"workflow_runs"`
}

//nolint:unused // satisfies the getPagedEnvelope[WorkflowRun, workflowRunsPage] constraint.
func (p workflowRunsPage) total() (int, bool) { return derefTotal(p.TotalCount) }

//nolint:unused // satisfies the getPagedEnvelope[WorkflowRun, workflowRunsPage] constraint.
func (p workflowRunsPage) items() ([]WorkflowRun, bool) { return derefItems(p.WorkflowRuns) }

// ListCheckRunsForRef returns every check run for a commit, across every page.
//
// Completeness is the point: the Merge phase decides admission from this list, so a short
// read is not a smaller answer but a wrong one. The reader follows same-origin pagination
// at per_page=100 and refuses to return a list shorter than the response's own
// `total_count` when no next page explains the difference (ErrPaginationTruncated). Runs
// are de-duplicated by ID before that comparison, so overlapping pages that repeat a run
// cannot inflate the count past a real truncation.
func (c *Client) ListCheckRunsForRef(ctx context.Context, owner, repo, ref string) ([]CheckRun, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	if err := ValidateRef(ref); err != nil {
		return nil, err
	}
	return getPagedEnvelope[CheckRun, checkRunsPage](ctx, c,
		fmt.Sprintf("%s/commits/%s/check-runs", base, url.PathEscape(ref)), url.Values{},
		func(run CheckRun) int64 { return run.ID })
}

// ListCommitStatusesForRef returns the latest commit status per context for a commit,
// across every page of the combined-status endpoint.
func (c *Client) ListCommitStatusesForRef(ctx context.Context, owner, repo, ref string,
) ([]CommitStatus, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	if err := ValidateRef(ref); err != nil {
		return nil, err
	}
	return getPagedEnvelope[CommitStatus, commitStatusPage](ctx, c,
		fmt.Sprintf("%s/commits/%s/status", base, url.PathEscape(ref)), url.Values{},
		func(status CommitStatus) int64 { return status.ID })
}

// ListWorkflowRunsForSHA returns every Actions workflow run whose head is sha.
//
// NFR-008: this read is issued only when the commit carries at least one run produced by
// GitHub Actions (see NeedsWorkflowRuns) — it is the sole source of workflow identity and
// trigger event, without which same-name Actions runs from separate check suites can be
// neither ordered nor screened for `workflow_dispatch`.
func (c *Client) ListWorkflowRunsForSHA(ctx context.Context, owner, repo, sha string,
) ([]WorkflowRun, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	if err := ValidateRef(sha); err != nil {
		return nil, err
	}
	return getPagedEnvelope[WorkflowRun, workflowRunsPage](ctx, c, base+"/actions/runs",
		url.Values{"head_sha": {sha}}, func(run WorkflowRun) int64 { return run.ID })
}

// NeedsWorkflowRuns reports whether selecting over runs requires the commit's workflow
// runs. Both CI summaries and the Merge loader ask this one question, so they issue the
// workflow-runs read under the same condition and select over the same evidence.
func NeedsWorkflowRuns(runs []CheckRun) bool {
	for _, run := range runs {
		if run.fromActions() {
			return true
		}
	}
	return false
}

// GetCombinedStatus returns the commit-status rollup for a commit.
func (c *Client) GetCombinedStatus(ctx context.Context, owner, repo, ref string) (*CombinedStatus, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	if err := ValidateRef(ref); err != nil {
		return nil, err
	}
	return getObject[CombinedStatus](ctx, c,
		fmt.Sprintf("%s/commits/%s/status", base, url.PathEscape(ref)))
}

// SummarizeCI collapses a commit's CI evidence into one verdict for the CI column.
//
// It is built on SelectRequiredCheck so the column and the Merge gate never read the same
// evidence two ways (#261, round 2 E8). Each requirement in required is selected exactly
// as Merge selects it; then every check name and status context on the commit is selected
// unpinned, so checks no authority requires still colour the column. A required check with
// no eligible evidence reads `pending` — Merge blocks on it, so the column must not read
// `passing` — while a non-required name whose only runs are ineligible (dispatch-only, or
// Actions runs that cannot be classified) contributes nothing. Evidence that exists but of
// which nothing is eligible, with nothing required, is CIUnknown, never vacuous `passing`.
//
// The column can still read failing while Merge admits — a failing check nobody requires —
// which is the one documented difference. With required nil (the caller could not tie the
// commit to a base branch) pinned requirements cannot be honoured; that is a narrower
// column, never a more permissive Merge gate, which always selects with requirements.
func SummarizeCI(evidence CheckEvidenceSet, required []RequiredCheck) string {
	if len(evidence.Runs) == 0 && len(evidence.Statuses) == 0 {
		return CIUnknown
	}
	var states []CheckResult
	for _, requirement := range required {
		states = append(states, SelectRequiredCheck(requirement, evidence).State)
	}
	seen := map[string]bool{}
	var names []string
	for _, run := range evidence.Runs {
		if !seen[run.Name] {
			seen[run.Name] = true
			names = append(names, run.Name)
		}
	}
	for _, status := range evidence.Statuses {
		if !seen[status.Context] {
			seen[status.Context] = true
			names = append(names, status.Context)
		}
	}
	for _, name := range names {
		if state := SelectRequiredCheck(RequiredCheck{Context: name}, evidence).State; state != CheckMissing {
			states = append(states, state)
		}
	}
	if len(states) == 0 {
		return CIUnknown
	}
	verdict := CIPassing
	for _, state := range states {
		switch state {
		case CheckFailing, CheckAmbiguous:
			return CIFailing
		case CheckPending, CheckMissing:
			verdict = CIPending
		}
	}
	return verdict
}

// CheckResult is the effective state of one required check, as SelectRequiredCheck
// reports it.
type CheckResult string

// Effective required-check states SelectRequiredCheck reports.
const (
	CheckPassing   CheckResult = "passing"
	CheckPending   CheckResult = "pending"
	CheckFailing   CheckResult = "failing"
	CheckMissing   CheckResult = "missing"
	CheckAmbiguous CheckResult = "ambiguous"
)

// RequiredCheck is one required-check requirement as an enforcement authority states it.
// AppID 0 is an unpinned requirement: any app's check run, or a commit status, may
// satisfy it. A pinned requirement is satisfied only by a check run from that app.
type RequiredCheck struct {
	Context string
	AppID   int64
}

// CheckEvidence is the effective result for one required check.
type CheckEvidence struct {
	State CheckResult
	// Status and Conclusion are those of the run or status that decided State, in the
	// check-run vocabulary, so a finding can quote what GitHub reported. They are
	// descriptive only: State is the verdict, and a consumer must derive pass/fail from
	// it, never from Conclusion (a commit status can carry a word outside the check-run
	// vocabulary).
	Status     string
	Conclusion string
	// Detail names the evidence behind a non-passing State for the operator; "" when the
	// state needs no qualification.
	Detail string
}

// CheckEvidenceSet is everything one commit reports that can bear on a required check.
type CheckEvidenceSet struct {
	Runs      []CheckRun
	Workflows []WorkflowRun
	Statuses  []CommitStatus
	// Repository ("owner/name") and WebHost bound the job-URL fallback that ties an
	// Actions run to its workflow run: a URL naming another host or repository associates
	// nothing. Empty disables the fallback.
	Repository string
	WebHost    string
}

// SelectRequiredCheck returns the effective result of one required check on a commit.
//
// The contract, grounded in what the GitHub API states rather than in response order:
//
//   - Eligibility. Runs named req.Context, from req.AppID when the requirement is pinned.
//     A GitHub Actions run is eligible only when it can be tied to its workflow run (by
//     check suite, else by a same-repository job URL) and that workflow run names a
//     nonzero workflow and a non-`workflow_dispatch` event: GitHub does not count manual
//     dispatches toward required checks, and an Actions run the tool cannot classify is
//     indistinguishable from one. Ineligible runs can neither satisfy nor supersede.
//   - Producers. Two runs supersede one another only when they provably come from the
//     same producer: the same Actions workflow, or otherwise the same check suite (a
//     re-requested run). Same name and same app alone is NOT supersession — independent
//     workflows can emit one job name, and GitHub calls that ambiguous.
//   - Within a producer the run with the latest `started_at` is current. A run that has
//     not started (null or zero `started_at`) and is not complete makes the producer
//     pending: it may be the newest, so no older result can be shown to be current. Runs
//     that tie on the latest start time, or completed runs with no start time, are
//     unordered; when their outcomes differ the producer is ambiguous.
//   - Across producers the results are combined, never ranked: all agreeing is that
//     result; a pass beside a failure is ambiguous; otherwise failure, then pending,
//     dominates.
//   - Repeated observations. One run ID seen twice in different states (it changed
//     between page reads) resolves to the not-yet-passing observation, whatever the order.
//   - Commit statuses. The latest dated status for the context (GitHub's own per-context
//     rule) must also pass; an undated status never wins, and statuses that tie, or an
//     undated one that disagrees, are ambiguous. A state outside GitHub's vocabulary
//     blocks. A failing status blocks even beside a passing run; a status alone satisfies
//     an unpinned requirement only.
//
// Run IDs de-duplicate and pick which of several agreeing runs is quoted; they are never
// chronological evidence (that IDs increase is observed, not documented). Every unknown
// resolves to a non-passing state, so Merge stays fail-closed.
func SelectRequiredCheck(req RequiredCheck, evidence CheckEvidenceSet) CheckEvidence {
	index := newWorkflowIndex(evidence)
	var candidates []CheckRun
	for _, run := range evidence.Runs {
		if run.Name != req.Context {
			continue
		}
		// A run with no (or an empty) app object stays a candidate even for a pinned requirement: its app
		// is unknown, not different, so it is unclassifiable evidence (EV2) — never a free
		// pass, and never silently filtered out when it reports a failure.
		if req.AppID != 0 && run.hasApp() && run.AppID() != req.AppID {
			continue
		}
		candidates = append(candidates, run)
	}
	check := selectRuns(candidates, index)
	status := selectStatus(req.Context, evidence.Statuses)

	switch {
	case status.State == CheckFailing, status.State == CheckAmbiguous:
		return status
	case check.State == CheckMissing && req.AppID != 0:
		if check.Detail == "" {
			check.Detail = fmt.Sprintf("no eligible run from the required app %d", req.AppID)
		}
		return check
	case check.State == CheckMissing && status.State != CheckMissing:
		return status
	case check.State == CheckMissing, status.State == CheckMissing:
		return check
	case check.State == CheckAmbiguous, check.State == CheckFailing:
		return check
	case check.State == CheckPending:
		return check
	case status.State == CheckPending:
		return status
	default:
		return check
	}
}

// runClass is how one check run stands against the workflow-runs read.
type runClass int

const (
	runEligible runClass = iota
	runDispatched
	// runUnclassified is evidence the tool cannot place: no (or an empty) app object, an
	// Actions run with no identifiable workflow run, or identity that contradicts itself.
	// It never satisfies a requirement, and when it reports anything but success it blocks
	// one (see selectRuns).
	runUnclassified
)

// workflowIndex answers the two questions the workflow-runs read exists for. A key seen
// twice with disagreeing records is a conflict and classifies nothing (fail closed),
// rather than letting whichever record was read last decide (round 2, E4).
type workflowIndex struct {
	bySuite, byRun             map[int64]WorkflowRun
	conflictSuite, conflictRun map[int64]bool
	repository, webHost        string
}

func newWorkflowIndex(evidence CheckEvidenceSet) workflowIndex {
	index := workflowIndex{
		bySuite: map[int64]WorkflowRun{}, byRun: map[int64]WorkflowRun{},
		conflictSuite: map[int64]bool{}, conflictRun: map[int64]bool{},
		repository: evidence.Repository, webHost: evidence.WebHost,
	}
	for _, run := range evidence.Workflows {
		if run.CheckSuiteID != 0 {
			if prior, ok := index.bySuite[run.CheckSuiteID]; ok && prior != run {
				index.conflictSuite[run.CheckSuiteID] = true
			}
			index.bySuite[run.CheckSuiteID] = run
		}
		if prior, ok := index.byRun[run.ID]; ok && prior != run {
			index.conflictRun[run.ID] = true
		}
		index.byRun[run.ID] = run
	}
	return index
}

// classify returns how a run stands, and its workflow run when identified.
//
// A run with no (or an empty) app object is unclassifiable: it can be neither pinned nor
// screened. A non-Actions run is eligible; it has no workflow to look up. An Actions run
// is eligible only when exactly one consistent workflow-run record vouches for it — a
// conflicting suite (its own, or that of the record its job URL reaches), a conflicting
// workflow-run ID (even beside a direct suite match), a job URL that contradicts the run
// or names a different workflow run than its suite does, a missing event, or workflow_id 0
// (an unknown producer, never a shared one) all leave it unclassifiable.
func (w workflowIndex) classify(run CheckRun) (WorkflowRun, runClass) {
	if !run.hasApp() {
		return WorkflowRun{}, runUnclassified
	}
	if !run.fromActions() {
		return WorkflowRun{}, runEligible
	}
	urlRun, consistent := run.jobRunID(w.repository, w.webHost)
	suite := run.SuiteID()
	if !consistent || w.conflictSuite[suite] || (urlRun != 0 && w.conflictRun[urlRun]) {
		return WorkflowRun{}, runUnclassified
	}
	var found WorkflowRun
	var ok bool
	if suite != 0 {
		found, ok = w.bySuite[suite]
	}
	switch {
	case ok && urlRun != 0 && found.ID != urlRun:
		return WorkflowRun{}, runUnclassified
	case !ok && urlRun != 0:
		found, ok = w.byRun[urlRun]
	}
	// conflictSuite is re-checked on the record actually found: a record reached through
	// the job URL may belong to a suite whose records disagree, which the up-front check
	// on the run's own suite cannot see.
	switch {
	case !ok, w.conflictRun[found.ID], w.conflictSuite[found.CheckSuiteID], found.WorkflowID == 0, found.Event == "":
		return WorkflowRun{}, runUnclassified
	case found.Event == "workflow_dispatch":
		return found, runDispatched
	default:
		return found, runEligible
	}
}

// producerKey groups eligible runs that can supersede one another; see
// SelectRequiredCheck. Runs with no suite are each their own producer.
func producerKey(run CheckRun, workflow WorkflowRun) string {
	switch {
	case workflow.WorkflowID != 0:
		return fmt.Sprintf("app %d workflow %d", run.AppID(), workflow.WorkflowID)
	case run.SuiteID() != 0:
		return fmt.Sprintf("app %d suite %d", run.AppID(), run.SuiteID())
	default:
		return fmt.Sprintf("app %d run %d", run.AppID(), run.ID)
	}
}

// selectRuns reduces same-name candidates to one effective result.
//
// Unclassifiable evidence is asymmetric by design (round 3, EV1): an unclassifiable
// success never counts, but an unclassifiable observation reporting anything else blocks
// the requirement as AMBIGUOUS. Dropping it — as round 2 did whenever an eligible producer
// remained — let an older classified success stand over a newer failure the tool merely
// could not classify. Identified workflow_dispatch runs stay excluded in both directions.
func selectRuns(candidates []CheckRun, index workflowIndex) CheckEvidence {
	dispatched, unclassified, unclassifiedBlocking := 0, 0, 0
	groups := map[string][]CheckRun{}
	var keys []string
	runs, conflicted := distinctRuns(candidates)
	for _, run := range runs {
		workflow, class := index.classify(run)
		if conflicted[run.ID] {
			class = runUnclassified
		}
		switch class {
		case runDispatched:
			dispatched++
			continue
		case runUnclassified:
			unclassified++
			if runState(run) != CheckPassing {
				unclassifiedBlocking++
			}
			continue
		case runEligible:
		}
		key := producerKey(run, workflow)
		if _, seen := groups[key]; !seen {
			keys = append(keys, key)
		}
		groups[key] = append(groups[key], run)
	}
	if unclassifiedBlocking > 0 {
		return ambiguous(fmt.Sprintf("%d run(s) of this check report a non-success result but cannot be "+
			"classified (no app, no identifiable workflow run, or contradictory identity); "+
			"such evidence can neither satisfy the check nor be ignored", unclassifiedBlocking))
	}
	if len(keys) == 0 {
		missing := CheckEvidence{State: CheckMissing}
		switch {
		case unclassified > 0:
			missing.Detail = fmt.Sprintf("%d run(s) could not be classified (no app, no identifiable "+
				"workflow run, or contradictory identity), so they cannot be told apart from "+
				"workflow_dispatch runs", unclassified)
		case dispatched > 0:
			missing.Detail = "only workflow_dispatch runs reported it, and those never satisfy a required check"
		}
		return missing
	}
	slices.Sort(keys)
	results := make([]CheckEvidence, 0, len(keys))
	for _, key := range keys {
		results = append(results, currentInProducer(groups[key]))
	}
	return combineProducers(results)
}

// distinctRuns keeps one observation per run ID and reports which IDs are conflicted.
//
// Overlapping pages can return a run twice at two points in its life. When the copies
// differ only in progress (status, conclusion, times) the observation that is not yet
// passing wins (pending before failing before passing), then a fixed field order, so the
// outcome never depends on which copy was read first (round 2, E4). When they disagree on
// anything that identifies the producer — app, suite, job URLs — the run is conflicted:
// no copy is trustworthy, so selectRuns treats it as unclassifiable (round 3, EV3).
// Runs with no ID cannot be matched and are all kept.
func distinctRuns(runs []CheckRun) ([]CheckRun, map[int64]bool) {
	chosen := map[int64]CheckRun{}
	conflicted := map[int64]bool{}
	var order []int64
	var out []CheckRun
	for _, run := range runs {
		if run.ID == 0 {
			out = append(out, run)
			continue
		}
		prior, seen := chosen[run.ID]
		if !seen {
			order = append(order, run.ID)
			chosen[run.ID] = run
			continue
		}
		if producerIdentity(prior) != producerIdentity(run) {
			conflicted[run.ID] = true
		}
		if worseObservation(run, prior) {
			chosen[run.ID] = run
		}
	}
	slices.Sort(order)
	for _, id := range order {
		out = append(out, chosen[id])
	}
	return out, conflicted
}

// producerIdentity is every field of a run that ties it to a producer.
func producerIdentity(run CheckRun) string {
	slug := ""
	if run.App != nil {
		slug = run.App.Slug
	}
	return fmt.Sprintf("%t\x00%d\x00%s\x00%d\x00%s\x00%s",
		run.App != nil, run.AppID(), slug, run.SuiteID(), run.DetailsURL, run.HTMLURL)
}

func stateRank(state CheckResult) int {
	switch state {
	case CheckPending:
		return 0
	case CheckFailing:
		return 1
	default:
		return 2
	}
}

func worseObservation(a, b CheckRun) bool {
	if ra, rb := stateRank(runState(a)), stateRank(runState(b)); ra != rb {
		return ra < rb
	}
	return observationKey(a) < observationKey(b)
}

func observationKey(run CheckRun) string {
	started := ""
	if at := run.startTime(); at != nil {
		started = at.UTC().Format(time.RFC3339Nano)
	}
	return run.Status + "\x00" + run.Conclusion + "\x00" + started
}

func runState(run CheckRun) CheckResult {
	switch {
	case run.Status != "completed":
		return CheckPending
	case PassingConclusion(run.Conclusion):
		return CheckPassing
	default:
		return CheckFailing
	}
}

func runEvidence(run CheckRun) CheckEvidence {
	return CheckEvidence{State: runState(run), Status: run.Status, Conclusion: run.Conclusion}
}

// currentInProducer applies the within-producer ordering of SelectRequiredCheck.
func currentInProducer(runs []CheckRun) CheckEvidence {
	var latest *time.Time
	for _, run := range runs {
		at := run.startTime()
		if at == nil {
			if run.Status != "completed" {
				evidence := runEvidence(run)
				evidence.Detail = "a run that has not started may supersede every earlier result"
				return evidence
			}
			continue
		}
		if latest == nil || at.After(*latest) {
			latest = at
		}
	}

	var current, unordered []CheckRun
	for _, run := range runs {
		switch at := run.startTime(); {
		case at == nil:
			unordered = append(unordered, run)
		case at.Equal(*latest):
			current = append(current, run)
		}
	}
	if len(current) == 0 {
		current, unordered = unordered, nil
	}
	slices.SortFunc(current, func(a, b CheckRun) int { return cmp.Compare(b.ID, a.ID) })
	chosen := runEvidence(current[0])
	for _, run := range current[1:] {
		if runState(run) != chosen.State {
			return ambiguous("same-name runs from one producer started at the same instant with different results")
		}
	}
	for _, run := range unordered {
		if runState(run) != chosen.State {
			return ambiguous("a completed same-name run has no start time and disagrees with the latest run")
		}
	}
	return chosen
}

// combineProducers merges independent producers' results without ranking them.
func combineProducers(results []CheckEvidence) CheckEvidence {
	var passing, failing, pending, unresolved *CheckEvidence
	for i := range results {
		switch results[i].State {
		case CheckPassing:
			passing = &results[i]
		case CheckFailing:
			failing = &results[i]
		case CheckPending:
			pending = &results[i]
		case CheckAmbiguous:
			unresolved = &results[i]
		}
	}
	switch {
	case unresolved != nil:
		return *unresolved
	case passing != nil && failing != nil:
		return ambiguous(fmt.Sprintf(
			"%d independent producers report this name and disagree; none provably supersedes another", len(results)))
	case failing != nil:
		return *failing
	case pending != nil:
		return *pending
	default:
		return *passing
	}
}

func ambiguous(detail string) CheckEvidence {
	return CheckEvidence{State: CheckAmbiguous, Detail: detail}
}

// selectStatus returns the commit-status result for one context.
//
// The combined endpoint already reduces to the latest status per context, so more than
// one entry per context is an anomaly; it is resolved by a total order that never depends
// on encounter order or on IDs (round 2, E6). The latest dated statuses are current; an
// undated (null or zero `created_at`) status never wins over a dated one; and if any
// current or undated status disagrees with the rest the context is ambiguous.
func selectStatus(statusContext string, statuses []CommitStatus) CheckEvidence {
	var dated, undated []CommitStatus
	for _, status := range statuses {
		if status.Context != statusContext {
			continue
		}
		if status.CreatedAt == nil || status.CreatedAt.IsZero() {
			undated = append(undated, status)
		} else {
			dated = append(dated, status)
		}
	}
	if len(dated) == 0 && len(undated) == 0 {
		return CheckEvidence{State: CheckMissing}
	}
	current := undated
	if len(dated) > 0 {
		latest := dated[0].CreatedAt
		for _, status := range dated[1:] {
			if status.CreatedAt.After(*latest) {
				latest = status.CreatedAt
			}
		}
		current = nil
		for _, status := range dated {
			if status.CreatedAt.Equal(*latest) {
				current = append(current, status)
			}
		}
		current = append(current, undated...)
	}
	// The reported status is fixed by a final tie-break on (state, ID), so two current
	// statuses that agree on the verdict but differ in wording — `failure` and `error` —
	// quote the same one whatever the response order (round 3, EV8).
	slices.SortFunc(current, func(a, b CommitStatus) int {
		return cmp.Or(cmp.Compare(a.State, b.State), cmp.Compare(a.ID, b.ID))
	})
	chosen := statusEvidence(current[0])
	for _, status := range current[1:] {
		if statusEvidence(status).State != chosen.State {
			return ambiguous("commit statuses for this context disagree and none is provably the latest")
		}
	}
	return chosen
}

// statusEvidence maps a commit status onto the selector's states. GitHub documents four
// status states; anything else blocks rather than being guessed at.
func statusEvidence(status CommitStatus) CheckEvidence {
	switch status.State {
	case "success":
		return CheckEvidence{State: CheckPassing, Status: "completed", Conclusion: "success"}
	case "pending":
		return CheckEvidence{State: CheckPending, Status: "pending",
			Detail: "the commit status for this context is pending"}
	case "failure", "error":
		return CheckEvidence{State: CheckFailing, Status: "completed", Conclusion: status.State,
			Detail: fmt.Sprintf("the commit status for this context is %q", status.State)}
	default:
		return CheckEvidence{State: CheckFailing, Status: "completed", Conclusion: "failure",
			Detail: fmt.Sprintf("the commit status for this context has the unrecognized state %q", status.State)}
	}
}

// PassingConclusion reports whether a completed run's conclusion satisfies a required
// check. GitHub treats neutral and skipped as satisfying. Cross-file contract:
// relation.passingConclusion applies the same set in the engine and must stay identical.
func PassingConclusion(conclusion string) bool {
	switch conclusion {
	case "success", "neutral", "skipped":
		return true
	default:
		return false
	}
}

// repoPath builds a repository-scoped request path, validating both identity halves first.
//
// Like orgPath, it is the choke point rather than a convenience: every repository call in
// this package builds its URL here, so an explicit `--repo owner/name` and an
// origin-derived owner cannot reach GitHub without passing IR-001's validator, whatever
// the calling command forgot to check.
func repoPath(owner, repo string) (string, error) {
	if err := ValidateRepository(owner, repo); err != nil {
		return "", err
	}
	return "/repos/" + url.PathEscape(owner) + "/" + url.PathEscape(repo), nil
}

func isNotFound(err error) bool {
	var apiErr *APIError
	return errors.As(err, &apiErr) && apiErr.Status == http.StatusNotFound
}

// getPaged reads every page of a JSON array endpoint at the largest page size GitHub
// accepts, following same-origin `rel="next"` links to exhaustion (NFR-007).
//
// It never returns a short list quietly: a page ceiling, a refused link, and an advertised
// total the decoded entries do not reach are all read failures. A silently truncated list
// is the one failure that looks like success — under-reported open work, a missing
// organization element read as drift, an unseen failing check read as a clear gate.
func getPaged[T any](ctx context.Context, c *Client, path string, query url.Values) ([]T, error) {
	all, err := walkPages(ctx, c, path, query, func(body []byte) ([]T, int, bool, error) {
		if err := requireJSONKind(body, '[', path); err != nil {
			return nil, 0, false, err
		}
		// A `null` element decodes into a zero value without error — a rule with no type, a
		// comment with no body — and would read as a real entry that says nothing. The
		// elements are screened as raw JSON first so any null makes the read fail (EV5).
		var raw []json.RawMessage
		if err := json.Unmarshal(body, &raw); err != nil {
			return nil, 0, false, fmt.Errorf("%w: the response for %s: %w", ErrDecode, path, err)
		}
		for _, element := range raw {
			if string(bytes.TrimSpace(element)) == "null" {
				return nil, 0, false, fmt.Errorf("%w: the response for %s holds a null entry", ErrDecode, path)
			}
		}
		var chunk []T
		if err := json.Unmarshal(body, &chunk); err != nil {
			return nil, 0, false, fmt.Errorf("%w: the response for %s: %w", ErrDecode, path, err)
		}
		return chunk, 0, false, nil
	})
	return all, err
}

// requireJSONKind refuses a successful response whose top-level JSON value is not the kind
// the endpoint documents ('[' for a list, '{' for an object).
//
// encoding/json decodes a `null` body into a nil slice or a zero struct without error, so
// before this guard an HTTP 200 `null` from the rules or protection endpoint read as
// "known, nothing required" and cleared the Merge gate, and a `null` comment list read as
// "no disposition record" and let `close --pr` write a second, contradicting one (#261
// round 2, E1). Refusing here, in the shared decoders, routes every such body onto the
// existing unknown-evidence / operational-error path instead of each caller re-checking.
func requireJSONKind(body []byte, kind byte, path string) error {
	trimmed := bytes.TrimLeft(body, " \t\r\n")
	if len(trimmed) == 0 || trimmed[0] != kind {
		want := "object"
		if kind == '[' {
			want = "array"
		}
		return fmt.Errorf("%w: the response for %s is not a JSON %s", ErrDecode, path, want)
	}
	return nil
}

// getPagedEnvelope reads every page of an endpoint whose pages are JSON *objects* wrapping
// a list plus a `total_count` — the check-runs, commit-status and workflow-runs shape.
//
// The envelope is what makes the truncation guard sharp here: the server states the
// collection size in the body of every page, so a disagreement with the decoded count is
// evidence of truncation rather than an inference. Through 1.6 this endpoint was read
// through the single-object decoder, which discarded both the next link and the total
// (DEV-024); routing it through the paginating reader is what closes that defect.
//
// These reads decide required-check admission, so anything that makes the collection's
// completeness unprovable is an incomplete read (ErrPaginationTruncated), never a smaller
// answer: a page with no `total_count` or a negative one, a `total_count` that changes
// between pages, a missing or null collection member, an entry with no ID (it can be
// neither de-duplicated nor counted), and a distinct-ID count that differs from the
// advertised total in EITHER direction (EV4). Equality is safe because the total is
// already required to be identical on every page: with the collection size fixed, fewer
// distinct IDs is truncation and more is an entry the server's own count does not cover,
// and GitHub documents `total_count` on check runs, the combined status and workflow runs
// as the size of exactly the collection being paged. The comparison is over distinct IDs
// because walkPages compares the raw count, which overlapping pages can inflate.
func getPagedEnvelope[T any, E interface {
	total() (int, bool)
	items() ([]T, bool)
}](ctx context.Context, c *Client, path string, query url.Values, id func(T) int64,
) ([]T, error) {
	advertised, known := 0, false
	all, err := walkPages(ctx, c, path, query, func(body []byte) ([]T, int, bool, error) {
		if err := requireJSONKind(body, '{', path); err != nil {
			return nil, 0, false, err
		}
		var page E
		if err := json.Unmarshal(body, &page); err != nil {
			return nil, 0, false, fmt.Errorf("%w: the response for %s: %w", ErrDecode, path, err)
		}
		total, present := page.total()
		entries, listed := page.items()
		switch {
		case !present:
			return nil, 0, false, fmt.Errorf("%w: a page of %s carries no total_count", ErrPaginationTruncated, path)
		case total < 0:
			return nil, 0, false, fmt.Errorf("%w: a page of %s advertises a negative total_count", ErrPaginationTruncated, path)
		case !listed:
			return nil, 0, false, fmt.Errorf("%w: a page of %s carries no entry list", ErrPaginationTruncated, path)
		case known && total != advertised:
			return nil, 0, false, fmt.Errorf("%w: %s advertised %d entries on its first page and %d on a later one",
				ErrPaginationTruncated, path, advertised, total)
		}
		advertised, known = total, true
		for _, entry := range entries {
			if id(entry) == 0 {
				return nil, 0, false, fmt.Errorf("%w: %s returned an entry with no id", ErrPaginationTruncated, path)
			}
		}
		return entries, total, true, nil
	})
	if err != nil {
		return nil, err
	}
	distinct := map[int64]struct{}{}
	for _, entry := range all {
		distinct[id(entry)] = struct{}{}
	}
	if known && len(distinct) != advertised {
		return nil, fmt.Errorf("%w: %s advertised %d entries but %d distinct entries were returned across every page",
			ErrPaginationTruncated, path, advertised, len(distinct))
	}
	return all, nil
}

// walkPages is the one pagination loop: page ceiling, origin-checked continuation, and the
// truncation comparison all live here so no reader can accidentally omit one.
//
// decode returns the page's entries plus the collection total the page advertised, with
// hasTotal false when the shape carries none. The total from the *first* page is the one
// compared, because GitHub reports the whole-collection size on every page and a later
// page's copy adds nothing.
func walkPages[T any](ctx context.Context, c *Client, path string, query url.Values,
	decode func(body []byte) (entries []T, total int, hasTotal bool, err error),
) ([]T, error) {
	query.Set("per_page", strconv.Itoa(pageSize))
	next := c.baseURL + path + "?" + query.Encode()

	var all []T
	advertised, known := 0, false

	for page := 1; next != ""; page++ {
		if page > maxPages {
			return nil, fmt.Errorf("%w: %s exceeded %d pages", ErrPaginationLimit, path, maxPages)
		}
		body, meta, err := c.get(ctx, next)
		if err != nil && page > 1 {
			// A failure after the first page is a truncated collection, whatever status
			// carried it. The underlying error stays wrapped beside ErrPaginationTruncated so
			// callers still match ErrRateLimited, ErrUnauthorized, context.Canceled and
			// context.DeadlineExceeded (EV9) — except a 404, which is flattened to text: it
			// would otherwise satisfy a caller's "404 means the resource does not exist"
			// branch, discarding page one's evidence as an empty, successful answer.
			if isNotFound(err) {
				return nil, fmt.Errorf("%w: page %d of %s failed after earlier pages were read: %s",
					ErrPaginationTruncated, page, path, err.Error())
			}
			return nil, fmt.Errorf("%w: page %d of %s failed after earlier pages were read: %w",
				ErrPaginationTruncated, page, path, err)
		}
		if err != nil {
			return nil, err
		}
		entries, total, hasTotal, err := decode(body)
		if err != nil {
			return nil, err
		}
		if page == 1 {
			switch {
			case hasTotal:
				advertised, known = total, true
			case meta.hasTotal:
				advertised, known = meta.total, true
			}
		}
		all = append(all, entries...)
		next = meta.next
	}

	// Only an exhausted walk is compared. More entries than advertised is accepted: the
	// total can legitimately grow between page reads, and refusing a read for having seen
	// too much would fail closed on nothing. Fewer is the truncation NFR-007 refuses to
	// present as evidence.
	if known && len(all) < advertised {
		return nil, fmt.Errorf("%w: %s advertised %d entries but %d were returned across every page",
			ErrPaginationTruncated, path, advertised, len(all))
	}
	return all, nil
}

// getObject reads a single JSON object endpoint. It is for genuinely single resources; an
// object that wraps a paginating list belongs in getPagedEnvelope, which is the distinction
// DEV-024 was lost in. A body that is not a JSON object — `null` included — is a decode
// error (see requireJSONKind).
func getObject[T any](ctx context.Context, c *Client, path string) (*T, error) {
	body, _, err := c.get(ctx, c.baseURL+path)
	if err != nil {
		return nil, err
	}
	if err := requireJSONKind(body, '{', path); err != nil {
		return nil, err
	}
	var decoded T
	if err := json.Unmarshal(body, &decoded); err != nil {
		return nil, fmt.Errorf("%w: the response for %s: %w", ErrDecode, path, err)
	}
	return &decoded, nil
}
