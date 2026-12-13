// Package admission classifies the commits on a governed branch against the four
// admission classes ADR 0031 defines, and is the enforcement half of the rule
// `references/pr-standard.md` states (issues #203, #218).
//
// The package is deliberately split: this file owns the rules and knows nothing about
// git, flags, or GitHub, so the whole classification is exercised from table-driven
// tests over literal commits. `commits.go` owns the one `git log` invocation that
// produces those commits and `command.go` owns the CLI surface.
//
// Two decisions shape the rules and are easy to undo by accident.
//
// The exempt path set is a compile-time constant, not a policy option. `policy.toml`
// can only switch the handoff class off (`handoff_admission = "none"`); it cannot widen
// the set. An extensible exempt set is a live bypass surface — an agent could add the
// paths its own change touches and admit itself — which is the escalation the skill
// already refuses (ADR 0031 D2).
//
// A commit with no trailer whose paths are all exempt is reported as an *undeclared*
// handoff commit rather than admitted. `git log` cannot express "touched only these
// paths" for a retrospective audit, and a direct commit must carry a declaration its
// author stands behind, so the paths alone never admit anything.
package admission

import (
	"fmt"
	"regexp"
	"strconv"
	"strings"
)

// TrailerKey is the commit-trailer name every admitted commit carries.
const TrailerKey = "Workflow-Admission"

// Class is the admission class a commit was classified into. Unadmitted is not a class
// a commit can declare: it is what the classifier reports when no class applies.
type Class string

const (
	ClassT0          Class = "T0"
	ClassPullRequest Class = "pull-request"
	ClassHandoff     Class = "handoff"
	ClassRelease     Class = "release"
	ClassUnadmitted  Class = "unadmitted"
)

// Finding codes. Each names one distinguishable way a commit fails to be admitted, so
// an operator reading the report knows which repair applies without rereading the
// standard: a missing declaration, a declaration that does not match the paths, a
// declaration the repository has switched off, or a spelling no class recognizes.
//
// The last two codes are not about a commit but about the range itself, which is the
// other way a green verdict here can be a lie: CodeEmptyRange reports that the run
// examined nothing at all, and CodeFloorUnrelated that the configured floor does not
// lie on the branch it was meant to bound.
const (
	CodeMissing          = "GHW-ADMISSION-MISSING"
	CodeHandoffMixed     = "GHW-ADMISSION-HANDOFF-MIXED"
	CodeHandoffUndeclare = "GHW-ADMISSION-HANDOFF-UNDECLARED"
	CodeHandoffDisabled  = "GHW-ADMISSION-HANDOFF-DISABLED"
	CodeTrailerInvalid   = "GHW-ADMISSION-TRAILER-INVALID"
	CodeTrailerConflict  = "GHW-ADMISSION-TRAILER-CONFLICT"
	CodePullRequestState = "GHW-ADMISSION-PR-NOT-MERGED"
	CodeEmptyRange       = "GHW-ADMISSION-EMPTY-RANGE"
	// CodePullRequestDuplicate: a second commit in the range declaring a `PR #N` an
	// older commit already declared. One pull request lands once; `merge` writes the
	// trailer into one merge or squash commit, and a rebase landing writes none.
	CodePullRequestDuplicate = "GHW-ADMISSION-PR-DUPLICATE"
	// CodePullRequestBase: an online run found the cited pull request merged into a
	// branch this repository does not govern, so its merge commit is not a landing.
	CodePullRequestBase = "GHW-ADMISSION-PR-BASE"
	// CodePullRequestUnverified: an online run asked GitHub for pull request N and got
	// an answer about a different pull request, so the trailer is neither confirmed nor
	// refuted and admits nothing.
	CodePullRequestUnverified = "GHW-ADMISSION-PR-UNVERIFIED"
	CodeFloorUnrelated        = "GHW-ADMISSION-FLOOR-UNRELATED"
)

