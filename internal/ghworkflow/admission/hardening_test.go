package admission

// Regressions for the adversarial review of the #275 merge-landing change: the trailer
// block boundary (A1), governed-base provenance online (A3), shallow history (A4), the
// #273 wording on every diagnostic surface (A5), duplicate pull-request numbers (A6),
// and the graph shapes the first round left untested (A7). The record-framing cases
// (A2) live beside the reader's other tests in command_test.go.

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
)

func offlineJSON(t *testing.T, repo *gitRepo, floor string, extra ...string) (int, Report) {
	t.Helper()
	args := append([]string{"admission", "--branch", "main", "--since", floor, "--offline", "--output", "json"}, extra...)
	code, stdout, _ := repo.exec(t, args...)
	return code, decodeReport(t, stdout)
}

// A1: a message whose only paragraph is the declaration has no trailer block — that
// paragraph is the subject. As a merge it would otherwise vouch for its whole topic.
func TestAdmissionSubjectOnlyDeclarationAdmitsNothing(t *testing.T) {
	t.Parallel()
	repo, floor, merge, topic := topicRepo(t, TrailerKey+": PR #7")
	repo.commit(TrailerKey+": T0", map[string]string{"README.md": "x\n"})
	direct := repo.head()

	code, report := offlineJSON(t, repo, floor)
	if code != cli.ExitFailure {
		t.Fatalf("exit = %d, want 1", code)
	}
	for _, sha := range append([]string{merge, direct}, topic...) {
		if got := findingFor(t, report, sha); got.Code != CodeMissing || got.LandedBy != "" {
			t.Errorf("finding = %+v, want %s", got, CodeMissing)
		}
	}
	if want := (Counts{Unadmitted: 4}); report.Counts != want {
		t.Errorf("counts = %+v, want %+v", report.Counts, want)
	}
}

// The shape GitHub composes from what `merge` sends (mutate/merge.go
// admissionCommitText): commit_title, a blank line, then a commit_message that itself
// starts with a newline — so the trailer paragraph follows two blank lines. It must
// still be read as the trailer block.
func TestAdmissionReadsTheTrailerShapeTheMergeProducerSends(t *testing.T) {
	t.Parallel()
	repo, floor, _, _ := topicRepo(t, "Fix the thing (#3)\n\n\n"+TrailerKey+": PR #3\n")
	code, report := offlineJSON(t, repo, floor)
	if code != cli.ExitOK || report.Counts != (Counts{PullRequest: 1, LandedByMerge: 2}) {
		t.Errorf("exit = %d, counts = %+v; want 0 with the merge landing both topic commits", code, report.Counts)
	}
}

