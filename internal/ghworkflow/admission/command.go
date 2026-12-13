package admission

// `gh-workflow admission --branch B` (ADR 0031 D3): the classifier that gives the
// admission rule an enforcement mechanism it had none of through payload 1.8.
//
// The subcommand registers itself, so wiring it into the binary is a blank import in
// cmd/gh-workflow rather than an edit to shared dispatch code.

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"sort"
	"strings"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/policy"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/render"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
)

func init() {
	cli.Register(&cli.Command{
		Name:    "admission",
		Summary: "classify how each commit on a governed branch was admitted (offline-capable)",
		Run:     run,
	})
}

// Report is the whole result of one run, in the shape the JSON output marshals.
type Report struct {
	Branch  string `json:"branch"`
	Since   string `json:"since,omitempty"`
	Offline bool   `json:"offline"`
	Commits int    `json:"commits"`
	// Excluded is how many commits the floor kept out of the range. It is reported
	// alongside Commits so the scope of the exemption the floor grants is visible in
	// the evidence rather than left to be inferred.
	Excluded int       `json:"excluded"`
	Counts   Counts    `json:"counts"`
	Findings []Finding `json:"findings"`
}

// Counts is the per-class census. It is reported even on a clean run because the shape
// of a repository's admissions is the evidence that the check is not vacuous. An
// all-zero census can no longer accompany a zero exit — an empty range is refused with
// CodeEmptyRange — but the census still shows a reader *what* was attested.
//
// LandedByMerge (additive in 1.11) counts the commits admitted by a verified `PR #N`
// merge commit rather than by a trailer of their own, so the six buckets still sum to
// Report.Commits while PullRequest keeps meaning "pull requests that landed".
type Counts struct {
	T0            int `json:"t0"`
	PullRequest   int `json:"pull_request"`
	LandedByMerge int `json:"landed_by_merge"`
	Handoff       int `json:"handoff"`
	Release       int `json:"release"`
	Unadmitted    int `json:"unadmitted"`
}

