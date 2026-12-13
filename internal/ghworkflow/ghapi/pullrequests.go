package ghapi

// The pull-request surface the 1.7 paired commands need: the reads that populate the
// relationship engine's topology, and the four mutations `ready`, `merge`, and `close --pr`
// perform (spec FR-032, FR-033, FR-034).
//
// Every method here returns plain typed structs. Assembling them into the engine's
// topology is the command layer's job, deliberately: the engine is pure and must not learn
// about HTTP, and this package must not learn about findings.
//
// Which calls are GraphQL and why is documented in graphql.go; the rest is REST.

import (
	"context"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// isHexObjectID reports whether s is a well-formed Git object id: 40 hex characters for
// SHA-1 or 64 for SHA-256, either case (GitHub accepts both from callers, though it
// currently issues only SHA-1). Used to fail closed on MergePullRequest's headSHA before
// any request is built, rather than letting a malformed or empty value pass through and
// be sent (or, with `omitempty`, silently dropped, defeating the conditional-merge guard).
func isHexObjectID(s string) bool {
	if len(s) != 40 && len(s) != 64 {
		return false
	}
	for _, r := range s {
		switch {
		case r >= '0' && r <= '9':
		case r >= 'a' && r <= 'f':
		case r >= 'A' && r <= 'F':
		default:
			return false
		}
	}
	return true
}

// Comment is one issue or pull-request conversation comment.
type Comment struct {
	Author    string    `json:"-"`
	Body      string    `json:"body"`
	CreatedAt time.Time `json:"created_at"`
	User      struct {
		Login string `json:"login"`
	} `json:"user"`
}

// AuthorLogin returns the comment author's login, reading through the nested `user` object
// GitHub actually sends. The flat Author member exists for callers constructing fixtures.
func (c Comment) AuthorLogin() string {
	if c.Author != "" {
		return c.Author
	}
	return c.User.Login
}

// PullRequestMergeState carries the two PullRequest facts REST does not expose.
//
// MergeStateStatus is GitHub's own summary of whether protection would presently allow the
// merge (BLOCKED, BEHIND, CLEAN, DIRTY, UNSTABLE, DRAFT, HAS_HOOKS, UNKNOWN); ReviewDecision
// is APPROVED, CHANGES_REQUESTED, REVIEW_REQUIRED, or empty when the repository requires no
// review. Empty means "GitHub reported nothing", never a satisfied condition — the Merge
// phase treats unknown evidence as a finding (ERR-013), not as a pass.
type PullRequestMergeState struct {
	NodeID           string
	MergeStateStatus string
	ReviewDecision   string
}

const mergeStateQuery = `query($owner:String!,$name:String!,$number:Int!){
  repository(owner:$owner,name:$name){
    pullRequest(number:$number){ id mergeStateStatus reviewDecision }
  }
}`

// GetPullRequestMergeState performs the one GraphQL read that completes a PR's Merge-phase
// evidence. Combined with GetPullRequest it is two calls for one pull request.
func (c *Client) GetPullRequestMergeState(ctx context.Context, owner, repo string, number int,
) (*PullRequestMergeState, error) {
	if err := ValidateRepository(owner, repo); err != nil {
		return nil, err
	}
	var data struct {
		Repository struct {
			PullRequest struct {
				ID               string `json:"id"`
				MergeStateStatus string `json:"mergeStateStatus"`
				ReviewDecision   string `json:"reviewDecision"`
			} `json:"pullRequest"`
		} `json:"repository"`
	}
	if err := c.graphql(ctx, mergeStateQuery, map[string]any{
		"owner": owner, "name": repo, "number": number,
	}, &data); err != nil {
		return nil, err
	}
	pr := data.Repository.PullRequest
	return &PullRequestMergeState{
		NodeID:           pr.ID,
		MergeStateStatus: pr.MergeStateStatus,
		ReviewDecision:   pr.ReviewDecision,
	}, nil
}

// ListIssueComments returns every comment on an issue or pull request, across every page.
//
// The issues endpoint is correct for both: GitHub stores a PR's conversation comments as
// issue comments, and the pulls comments endpoint returns review comments on diff lines
// instead — a different collection that would never contain the `Final-Disposition:` record
// FR-034 writes and Post-merge disposition looks for.
func (c *Client) ListIssueComments(ctx context.Context, owner, repo string, number int) ([]Comment, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	return getPaged[Comment](ctx, c, fmt.Sprintf("%s/issues/%d/comments", base, number), url.Values{})
}

// CreateComment posts one comment on an issue or pull request.
//
// FR-034 requires the disposition record to exist before the PR is closed, so this call is
// ordered first in that sequence: a comment written after a failed close is recoverable
// evidence, while a close without the record leaves a terminal PR whose disposition no
// later read can reconstruct.
func (c *Client) CreateComment(ctx context.Context, owner, repo string, number int, body string,
) (*Comment, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	if body == "" {
		return nil, fmt.Errorf("no comment body to post on %s/%s#%d", owner, repo, number)
	}
	payload := struct {
		Body string `json:"body"`
	}{Body: body}

	var created Comment
	if err := c.send(ctx, http.MethodPost,
		fmt.Sprintf("%s/issues/%d/comments", base, number), payload, &created); err != nil {
		return nil, err
	}
	return &created, nil
}

const markReadyMutation = `mutation($id:ID!){
  markPullRequestReadyForReview(input:{pullRequestId:$id}){ pullRequest{ id isDraft } }
}`

// MarkPullRequestReady clears a pull request's draft state (GraphQL; REST cannot).
//
// It is idempotent in the sense the paired `ready` command needs: GitHub accepts the
// mutation on an already-ready PR, so a resumed run after a partial failure converges
// rather than refusing.
func (c *Client) MarkPullRequestReady(ctx context.Context, nodeID string) error {
	if nodeID == "" {
		return fmt.Errorf("no pull-request node id to mark ready")
	}
	return c.graphql(ctx, markReadyMutation, map[string]any{"id": nodeID}, nil)
}

const enableAutoMergeMutation = `mutation($id:ID!,$method:PullRequestMergeMethod!,$oid:GitObjectID!){
  enablePullRequestAutoMerge(input:{pullRequestId:$id,mergeMethod:$method,expectedHeadOid:$oid}){
    pullRequest{ id autoMergeRequest{ mergeMethod } }
  }
}`

// EnableAutoMerge arms auto-merge with the given method (GraphQL; REST cannot).
//
// Arming auto-merge hands the outcome to GitHub, which is why FR-033 keeps observation
// responsibility with the caller: this call succeeding means the request was accepted, not
// that the pull request merged.
//
// expectedHeadOid carries the same guarantee `sha` gives MergePullRequest, and matters
// more here: the window between the caller's gate read and the actual merge is owned by
// GitHub and can be arbitrarily long, so without it a push landing after this call merges
// content that never passed the Merge phase. It is required rather than optional — an
// empty value is refused locally — because "arm auto-merge on whatever the head turns out
// to be" is not a request this tool has any reason to make. GitHub answers a head that has
// moved with a mutation error, which the caller resolves by revalidating.
func (c *Client) EnableAutoMerge(ctx context.Context, nodeID, method, expectedHeadOid string) error {
	if nodeID == "" {
		return fmt.Errorf("no pull-request node id to enable auto-merge on")
	}
	if expectedHeadOid == "" {
		return fmt.Errorf("no validated head SHA to arm auto-merge against")
	}
	enum, err := graphqlMergeMethod(method)
	if err != nil {
		return err
	}
	return c.graphql(ctx, enableAutoMergeMutation,
		map[string]any{"id": nodeID, "method": enum, "oid": expectedHeadOid}, nil)
}

// MergeResult is GitHub's answer to a merge request.
type MergeResult struct {
	SHA     string `json:"sha"`
	Merged  bool   `json:"merged"`
	Message string `json:"message"`
}

// MergePullRequest admits a pull request (REST PUT .../pulls/{n}/merge).
//
// headSHA is sent as `sha` and is not optional in practice: it makes the merge conditional
// on the branch head the caller validated. Without it, a push landing between validation
// and admission would be merged as though it had passed the Merge phase — the exact race
// the paired command exists to close. A mismatch comes back as 409, which the caller
// resolves by revalidating rather than retrying. Because the guard exists to close that
// race, this method itself refuses a headSHA that is empty or not a well-formed 40- or
// 64-character hex object id before any request is built, rather than trusting the caller
// to have validated it upstream.
func (c *Client) MergePullRequest(ctx context.Context, owner, repo string, number int,
	method, headSHA, commitTitle, commitMessage string,
) (*MergeResult, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	normalizedMethod := strings.ToLower(strings.TrimSpace(method))
	switch normalizedMethod {
	case MergeMethodMerge, MergeMethodSquash, MergeMethodRebase:
	default:
		return nil, fmt.Errorf("merge method %q is not one of merge, squash, rebase", method)
	}
	if !isHexObjectID(headSHA) {
		return nil, fmt.Errorf("head SHA %q is not a 40- or 64-character hex object id", headSHA)
	}
	// GitHub's REST merge endpoint only accepts the lowercase enum spelling, so the
	// normalized value is what goes on the wire, not the caller's original casing (a
	// caller-passed "Squash" would otherwise pass local validation and then fail remotely).
	// `commit_title` and `commit_message` are the subject and body GitHub writes into
	// the merge or squash commit it creates, and the body is how the
	// `Workflow-Admission: PR #N` trailer becomes part of the repository's own history
	// (ADR 0031 D1). GitHub applies both to the `merge` and `squash` methods only — a
	// rebase replays the topic branch's original commits and creates nothing these
	// fields could reach, so a rebase-merged pull request carries no trailer and the
	// classifier must be told about it some other way. Empty leaves GitHub's own
	// composition untouched, which is what every caller that does not need the trailer
	// wants.
	//
	// Both values are the caller's responsibility to sanitize. GitHub composes its
	// defaults from the pull request's title and body, which are author-controlled, so
	// a caller that passes either of them through unchanged writes whatever the author
	// wrote — including a forged trailer and any terminal control sequence — into the
	// repository's permanent history. `mutate` builds both from tool-owned text.
	payload := struct {
		MergeMethod   string `json:"merge_method"`
		SHA           string `json:"sha"`
		CommitTitle   string `json:"commit_title,omitempty"`
		CommitMessage string `json:"commit_message,omitempty"`
	}{
		MergeMethod: normalizedMethod, SHA: headSHA,
		CommitTitle: commitTitle, CommitMessage: commitMessage,
	}

	var result MergeResult
	if err := c.send(ctx, http.MethodPut,
		fmt.Sprintf("%s/pulls/%d/merge", base, number), payload, &result); err != nil {
		return nil, err
	}
	// A 2xx answer with `merged: false` carries GitHub's reason in Message, and mutate
	// relays it into a step message and the returned error, which cli prints to stderr.
	// It is remote text like any error body, so it is bounded here, where it is decoded,
	// rather than trusted to every caller (#265).
	result.Message = boundedMessage(result.Message)
	return &result, nil
}

// PullRequestFile is one path a pull request changes. A rename reports both names, and
// both matter to the landing proof: a diff restricted to the new name alone would not
// notice that the old path is still present on the integration branch.
type PullRequestFile struct {
	Filename         string `json:"filename"`
	PreviousFilename string `json:"previous_filename"`
}

// ListPullRequestFiles returns every path the pull request changes, across every page.
//
// Completeness is the point: the paths bound the landing proof's diff, and a short read
// would produce a proof that passes by not looking at the file that failed to land.
// getPaged fails closed on an unexplained short read (NFR-007).
func (c *Client) ListPullRequestFiles(ctx context.Context, owner, repo string, number int,
) ([]PullRequestFile, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	return getPaged[PullRequestFile](ctx, c,
		fmt.Sprintf("%s/pulls/%d/files", base, number), url.Values{})
}

// RepositoryMergeSettings is which merge methods the repository permits.
//
// Known distinguishes "the repository said so" from "we could not ask". FR-033's fallback
// preference order picks the first *live-permitted* method, so a caller that read Known
// false must not fall back to a method the repository may forbid.
type RepositoryMergeSettings struct {
	AllowSquash         bool `json:"allow_squash_merge"`
	AllowRebase         bool `json:"allow_rebase_merge"`
	AllowMerge          bool `json:"allow_merge_commit"`
	DeleteBranchOnMerge bool `json:"delete_branch_on_merge"`
	Known               bool `json:"-"`
}

// GetRepositoryMergeSettings reads the repository's permitted merge methods.
func (c *Client) GetRepositoryMergeSettings(ctx context.Context, owner, repo string,
) (*RepositoryMergeSettings, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	settings, err := getObject[RepositoryMergeSettings](ctx, c, base)
	if err != nil {
		return nil, err
	}
	settings.Known = true
	return settings, nil
}

// BranchEnforcement is what the repository currently enforces on a branch.
//
// Known is the load-bearing member. Absent protection and unreadable protection are
// different answers to the Merge phase: the first permits admission, the second is
// evidence-unknown and fails closed (ERR-013). A 404 from either endpoint means the
// resource does not exist — no ruleset, no classic protection — and is therefore knowledge.
// A 403, a 5xx, or a transport failure is not, and returns Known false rather than an
// empty enforcement set that would read identically to "nothing is enforced".
type BranchEnforcement struct {
	Known bool
	// RequiredStatusChecks is every required context name, in authority order.
	RequiredStatusChecks []string
	// RequiredChecks carries the same requirements with the app each authority pins them
	// to (classic `checks[].app_id`, ruleset `integration_id`; 0 when unpinned). A context
	// both authorities require appears once per authority, because each requirement binds
	// on its own and they may pin different apps.
	RequiredChecks []RequiredCheck
	RequiresReview bool
	// Source names where the evidence came from — "rules", "protection", "rules+protection",
	// or "none" — so a finding can say which authority it read.
	Source string
}

// branchRule is one entry of the rules endpoint's flat array of active rules.
//
// Parameters and its list are pointers so absence and null stay distinguishable from
// "present and empty": a `required_status_checks` or `pull_request` rule whose parameters
// are missing or null states a requirement without saying what it is, and must read as
// unknown enforcement rather than "nothing required" (round 3, EV5). Rule types the tool
// does not model are ignored on purpose; they carry no requirement this gate evaluates.
type branchRule struct {
	Type       string `json:"type"`
	Parameters *struct {
		RequiredStatusChecks *[]struct {
			Context       string `json:"context"`
			IntegrationID *int64 `json:"integration_id"`
		} `json:"required_status_checks"`
		RequiredApprovingReviewCount int `json:"required_approving_review_count"`
	} `json:"parameters"`
}

// branchProtection is the classic branch-protection response.
type branchProtection struct {
	// RequiredStatusChecks follows GitHub's documented shape, in which `contexts` and
	// `checks` are both required members. A present object carrying neither (`{}`) is
	// malformed and reads as unknown enforcement, never as "nothing required" (EV5).
	RequiredStatusChecks *struct {
		Contexts *[]string `json:"contexts"`
		// Checks is the app-aware form of Contexts. GitHub normally returns both naming the
		// same contexts; a context in Checks carries its app pin, and a context in Contexts
		// alone is still required, unpinned.
		Checks *[]struct {
			Context string `json:"context"`
			AppID   *int64 `json:"app_id"`
		} `json:"checks"`
	} `json:"required_status_checks"`
	RequiredPullRequestReviews *struct {
		RequiredApprovingReviewCount int `json:"required_approving_review_count"`
	} `json:"required_pull_request_reviews"`
}

// GetBranchEnforcement reads both enforcement authorities for a branch and merges them.
//
// Both are read because either can exist alone: rulesets are the current mechanism and
// classic protection is still live on older repositories, and a repository may carry both
// with different required checks. Requirements are unioned rather than preferred, because
// a merge must satisfy every authority that applies, not the one this client happened to
// consult first.
func (c *Client) GetBranchEnforcement(ctx context.Context, owner, repo, branch string,
) (*BranchEnforcement, error) {
	base, err := repoPath(owner, repo)
	if err != nil {
		return nil, err
	}
	if err := ValidateRef(branch); err != nil {
		return nil, err
	}
	escaped := url.PathEscape(branch)
	evidence := &BranchEnforcement{Known: true}
	sources := make([]string, 0, 2)

	rules, err := getPaged[branchRule](ctx, c,
		fmt.Sprintf("%s/rules/branches/%s", base, escaped), url.Values{})
	switch {
	case err != nil && !isNotFound(err):
		return &BranchEnforcement{Known: false}, nil
	case err == nil && len(rules) > 0:
		sources = append(sources, "rules")
		for _, rule := range rules {
			switch rule.Type {
			case "":
				// A rule with no type cannot be classified, and it may be the one carrying
				// required checks; skipping it as "unmodelled" would let a merge clear
				// requirements the server enforces. Unmodelled NAMED types stay ignored.
				return &BranchEnforcement{Known: false}, nil
			case "required_status_checks":
				if rule.Parameters == nil || rule.Parameters.RequiredStatusChecks == nil {
					return &BranchEnforcement{Known: false}, nil
				}
				for _, check := range *rule.Parameters.RequiredStatusChecks {
					if !evidence.require(check.Context, check.IntegrationID) {
						return &BranchEnforcement{Known: false}, nil
					}
				}
			case "pull_request":
				if rule.Parameters == nil {
					return &BranchEnforcement{Known: false}, nil
				}
				if rule.Parameters.RequiredApprovingReviewCount > 0 {
					evidence.RequiresReview = true
				}
			}
		}
	}

	protection, err := getObject[branchProtection](ctx, c,
		fmt.Sprintf("%s/branches/%s/protection", base, escaped))
	switch {
	case err != nil && !isNotFound(err):
		return &BranchEnforcement{Known: false}, nil
	case err == nil:
		sources = append(sources, "protection")
		if required := protection.RequiredStatusChecks; required != nil {
			if required.Contexts == nil && required.Checks == nil {
				return &BranchEnforcement{Known: false}, nil
			}
			// The required set is the UNION of the two lists. Taking `checks` alone whenever
			// it was non-empty dropped any context present only in `contexts`, so a failing
			// check named there was never evaluated and the gate cleared (round 2, E2).
			pinned := map[string]bool{}
			if required.Checks != nil {
				for _, check := range *required.Checks {
					if !evidence.require(check.Context, check.AppID) {
						return &BranchEnforcement{Known: false}, nil
					}
					pinned[check.Context] = true
				}
			}
			if required.Contexts != nil {
				for _, checkContext := range *required.Contexts {
					if pinned[checkContext] {
						continue
					}
					if !evidence.require(checkContext, nil) {
						return &BranchEnforcement{Known: false}, nil
					}
				}
			}
		}
		if protection.RequiredPullRequestReviews != nil &&
			protection.RequiredPullRequestReviews.RequiredApprovingReviewCount > 0 {
			evidence.RequiresReview = true
		}
	}

	evidence.Source = "none"
	if len(sources) > 0 {
		evidence.Source = joinSources(sources)
	}
	return evidence, nil
}

// require records one required check, and reports false for an entry that names no
// context (a `null` list element decodes to one), which the caller turns into unknown
// enforcement. A null or non-positive app ID is unpinned: GitHub reports `-1` or null for
// "any source", and either way no single app is required.
//
// Invariant: require is the ONLY writer of RequiredStatusChecks and RequiredChecks, which
// is what keeps the two slices index-aligned (entry i of each is the same requirement).
// Append to either anywhere else and the names the engine iterates stop matching the
// requirements the selector evaluates.
func (e *BranchEnforcement) require(checkContext string, appID *int64) bool {
	if checkContext == "" {
		return false
	}
	pinned := int64(0)
	if appID != nil && *appID > 0 {
		pinned = *appID
	}
	e.RequiredStatusChecks = append(e.RequiredStatusChecks, checkContext)
	e.RequiredChecks = append(e.RequiredChecks, RequiredCheck{Context: checkContext, AppID: pinned})
	return true
}

func joinSources(sources []string) string {
	out := sources[0]
	for _, source := range sources[1:] {
		out += "+" + source
	}
	return out
}