// A3: SHA equality proves which commit a pull request created, not where. A pull
// request merged into an ungoverned branch that later reached main by fast-forward
// must not vouch; one merged into the policy's integration branch must, even when the
// run classifies the default branch.
func TestAdmissionOnlineRequiresAGovernedBase(t *testing.T) {
	t.Parallel()
	repo, floor, merge, topic := topicRepo(t, prMerge(1))
	args := []string{"admission", "--branch", "main", "--since", floor, "--repo", "example/repo", "--output", "json"}

	env, stdout, _ := onlineEnv(repo, map[int]string{1: merge}, "feature/elsewhere")
	if code := cli.Run(context.Background(), env, args); code != cli.ExitFailure {
		t.Fatalf("exit = %d for a PR merged into an ungoverned base, want 1\n%s", code, stdout)
	}
	report := decodeReport(t, stdout.String())
	if got := findingFor(t, report, merge); got.Code != CodePullRequestBase || got.Landed != 0 {
		t.Errorf("merge = %+v, want %s landing nothing", got, CodePullRequestBase)
	}
	for _, sha := range topic {
		if got := findingFor(t, report, sha); got.Code != CodeMissing {
			t.Errorf("topic commit = %+v, want %s", got, CodeMissing)
		}
	}
	if want := (Counts{Unadmitted: 3}); report.Counts != want {
		t.Errorf("counts = %+v, want %+v", report.Counts, want)
	}

	// The integration branch is governed whatever branch the run classifies: this is
	// the repository's own topology, where pull requests merge into `testing` and
	// `main` is fast-forwarded from it.
	policyPath := filepath.Join(repo.dir, "policy.toml")
	if err := os.WriteFile(policyPath, []byte(
		"organization = \"ExampleOrg\"\nintegration_branch = \"testing\"\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	env, stdout, _ = onlineEnv(repo, map[int]string{1: merge}, "testing")
	if code := cli.Run(context.Background(), env, append(args, "--policy", policyPath)); code != cli.ExitOK {
		t.Fatalf("exit = %d for a PR merged into the integration branch, want 0\n%s", code, stdout)
	}
	if got := decodeReport(t, stdout.String()).Counts; got != (Counts{PullRequest: 1, LandedByMerge: 2}) {
		t.Errorf("counts = %+v", got)
	}
}

func TestBranchNameReducesRevisionsToTheBaseRefGitHubReports(t *testing.T) {
	t.Parallel()
	for revision, want := range map[string]string{
		"main":                    "main",
		"refs/heads/main":         "main",
		"refs/remotes/origin/a/b": "a/b",
		"origin/testing":          "testing",
		"upstream/testing":        "upstream/testing", // not a configured remote
		"3bda3cf4":                "3bda3cf4",
	} {
		if got := branchName(revision, []string{"origin"}); got != want {
			t.Errorf("branchName(%q) = %q, want %q", revision, got, want)
		}
	}
}

// A4: a depth-1 clone holds only an admitted tip; classifying it would report a clean
// history while every older commit is simply absent.
func TestAdmissionRefusesAShallowRepository(t *testing.T) {
	t.Parallel()
	source := newGitRepo(t)
	source.commit("feat: unadmitted", map[string]string{"a.txt": "1\n"})
	source.commit("fix: typo\n\nWorkflow-Admission: T0\n", map[string]string{"a.txt": "2\n"})

	shallow := &gitRepo{t: t, dir: filepath.Join(t.TempDir(), "clone")}
	cmdRepo := &gitRepo{t: t, dir: source.dir}
	cmdRepo.run("clone", "-q", "--depth", "1", "file://"+source.dir, shallow.dir)

	code, stdout, stderr := shallow.exec(t, "admission", "--branch", "main", "--offline")
	if code != cli.ExitFailure {
		t.Fatalf("exit = %d for a shallow clone, want 1\nstdout:\n%s", code, stdout)
	}
	if !strings.Contains(stderr, CodeShallow) || !strings.Contains(stderr, "fetch-depth: 0") {
		t.Errorf("stderr does not name %s and the repair:\n%s", CodeShallow, stderr)
	}
	if stdout != "" {
		t.Errorf("a refused run printed a report:\n%s", stdout)
	}
}

// A5: each #273 diagnostic surface states the exclusive bound on its own.
func TestAdmissionFloorDiagnosticsStateTheExclusiveBound(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	head := repo.head()

	code, report := offlineJSON(t, repo, head)
	if code != cli.ExitFailure || len(report.Findings) != 1 {
		t.Fatalf("exit = %d, findings = %+v", code, report.Findings)
	}
	empty := report.Findings[0]
	if !strings.Contains(empty.Message, "exclusive lower bound") {
		t.Errorf("empty-range message = %q", empty.Message)
	}
	// A moving ref as the floor never yields a commit, which the guidance must not
	// promise otherwise.
	for _, want := range []string{"exclusive lower bound", "first commit after it lands", "stays empty forever"} {
		if !strings.Contains(empty.Remediation, want) {
			t.Errorf("empty-range remediation omits %q: %q", want, empty.Remediation)
		}
	}

	repo.run("checkout", "-q", "-b", "side")
	repo.commit("chore: side", map[string]string{"side.txt": "x\n"})
	side := repo.head()
	repo.run("checkout", "-q", "main")
	_, _, stderr := repo.exec(t, "admission", "--branch", "main", "--since", side, "--offline")
	if !strings.Contains(stderr, CodeFloorUnrelated) || !strings.Contains(stderr, "exclusive lower bound") {
		t.Errorf("unrelated-floor error does not state the exclusive bound:\n%s", stderr)
	}
}

// A6: one pull request lands once. The older declaration keeps the number; the newer
// one is refused and, as a merge, vouches for nothing.
func TestAdmissionRefusesASecondDeclarationOfTheSamePullRequest(t *testing.T) {
	t.Parallel()
	repo, floor, first, firstTopic := topicRepo(t, prMerge(7))
	repo.run("checkout", "-q", "-b", "again")
	repo.commit("feat: again", map[string]string{"again.txt": "1\n"})
	again := repo.head()
	repo.run("checkout", "-q", "main")
	second := repo.mergeTopic("again", prMerge(7))
	repo.commit("feat: squash copy (#7)\n\n"+TrailerKey+": PR #7\n", map[string]string{"copy.txt": "1\n"})
	squash := repo.head()

	code, report := offlineJSON(t, repo, floor)
	if code != cli.ExitFailure {
		t.Fatalf("exit = %d, want 1", code)
	}
	if got := findingFor(t, report, first); !got.Admitted() || got.Landed != 2 {
		t.Errorf("first merge = %+v, want admitted landing its 2 commits", got)
	}
	for _, sha := range firstTopic {
		if got := findingFor(t, report, sha); got.LandedBy != first {
			t.Errorf("first topic commit = %+v", got)
		}
	}
	for _, sha := range []string{second, squash} {
		if got := findingFor(t, report, sha); got.Code != CodePullRequestDuplicate || got.Landed != 0 {
			t.Errorf("repeat declaration = %+v, want %s", got, CodePullRequestDuplicate)
		}
	}
	if got := findingFor(t, report, again); got.Code != CodeMissing {
		t.Errorf("commit landed by the refused merge = %+v, want %s", got, CodeMissing)
	}
	if want := (Counts{PullRequest: 1, LandedByMerge: 2, Unadmitted: 3}); report.Counts != want {
		t.Errorf("counts = %+v, want %+v", report.Counts, want)
	}
}

// A7: a merge whose FIRST parent is the topic (made on the topic branch, then
// fast-forwarded onto main). The topic commits are then the mainline and are judged on
// their own trailers, so a trailerless topic still fails the run.
func TestAdmissionSwappedParentMergeLeavesTheTopicOnTheMainline(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.commit("fix: main side\n\nWorkflow-Admission: T0\n", map[string]string{"README.md": "seed.\n"})
	repo.run("checkout", "-q", "-b", "topic", floor)
	repo.commit("feat: topic", map[string]string{"t.txt": "1\n"})
	topicCommit := repo.head()
	merge := repo.mergeTopic("main", prMerge(1))
	repo.run("checkout", "-q", "main")
	repo.run("merge", "-q", "--ff-only", "topic")

	code, report := offlineJSON(t, repo, floor)
	if code != cli.ExitFailure {
		t.Fatalf("exit = %d, want 1", code)
	}
	if got := findingFor(t, report, topicCommit); got.Code != CodeMissing || got.LandedBy != "" {
		t.Errorf("first-parent topic commit = %+v, want %s on the mainline", got, CodeMissing)
	}
	if got := findingFor(t, report, merge); got.Landed != 1 {
		t.Errorf("merge = %+v, want it to land only the second-parent commit", got)
	}
}

func TestAdmissionOctopusMergeLandsEveryTopic(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	var introduced []string
	for _, name := range []string{"a", "b"} {
		repo.run("checkout", "-q", "-b", name, floor)
		repo.commit("feat: "+name, map[string]string{name + ".txt": "1\n"})
		introduced = append(introduced, repo.head())
	}
	repo.run("checkout", "-q", "main")
	repo.run("merge", "-q", "--no-ff", "-m", prMerge(4), "a", "b")
	merge := repo.head()

	code, report := offlineJSON(t, repo, floor)
	if code != cli.ExitOK || report.Counts != (Counts{PullRequest: 1, LandedByMerge: 2}) {
		t.Fatalf("exit = %d, counts = %+v", code, report.Counts)
	}
	for _, sha := range introduced {
		if got := findingFor(t, report, sha); got.LandedBy != merge {
			t.Errorf("octopus topic commit = %+v", got)
		}
	}
}

// Criss-cross: two topics merge each other before landing. Every shared commit goes to
// the first mainline merge that reaches it; the second lands only its own merge.
func TestAdmissionCrissCrossHistoryAttributesEachCommitOnce(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.run("checkout", "-q", "-b", "a")
	repo.commit("feat: a1", map[string]string{"a.txt": "1\n"})
	a1 := repo.head()
	repo.run("checkout", "-q", "-b", "b", floor)
	repo.commit("feat: b1", map[string]string{"b.txt": "1\n"})
	b1 := repo.head()
	repo.run("checkout", "-q", "a")
	a2 := repo.mergeTopic("b", "Merge b into a\n")
	repo.run("checkout", "-q", "b")
	b2 := repo.mergeTopic(a1, "Merge a1 into b\n")
	repo.run("checkout", "-q", "main")
	first := repo.mergeTopic("a", prMerge(1))
	second := repo.mergeTopic("b", prMerge(2))

	code, report := offlineJSON(t, repo, floor)
	if code != cli.ExitOK || report.Counts != (Counts{PullRequest: 2, LandedByMerge: 4}) {
		t.Fatalf("exit = %d, counts = %+v", code, report.Counts)
	}
	for sha, want := range map[string]string{a1: first, b1: first, a2: first, b2: second} {
		if got := findingFor(t, report, sha); got.LandedBy != want {
			t.Errorf("commit %s landed by %s, want %s", shortSHA(sha), shortSHA(got.LandedBy), shortSHA(want))
		}
	}
	if got := findingFor(t, report, second); got.Landed != 1 {
		t.Errorf("second merge landed %d, want 1", got.Landed)
	}
}

// A7: under a rejected (trailerless) outer merge, a topic commit's own PR trailer is
// still verified online — and the full tally of the rejected report is exact.
func TestAdmissionVerifiesATopicCommitsOwnTrailerUnderARejectedMerge(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.run("checkout", "-q", "-b", "topic")
	repo.commit("feat: claims a PR\n\n"+TrailerKey+": PR #5\n", map[string]string{"t.txt": "1\n"})
	claimed := repo.head()
	repo.commit("feat: plain", map[string]string{"t.txt": "2\n"})
	plain := repo.head()
	repo.run("checkout", "-q", "main")
	merge := repo.mergeTopic("topic", "Merge branch 'topic'\n")

	args := []string{"admission", "--branch", "main", "--since", floor, "--repo", "example/repo", "--output", "json"}
	env, stdout, transport := onlineEnv(repo, map[int]string{5: floor}, "main")
	if code := cli.Run(context.Background(), env, args); code != cli.ExitFailure {
		t.Fatalf("exit = %d, want 1\n%s", code, stdout)
	}
	if transport.Count() != 1 {
		t.Errorf("requests = %d, want the topic commit's PR #5 verified once", transport.Count())
	}
	report := decodeReport(t, stdout.String())
	for sha, code := range map[string]string{merge: CodeMissing, claimed: CodePullRequestState, plain: CodeMissing} {
		if got := findingFor(t, report, sha); got.Code != code || got.LandedBy != "" {
			t.Errorf("finding %s = %+v, want %s", shortSHA(sha), got, code)
		}
	}
	if want := (Counts{Unadmitted: 3}); report.Counts != want {
		t.Errorf("counts = %+v, want %+v", report.Counts, want)
	}
}