func run(ctx context.Context, env *cli.Env, args []string) error {
	fs := flag.NewFlagSet("admission", flag.ContinueOnError)
	fs.SetOutput(env.Stderr)
	var (
		branch = fs.String("branch", "", "governed branch to classify (default: the configured integration branch)")
		since  = fs.String("since", "", "exclusive lower bound: the last commit exempt from enforcement; only commits "+
			"after it are classified (default: the configured admission_floor)")
		policyPath = fs.String("policy", "", "path to policy.toml (default: "+cli.DefaultPolicyPath+" in this checkout)")
		repoFlag   = fs.String("repo", "", "owner/name to verify PR trailers against (default: this checkout's origin)")
		offline    = fs.Bool("offline", false, "classify without any GitHub call; PR trailers are taken at face value")
		output     = fs.String("output", string(cli.OutputHuman), "output format: human or json")
	)
	fs.Usage = func() {
		_, _ = fmt.Fprint(env.Stderr, "Usage: gh-workflow admission --branch B [--since REF] [--offline] [flags]\n\n"+
			"Classifies every commit in the range against the four admission classes and\n"+
			"exits 1 listing the commits no class admits. Read-only: it never writes to the\n"+
			"repository or to GitHub.\n\n"+
			"The floor (--since, or admission_floor) is an exclusive lower bound: it names the\n"+
			"last commit exempt from enforcement, and the range is floor..branch. A floor at\n"+
			"the branch tip selects no commits and exits 1 with "+CodeEmptyRange+"\n"+
			"until the first commit after it lands.\n\n"+
			"A commit that reached the branch through a non-first parent of a merge commit\n"+
			"carrying a valid `"+TrailerKey+": PR #N` trailer is admitted by that merge.\n"+
			"A merge without one admits nothing it brought in.\n\nFlags:\n")
		fs.PrintDefaults()
	}
	if err := fs.Parse(args); err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return err
		}
		return &cli.UsageError{Err: err}
	}
	if fs.NArg() > 0 {
		return cli.Usagef("unexpected argument %q; admission takes flags only", fs.Arg(0))
	}
	mode, err := cli.ParseOutputMode(*output)
	if err != nil {
		return cli.Usagef("%v", err)
	}

	settings, err := loadSettings(env, *policyPath, *branch, *since)
	if err != nil {
		return err
	}
	// The floor is validated before the history is read, so an unrelated floor is
	// reported as the configuration error it is rather than as a surprising range.
	excluded, err := ExcludedByFloor(ctx, env.WorkDir, settings.Range)
	if err != nil {
		return err
	}
	commits, err := ReadCommits(ctx, env.WorkDir, settings.Range)
	if err != nil {
		return err
	}
	landedBy, err := landers(commits)
	if err != nil {
		return err
	}
	report := classifyAll(commits, settings.Rules, settings.Range, *offline)
	report.Excluded = excluded
	// PR provenance is verified against live state when it can be: the trailer is
	// written by `merge`, but a hand-written one is exactly the forgery an offline check
	// cannot see. A failure here is operational and aborts, rather than silently
	// degrading to the offline answer under a name that promised more.
	//
	// ORDERING CONTRACT, in three steps. Mainline trailers are verified first, because a
	// merge may vouch for the commits it landed only once its own trailer is proven;
	// applyLandings then admits those commits; and only the introduced commits no
	// verified merge vouched for are verified last, on their own trailers. Verifying
	// everything up front would query GitHub for trailers on ungoverned topic commits —
	// and abort the whole run on a stale or foreign number there — although a verified
	// merge makes those trailers irrelevant.
	verifier := &prVerifier{env: env, repoFlag: *repoFlag}
	if !*offline {
		if err := verifier.verify(ctx, report, func(f Finding) bool { return landedBy[f.SHA] == "" }); err != nil {
			return err
		}
	}
	applyLandings(report, landedBy)
	if !*offline {
		if err := verifier.verify(ctx, report, func(f Finding) bool {
			return landedBy[f.SHA] != "" && f.LandedBy == ""
		}); err != nil {
			return err
		}
	}
	report.Counts = tally(report.Findings)

	if err := write(report, mode, env); err != nil {
		return err
	}
	if report.Commits == 0 {
		return fmt.Errorf("%s: the range %s resolves to zero commits, so this run attests nothing "+
			"(the floor is an exclusive lower bound)", CodeEmptyRange, settings.Range.spec())
	}
	if report.Counts.Unadmitted > 0 {
		return fmt.Errorf("%d of %d commits on %s are not admitted by any class",
			report.Counts.Unadmitted, report.Commits, settings.Range.Branch)
	}
	return nil
}

// settings is the resolved configuration for one run: which range, under which rules.
type settings struct {
	Range Range
	Rules Rules
}

// loadSettings resolves flags against the rendered policy.
//
// An explicit flag always wins, and the policy supplies the rest. A run with neither a
// `--branch` nor an `integration_branch` is a usage error rather than a default to the
// checkout's current HEAD: classifying whatever branch happened to be checked out would
// report a verdict about a branch the caller never named.
func loadSettings(env *cli.Env, policyPath, branch, since string) (*settings, error) {
	resolved, err := resolvePolicy(env, policyPath)
	if err != nil {
		return nil, err
	}
	if branch == "" {
		branch = resolved.IntegrationBranch
	}
	if branch == "" {
		return nil, cli.Usagef("pass --branch, or set `integration_branch` in policy.toml")
	}
	if since == "" {
		since = resolved.AdmissionFloor
	}
	return &settings{
		Range: Range{Branch: branch, Since: since},
		Rules: Rules{
			HandoffEnabled:       resolved.HandoffAdmission != policy.HandoffAdmissionNone,
			ReleaseSubjectPrefix: resolved.ReleaseSubjectPrefix,
		},
	}, nil
}