// HandoffPrefixes and HandoffFiles are the exempt path set, fixed by the standard as
// exactly the document artifacts `agent-handoff` declares as targets. Changing either
// changes the standard, so both ends move together: the same three paths are named in
// `pr-standard.md` and in the managed instruction block the provider renders.
var (
	HandoffPrefixes = []string{"docs/handoff/"}
	HandoffFiles    = []string{"docs/STATUS.md", "docs/TODO.md"}
)

// pullRequestTrailer matches the `PR #N` trailer `merge --pr N` writes. The number is
// captured because an online run verifies it against the merged pull request; offline,
// the well-formed trailer is the whole evidence.
var pullRequestTrailer = regexp.MustCompile(`^PR #(\d+)$`)

// Commit is one commit as the classifier sees it, with no git types in the signature.
//
// Paths is every path the commit's diff names, on both sides of a rename (commits.go
// reads the history with --no-renames precisely so a move cannot hide its source), with
// no normalization: leading and trailing whitespace and non-ASCII bytes are part of the
// filename and are compared as such by IsHandoffPath.
//
// Paths is empty for a merge commit: `git log` reports no diff for a merge unless it is
// asked to pick a parent, and a merge authors no content of its own. The consequence is
// deliberate — a merge commit can never be classified as handoff, so a promotion or a
// GitHub merge commit is admitted by its trailer or not at all.
//
// Parents is the commit's parent SHAs in git's order, first parent first. Classify never
// reads it; landing.go uses it to attribute each commit to the mainline merge that
// landed it, which is how a `PR #N` merge admits the topic commits it brought in.
type Commit struct {
	SHA     string
	Subject string
	Body    string
	Paths   []string
	Parents []string
	IsMerge bool
}

// Rules is the repository's configured admission model.
type Rules struct {
	// HandoffEnabled is false when `handoff_admission = "none"`, which removes the
	// class entirely for a consumer that has not adopted `agent-handoff`.
	HandoffEnabled bool
	// ReleaseSubjectPrefix admits a release commit whose subject begins with it even
	// without a trailer, because release tooling that predates 1.9 writes no trailer.
	// Empty means only an explicit `release` trailer admits a release commit.
	ReleaseSubjectPrefix string
}

// Finding is one commit's classification. A Finding whose Class is not ClassUnadmitted
// and whose Code is empty is an admission; every other Finding blocks.
//
// LandedBy and Landed are the two ends of one merge admission (#275), both additive to
// the 1.9 JSON shape. A commit admitted because a verified `PR #N` merge commit brought
// it in through a non-first parent has Class pull-request, that merge's PullRequest
// number, and LandedBy set to the merge's SHA; the merge's own Finding carries Landed,
// the number of commits it admitted that way. Counts.PullRequest counts only findings
// with an empty LandedBy, so one landed pull request is still one PR admission.
type Finding struct {
	SHA           string `json:"sha"`
	Subject       string `json:"subject"`
	Class         Class  `json:"class"`
	Code          string `json:"code,omitempty"`
	Message       string `json:"message,omitempty"`
	Remediation   string `json:"remediation,omitempty"`
	PullRequest   int    `json:"pull_request,omitempty"`
	OffendingPath string `json:"offending_path,omitempty"`
	LandedBy      string `json:"landed_by,omitempty"`
	Landed        int    `json:"landed,omitempty"`
}

// Admitted reports whether the commit needs no further action.
func (f Finding) Admitted() bool { return f.Code == "" }

// IsHandoffPath reports whether one repository-relative path lies in the exempt set.
func IsHandoffPath(path string) bool {
	for _, prefix := range HandoffPrefixes {
		if strings.HasPrefix(path, prefix) {
			return true
		}
	}
	for _, file := range HandoffFiles {
		if path == file {
			return true
		}
	}
	return false
}

// firstNonHandoffPath returns the path that disqualifies a commit from the handoff
// class, or "" when every path is exempt. The offending path is carried into the
// finding because "this commit is mixed" without naming the file leaves the author to
// re-derive the split by hand.
func firstNonHandoffPath(paths []string) string {
	for _, path := range paths {
		if !IsHandoffPath(path) {
			return path
		}
	}
	return ""
}