// resolvePolicy loads the rendered policy, tolerating its absence.
//
// Unlike `audit`, this subcommand has a complete and correct behavior with no policy at
// all: the four options all default, and `--branch` can supply the only value that has
// no default. Requiring the file would make the classifier unusable in exactly the
// place it is most useful — a fresh checkout, or a repository mid-adoption.
func resolvePolicy(env *cli.Env, explicit string) (*policy.Policy, error) {
	path := explicit
	if path == "" {
		found, err := cli.ResolveRepoFile(env.WorkDir, cli.DefaultPolicyPath)
		if err != nil {
			return &policy.Policy{HandoffAdmission: policy.HandoffAdmissionDefault}, nil
		}
		path = found
	}
	return policy.Load(path)
}

func classifyAll(commits []Commit, rules Rules, rng Range, offline bool) *Report {
	report := &Report{
		Branch:   rng.Branch,
		Since:    rng.Since,
		Offline:  offline,
		Commits:  len(commits),
		Findings: make([]Finding, 0, len(commits)),
	}
	if len(commits) == 0 {
		// An empty range is the vacuous pass this whole subcommand exists to expose: a
		// typo in `--branch`, a floor that is already the branch tip, or a `--since`
		// swallowed as a pathspec all produce "0 commits, 0 unadmitted", which reads as
		// compliance. The finding carries no SHA because it is about the range itself.
		report.Findings = append(report.Findings, Finding{
			Subject: rng.spec(),
			Class:   ClassUnadmitted,
			Code:    CodeEmptyRange,
			Message: "the range resolves to zero commits, so this run attests nothing; the floor is an " +
				"exclusive lower bound, so a floor at the branch tip selects nothing",
			Remediation: "If the floor is the branch tip, the range stays empty until the first commit after " +
				"it lands; otherwise check the branch and the enforcement floor, because a range that " +
				"selects no commits cannot demonstrate that the admission rule holds.",
		})
		report.Counts = tally(report.Findings)
		return report
	}
	for _, commit := range commits {
		report.Findings = append(report.Findings, Classify(commit, rules))
	}
	report.Counts = tally(report.Findings)
	return report
}

// applyLandings admits each commit a verified `PR #N` merge brought in through a
// non-first parent (#275), and records on the merge how many it admitted.
//
// SCOPE: only a mainline merge whose own finding is an admitted pull-request
// classification vouches. A merge with no trailer, an invalid or conflicting one, a
// non-PR class (a `T0` merge must not be a wrapper that admits arbitrary topic work), or
// a `PR #N` an online run could not bind to this SHA admits nothing, and every commit it
// introduced keeps the classification of its own trailer — fail-closed, exactly as
// before 1.11. A nested merge inside a topic branch never vouches on its own: it is one
// of the commits its mainline merge landed, so it is admitted or not with the rest.
//
// A vouched commit's own trailer, valid or not, is replaced rather than consulted: the
// topic branch it was written on is ungoverned, so its trailers were never the evidence.
func applyLandings(report *Report, landedBy map[string]string) {
	if len(landedBy) == 0 {
		return
	}
	index := make(map[string]int, len(report.Findings))
	for i, finding := range report.Findings {
		index[finding.SHA] = i
	}
	for i, finding := range report.Findings {
		lander, ok := landedBy[finding.SHA]
		if !ok {
			continue
		}
		at, ok := index[lander]
		if !ok {
			continue
		}
		merge := report.Findings[at]
		if !merge.Admitted() || merge.Class != ClassPullRequest || merge.LandedBy != "" {
			continue
		}
		report.Findings[i] = Finding{
			SHA:         finding.SHA,
			Subject:     finding.Subject,
			Class:       ClassPullRequest,
			PullRequest: merge.PullRequest,
			LandedBy:    lander,
		}
		report.Findings[at].Landed++
	}
}