// trailerLine matches one `Key: value` line of a git trailer block. The key alphabet is
// git's own — letters, digits, and hyphens — so a prose line containing a colon is not
// mistaken for a trailer.
var trailerLine = regexp.MustCompile(`^[A-Za-z0-9-]+:[ \t]`)

// Trailer returns the single `Workflow-Admission` value a commit declares.
//
// Only the commit message's **final paragraph** is read, and only when that whole
// paragraph is trailer-shaped — which is git's own rule for what a trailer block is.
// Two attacks make this strictness load-bearing rather than pedantic. A pull-request
// author who writes `Workflow-Admission: PR #999` into the middle of a body would
// otherwise hand themselves an admission the tool never granted; and a body ending in
// ordinary prose would otherwise let a *real* trailer be read out of a paragraph git
// does not treat as a trailer block at all, so `git interpret-trailers` and this
// classifier would disagree about the same commit.
//
// Exactly one occurrence is required. A repeated value — even an identical one, which a
// cherry-pick can produce — is a conflict rather than a tolerated duplicate: with two
// lines present, which one a reader or a rewriting tool honors is no longer determined
// by this function alone.
func Trailer(body string) (string, error) {
	paragraph := finalParagraph(body)
	if len(paragraph) == 0 {
		return "", nil
	}
	for _, line := range paragraph {
		if !trailerLine.MatchString(line) {
			// Not a trailer block. A `Workflow-Admission:` line inside it is prose that
			// happens to look like a declaration, and must not admit anything.
			return "", nil
		}
	}
	var value string
	found := 0
	for _, line := range paragraph {
		rest, ok := strings.CutPrefix(line, TrailerKey+":")
		if !ok {
			continue
		}
		found++
		value = strings.TrimSpace(rest)
	}
	if found > 1 {
		return "", fmt.Errorf("commit carries %d %s trailers; exactly one is admitted", found, TrailerKey)
	}
	return value, nil
}

// finalParagraph returns the commit message's last blank-line-separated block, with each
// line right-trimmed. Trailing blank lines are ignored so a message ending in a newline
// still resolves to the block above it.
//
// The block is nil when it is also the message's FIRST paragraph. That paragraph is the
// subject, and a trailer block is by definition one that follows it: without this rule
// a commit whose whole message is `Workflow-Admission: PR #7` declared a class from its
// subject line, and as a merge it would vouch for every commit it landed (#275 review
// A1). Every producer of the trailer — `merge` (mutate/merge.go admissionCommitText)
// and an author's own `git commit -m "subject" -m "trailer"` — writes the trailer as a
// separate paragraph, so no legitimate declaration is lost.
func finalParagraph(body string) []string {
	lines := strings.Split(strings.ReplaceAll(body, "\r\n", "\n"), "\n")
	end := len(lines)
	for end > 0 && strings.TrimSpace(lines[end-1]) == "" {
		end--
	}
	start := end
	for start > 0 && strings.TrimSpace(lines[start-1]) != "" {
		start--
	}
	subjectOnly := true
	for _, line := range lines[:start] {
		if strings.TrimSpace(line) != "" {
			subjectOnly = false
			break
		}
	}
	if subjectOnly {
		return nil
	}
	paragraph := make([]string, 0, end-start)
	for _, line := range lines[start:end] {
		paragraph = append(paragraph, strings.TrimRight(line, " \t"))
	}
	return paragraph
}

// Classify applies the four admission classes to one commit.
//
// Order matters: an explicit trailer is always honored over a subject heuristic, so a
// commit that both declares a class and matches `release_subject_prefix` is judged on
// what its author declared. Subject matching is the fallback only, and only for the
// release class — ADR 0031 rejected subject heuristics for pull-request provenance on
// measured evidence (29 subjects ending in `(#N)` against 4 merged pull requests).
func Classify(commit Commit, rules Rules) Finding {
	finding := Finding{SHA: commit.SHA, Subject: commit.Subject, Class: ClassUnadmitted}

	declared, err := Trailer(commit.Body)
	if err != nil {
		finding.Code = CodeTrailerConflict
		finding.Message = err.Error()
		finding.Remediation = "Amend the commit so its final paragraph is a trailer block carrying exactly one `" +
			TrailerKey + "` trailer."
		return finding
	}

	switch {
	case declared == "":
		return classifyUndeclared(commit, rules, finding)
	case declared == string(ClassT0):
		finding.Class = ClassT0
		return finding
	case declared == "release":
		finding.Class = ClassRelease
		return finding
	case declared == "handoff":
		return classifyHandoff(commit, rules, finding)
	}

	if match := pullRequestTrailer.FindStringSubmatch(declared); match != nil {
		number, convErr := strconv.Atoi(match[1])
		if convErr != nil || number <= 0 {
			finding.Code = CodeTrailerInvalid
			finding.Message = fmt.Sprintf("%q is not a positive pull request number", declared)
			finding.Remediation = "Rewrite the trailer as `" + TrailerKey + ": PR #N`."
			return finding
		}
		finding.Class = ClassPullRequest
		finding.PullRequest = number
		return finding
	}

	finding.Code = CodeTrailerInvalid
	finding.Message = fmt.Sprintf("%q is not one of T0, PR #N, handoff, release", declared)
	finding.Remediation = "Use one of the four admission classes, or route the change through a pull request."
	return finding
}

// classifyHandoff checks the declared handoff class against the paths and the
// repository's configuration. Both refusals are separate codes because the repairs
// differ completely: a mixed commit is split or routed through a pull request, while a
// disabled class means the repository never had the exemption to claim.
func classifyHandoff(commit Commit, rules Rules, finding Finding) Finding {
	if !rules.HandoffEnabled {
		finding.Code = CodeHandoffDisabled
		finding.Message = "this repository sets `handoff_admission = \"none\"`, so the handoff class does not exist here"
		finding.Remediation = "Route the change through a pull request, or adopt `agent-handoff` and restore the default."
		return finding
	}
	if offending := firstNonHandoffPath(commit.Paths); offending != "" {
		finding.Code = CodeHandoffMixed
		finding.Message = fmt.Sprintf("a handoff commit may touch only the handoff paths; %s is not one of them", offending)
		finding.Remediation = "Split the handoff bookkeeping into its own commit and route the rest through a pull request."
		finding.OffendingPath = offending
		return finding
	}
	if len(commit.Paths) == 0 {
		// An empty or merge commit claiming the exemption has nothing to be exempt
		// about, and admitting it would make the class satisfiable by touching nothing.
		finding.Code = CodeHandoffMixed
		finding.Message = "a handoff commit must touch at least one handoff path"
		finding.Remediation = "Route the change through a pull request."
		return finding
	}
	finding.Class = ClassHandoff
	return finding
}

// classifyUndeclared handles a commit that carries no trailer at all: the release
// subject fallback, the undeclared-handoff report, and otherwise the plain miss.
func classifyUndeclared(commit Commit, rules Rules, finding Finding) Finding {
	if rules.ReleaseSubjectPrefix != "" && strings.HasPrefix(commit.Subject, rules.ReleaseSubjectPrefix) {
		finding.Class = ClassRelease
		return finding
	}
	if rules.HandoffEnabled && len(commit.Paths) > 0 && firstNonHandoffPath(commit.Paths) == "" {
		finding.Code = CodeHandoffUndeclare
		finding.Message = "every path is a handoff path, but the commit declares no admission class"
		finding.Remediation = "Amend the commit to carry `" + TrailerKey + ": handoff`."
		return finding
	}
	finding.Code = CodeMissing
	finding.Message = "the commit carries no `" + TrailerKey + "` trailer"
	finding.Remediation = "Route the change through `merge --pr N`, or declare T0, handoff, or release if one of them applies."
	return finding
}