// tally recomputes the census from the findings. It runs after every pass that can
// change a classification — online verification and landing attribution — so the
// counts can never disagree with the findings they summarize.
func tally(findings []Finding) Counts {
	var counts Counts
	for _, finding := range findings {
		switch {
		case !finding.Admitted():
			counts.Unadmitted++
		case finding.LandedBy != "":
			counts.LandedByMerge++
		case finding.Class == ClassT0:
			counts.T0++
		case finding.Class == ClassPullRequest:
			counts.PullRequest++
		case finding.Class == ClassHandoff:
			counts.Handoff++
		case finding.Class == ClassRelease:
			counts.Release++
		}
	}
	return counts
}

// prVerifier turns `PR #N` trailers into live checks. It is called once per pass (see
// the ordering contract in run) and shares its client and its answers across passes.
//
// Distinct numbers are queried once each, not once per commit: a rebase or a cherry-pick
// can spread the same trailer across many commits, and re-asking GitHub per commit would
// turn a large range into a rate limit.
//
// The check is SHA equality, not merely "pull request N is merged". A trailer is only
// evidence about the commit `merge --pr N` actually created, so an authenticated run
// requires the cited pull request's own merge commit to *be* this commit. Without that
// binding, one genuinely merged pull request would admit every commit that names it —
// which is precisely what an author who writes their own trailer is reaching for. For a
// `--method merge` landing GitHub's merge_commit_sha is the merge commit itself, which
// is what lets a verified merge go on to vouch for the topic commits it landed.
type prVerifier struct {
	env      *cli.Env
	repoFlag string
	repo     render.Repository
	client   *ghapi.Client
	// merged maps each pull request number already queried to its merge commit SHA,
	// or "" when it is not merged.
	merged map[int]string
}

// verify checks every admitted pull-request finding that selected accepts and demotes
// the ones GitHub does not bind to their SHA. A finding already admitted through
// LandedBy is never re-checked: its evidence is the merge, verified in an earlier pass.
func (v *prVerifier) verify(ctx context.Context, report *Report, selected func(Finding) bool) error {
	pending := map[int]bool{}
	for _, finding := range report.Findings {
		if v.needsCheck(finding, selected) {
			if _, done := v.merged[finding.PullRequest]; !done {
				pending[finding.PullRequest] = true
			}
		}
	}
	if len(pending) > 0 {
		if err := v.connect(ctx); err != nil {
			return err
		}
		numbers := make([]int, 0, len(pending))
		for number := range pending {
			numbers = append(numbers, number)
		}
		sort.Ints(numbers)
		for _, number := range numbers {
			pr, err := v.client.GetPullRequest(ctx, v.repo.Owner, v.repo.Name, number)
			if err != nil {
				return err
			}
			v.merged[number] = ""
			if pr.IsMerged() {
				v.merged[number] = pr.MergeCommitSHA
			}
		}
	}
	for i, finding := range report.Findings {
		if !v.needsCheck(finding, selected) {
			continue
		}
		merged := v.merged[finding.PullRequest]
		if merged != "" && merged == finding.SHA {
			continue
		}
		message := fmt.Sprintf(
			"the trailer cites pull request #%d, which is not merged in %s", finding.PullRequest, v.repo)
		if merged != "" {
			message = fmt.Sprintf(
				"the trailer cites pull request #%d, whose merge commit is %s, not this commit",
				finding.PullRequest, shortSHA(merged))
		}
		report.Findings[i].Class = ClassUnadmitted
		report.Findings[i].Code = CodePullRequestState
		report.Findings[i].Message = message
		report.Findings[i].Remediation = "Correct the trailer to the pull request that actually admitted this commit."
	}
	return nil
}

func (v *prVerifier) needsCheck(finding Finding, selected func(Finding) bool) bool {
	return finding.Class == ClassPullRequest && finding.Admitted() && finding.LandedBy == "" && selected(finding)
}

// connect resolves the repository and the client on first use only, so a range with no
// `PR #N` trailer still needs no authentication even online.
func (v *prVerifier) connect(ctx context.Context) error {
	if v.client != nil {
		return nil
	}
	repo, err := resolveRepository(v.env.WorkDir, v.repoFlag)
	if err != nil {
		return err
	}
	client, err := v.env.Client(ctx)
	if err != nil {
		return err
	}
	v.repo, v.client = repo, client
	if v.merged == nil {
		v.merged = map[int]string{}
	}
	return nil
}

// resolveRepository honors an explicit --repo and otherwise reads this checkout's
// origin, which is the same precedence every other subcommand applies.
func resolveRepository(workDir, explicit string) (render.Repository, error) {
	if explicit != "" {
		return render.ParseRepository(explicit)
	}
	return render.OriginRepository(workDir)
}

func write(report *Report, mode cli.OutputMode, env *cli.Env) error {
	var rendered []byte
	if mode == cli.OutputJSON {
		marshalled, err := cli.MarshalJSON(report)
		if err != nil {
			return err
		}
		rendered = marshalled
	} else {
		rendered = []byte(renderHuman(report))
	}
	if _, err := env.Stdout.Write(rendered); err != nil {
		return fmt.Errorf("writing the admission report: %w", err)
	}
	return nil
}

// renderHuman prints only the unadmitted commits plus the census.
//
// Listing every admitted commit would bury the finding set under hundreds of lines in
// exactly the case the report matters — a first run over an unenforced history — so the
// admitted commits are represented by their counts.
func renderHuman(report *Report) string {
	var b strings.Builder
	fmt.Fprintf(&b, "Branch:  %s\n", report.Branch)
	if report.Since != "" {
		fmt.Fprintf(&b, "Since:   %s (exclusive lower bound: enforcement starts after this commit; "+
			"%d commits exempt, the floor itself included)\n", report.Since, report.Excluded)
	}
	fmt.Fprintf(&b, "Commits: %d\n", report.Commits)

	unadmitted := 0
	for _, finding := range report.Findings {
		if finding.Admitted() {
			continue
		}
		if unadmitted == 0 {
			b.WriteString("\nUnadmitted commits\n")
		}
		unadmitted++
		if finding.SHA == "" {
			// A range-level finding (CodeEmptyRange) has no commit to identify, so the
			// SHA/subject line would render as leading whitespace.
			fmt.Fprintf(&b, "  %s — %s\n    %s\n", finding.Code,
				safetext.SanitizeText(finding.Message), finding.Remediation)
			continue
		}
		// The subject and the message carry commit text this tool did not author: any
		// author who can land a commit in the classified range controls them, and a
		// subject carrying ESC or a bidi override would repaint the operator's terminal
		// from inside the report that is supposed to expose it. Encoded at the point of
		// printing, which is where the untrusted bytes leave the tool.
		fmt.Fprintf(&b, "  %s %s\n    %s — %s\n    %s\n",
			shortSHA(finding.SHA), safetext.SanitizeText(finding.Subject), finding.Code,
			safetext.SanitizeText(finding.Message), finding.Remediation)
	}

	// The landed count rides inside the pull-request bucket so the line still reads as
	// one census summing to Commits; it is printed only when a merge landed something,
	// which leaves the summary of a squash- or rebase-only history byte-identical to 1.10.
	pullRequests := fmt.Sprintf("%d pull request", report.Counts.PullRequest)
	if report.Counts.LandedByMerge > 0 {
		pullRequests += fmt.Sprintf(" (+%d commits landed by their merge commits)", report.Counts.LandedByMerge)
	}
	fmt.Fprintf(&b, "\nSummary: %d T0, %s, %d handoff, %d release, %d unadmitted\n",
		report.Counts.T0, pullRequests, report.Counts.Handoff,
		report.Counts.Release, report.Counts.Unadmitted)
	switch {
	case report.Counts.Unadmitted > 0:
	case report.Counts.LandedByMerge > 0:
		b.WriteString("Every commit in the range is admitted by a declared class or by the pull-request merge that landed it.\n")
	default:
		b.WriteString("Every commit in the range is admitted by a declared class.\n")
	}
	return b.String()
}

func shortSHA(sha string) string {
	const short = 8
	if len(sha) <= short {
		return sha
	}
	return sha[:short]
}
