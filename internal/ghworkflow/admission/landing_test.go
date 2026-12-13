package admission

// Issue #275: commits a `PR #N` merge commit brings in through a non-first parent are
// admitted by that merge, and nothing else about admission moves. Every case builds a
// real repository, because the attribution is a property of the commit graph git
// reports and a literal-commit fixture could encode a graph git never produces.

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

func (g *gitRepo) head() string {
	g.t.Helper()
	return strings.TrimSpace(g.run("rev-parse", "HEAD"))
}

// mergeTopic lands branch onto the checked-out branch as a true merge commit, the way
// `merge --pr N --method merge` does, with message as the whole commit message.
func (g *gitRepo) mergeTopic(branch, message string) string {
	g.t.Helper()
	g.run("merge", "--no-ff", "-m", message, branch)
	return g.head()
}

// topicRepo is the #275 reproduction: a seed commit as the floor, a two-commit topic
// branch, and that branch landed on main as a merge commit carrying mergeMessage.
func topicRepo(t *testing.T, mergeMessage string) (repo *gitRepo, floor, merge string, topic []string) {
	t.Helper()
	repo = newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor = repo.head()
	repo.run("checkout", "-q", "-b", "topic")
	repo.commit("fix(ci): first", map[string]string{"ci.yml": "a\n"})
	topic = append(topic, repo.head())
	repo.commit("chore: second", map[string]string{"ci.yml": "b\n"})
	topic = append(topic, repo.head())
	repo.run("checkout", "-q", "main")
	merge = repo.mergeTopic("topic", mergeMessage)
	return repo, floor, merge, topic
}

func prMerge(number int) string {
	return fmt.Sprintf("Merge pull request #%d from example/topic\n\nWorkflow-Admission: PR #%d\n", number, number)
}

func decodeReport(t *testing.T, stdout string) Report {
	t.Helper()
	var report Report
	if err := json.Unmarshal([]byte(stdout), &report); err != nil {
		t.Fatalf("decoding the JSON report: %v\n%s", err, stdout)
	}
	return report
}

func findingFor(t *testing.T, report Report, sha string) Finding {
	t.Helper()
	for _, finding := range report.Findings {
		if finding.SHA == sha {
			return finding
		}
	}
	t.Fatalf("no finding for %s in %+v", sha, report.Findings)
	return Finding{}
}

func TestAdmissionAdmitsTopicCommitsLandedByAPullRequestMergeCommit(t *testing.T) {
	t.Parallel()
	repo, floor, merge, topic := topicRepo(t, prMerge(1))

	code, stdout, stderr := repo.exec(t, "admission", "--branch", "main", "--since", floor, "--offline")
	if code != cli.ExitOK {
		t.Fatalf("exit = %d, want 0\nstdout:\n%s\nstderr:\n%s", code, stdout, stderr)
	}
	// The merge is the one pull-request admission; the topic commits are accounted
	// for beside it rather than inflating the PR count.
	if !strings.Contains(stdout, "Summary: 0 T0, 1 pull request (+2 commits landed by their merge commits), "+
		"0 handoff, 0 release, 0 unadmitted") {
		t.Errorf("human summary does not account for the landed commits:\n%s", stdout)
	}

	code, stdout, _ = repo.exec(t, "admission", "--branch", "main", "--since", floor, "--offline", "--output", "json")
	if code != cli.ExitOK {
		t.Fatalf("json exit = %d, want 0\n%s", code, stdout)
	}
	report := decodeReport(t, stdout)
	want := Counts{PullRequest: 1, LandedByMerge: 2}
	if report.Counts != want || report.Commits != 3 {
		t.Errorf("commits = %d, counts = %+v; want 3 and %+v", report.Commits, report.Counts, want)
	}
	if got := findingFor(t, report, merge); got.Landed != 2 || got.PullRequest != 1 || got.LandedBy != "" {
		t.Errorf("merge finding = %+v, want PR #1 having landed 2 commits", got)
	}
	for _, sha := range topic {
		got := findingFor(t, report, sha)
		if !got.Admitted() || got.Class != ClassPullRequest || got.PullRequest != 1 || got.LandedBy != merge {
			t.Errorf("topic finding = %+v, want admitted as PR #1 landed by %s", got, merge)
		}
	}
}

// Fail-closed: a merge that carries no valid PR admission admits nothing it brought in.
// A T0 merge is the bypass case — a self-declared prose repair must not become a
// wrapper that admits an arbitrary topic branch.
func TestAdmissionMergeWithoutAValidPullRequestTrailerAdmitsNothing(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name      string
		message   string
		mergeCode string
		mergeOK   bool
	}{
		{"no trailer", "Merge branch 'topic'\n", CodeMissing, false},
		{"malformed PR trailer", "Merge branch 'topic'\n\nWorkflow-Admission: PR #abc\n", CodeTrailerInvalid, false},
		{"zero PR number", "Merge branch 'topic'\n\nWorkflow-Admission: PR #0\n", CodeTrailerInvalid, false},
		{
			"conflicting trailers", "Merge branch 'topic'\n\nWorkflow-Admission: PR #1\nWorkflow-Admission: PR #1\n",
			CodeTrailerConflict, false,
		},
		{"T0 merge", "Merge branch 'topic'\n\nWorkflow-Admission: T0\n", "", true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			repo, floor, merge, topic := topicRepo(t, tc.message)
			code, stdout, _ := repo.exec(t,
				"admission", "--branch", "main", "--since", floor, "--offline", "--output", "json")
			if code != cli.ExitFailure {
				t.Fatalf("exit = %d, want 1\n%s", code, stdout)
			}
			report := decodeReport(t, stdout)
			if got := findingFor(t, report, merge); got.Code != tc.mergeCode || got.Admitted() != tc.mergeOK ||
				got.Landed != 0 {
				t.Errorf("merge finding = %+v, want code %q and no landed commits", got, tc.mergeCode)
			}
			for _, sha := range topic {
				if got := findingFor(t, report, sha); got.Code != CodeMissing || got.LandedBy != "" {
					t.Errorf("topic finding = %+v, want %s with no lander", got, CodeMissing)
				}
			}
			if report.Counts.LandedByMerge != 0 || report.Counts.Unadmitted != 2+boolToInt(!tc.mergeOK) {
				t.Errorf("counts = %+v", report.Counts)
			}
		})
	}
}

func boolToInt(value bool) int {
	if value {
		return 1
	}
	return 0
}

// A topic branch that itself contains a merge (a sub-branch, or main merged back in to
// resolve conflicts) is landed whole by the outer merge, inner merge included; and
// without a valid outer trailer, the inner merge vouches for nothing either.
func TestAdmissionNestedMergesAreAttributedToTheMainlineMerge(t *testing.T) {
	t.Parallel()
	build := func(t *testing.T, outer string) (*gitRepo, string, string, []string) {
		t.Helper()
		repo := newGitRepo(t)
		repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
		floor := repo.head()
		repo.run("checkout", "-q", "-b", "topic")
		repo.commit("feat: topic one", map[string]string{"a.txt": "1\n"})
		introduced := []string{repo.head()}
		repo.run("checkout", "-q", "-b", "sub")
		repo.commit("feat: sub one", map[string]string{"b.txt": "1\n"})
		introduced = append(introduced, repo.head())
		repo.run("checkout", "-q", "topic")
		repo.commit("feat: topic two", map[string]string{"a.txt": "2\n"})
		introduced = append(introduced, repo.head())
		// The inner merge carries a PR trailer of its own on purpose: on an ungoverned
		// topic branch it is not evidence, so it must neither be required nor vouch.
		introduced = append(introduced, repo.mergeTopic("sub", prMerge(9)))
		repo.run("checkout", "-q", "main")
		repo.commit("fix: mainline meanwhile\n\nWorkflow-Admission: T0\n", map[string]string{"README.md": "seed.\n"})
		return repo, floor, repo.mergeTopic("topic", outer), introduced
	}

	t.Run("admitted outer merge", func(t *testing.T) {
		repo, floor, merge, introduced := build(t, prMerge(2))
		code, stdout, _ := repo.exec(t,
			"admission", "--branch", "main", "--since", floor, "--offline", "--output", "json")
		if code != cli.ExitOK {
			t.Fatalf("exit = %d, want 0\n%s", code, stdout)
		}
		report := decodeReport(t, stdout)
		if want := (Counts{T0: 1, PullRequest: 1, LandedByMerge: 4}); report.Counts != want {
			t.Errorf("counts = %+v, want %+v", report.Counts, want)
		}
		for _, sha := range introduced {
			if got := findingFor(t, report, sha); got.LandedBy != merge || got.PullRequest != 2 {
				t.Errorf("finding = %+v, want landed by the outer PR #2 merge %s", got, merge)
			}
		}
	})
	t.Run("unadmitted outer merge", func(t *testing.T) {
		repo, floor, merge, introduced := build(t, "Merge branch 'topic'\n")
		code, stdout, _ := repo.exec(t,
			"admission", "--branch", "main", "--since", floor, "--offline", "--output", "json")
		if code != cli.ExitFailure {
			t.Fatalf("exit = %d, want 1\n%s", code, stdout)
		}
		report := decodeReport(t, stdout)
		if got := findingFor(t, report, merge); got.Code != CodeMissing {
			t.Errorf("outer merge = %+v, want %s", got, CodeMissing)
		}
		// The three plain topic commits stay unadmitted; the inner merge keeps only
		// its own trailer's classification and lands nothing.
		for _, sha := range introduced[:3] {
			if got := findingFor(t, report, sha); got.Code != CodeMissing || got.LandedBy != "" {
				t.Errorf("finding = %+v, want %s", got, CodeMissing)
			}
		}
		if report.Counts.LandedByMerge != 0 || report.Counts.Unadmitted != 4 {
			t.Errorf("counts = %+v, want 4 unadmitted and none landed", report.Counts)
		}
	})
}

// ORDERING regression for landers(): a second topic branched from the first before the
// first landed shares its commits. Those commits belong to the merge that landed them
// first, never to the later merge that merely reaches them again.
func TestAdmissionAttributesSharedTopicCommitsToTheFirstMergeThatLandedThem(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.run("checkout", "-q", "-b", "one")
	repo.commit("feat: one", map[string]string{"a.txt": "1\n"})
	shared := repo.head()
	repo.run("checkout", "-q", "-b", "two")
	repo.commit("feat: two", map[string]string{"b.txt": "1\n"})
	own := repo.head()
	repo.run("checkout", "-q", "main")
	first := repo.mergeTopic("one", prMerge(3))
	second := repo.mergeTopic("two", prMerge(4))

	_, stdout, _ := repo.exec(t, "admission", "--branch", "main", "--since", floor, "--offline", "--output", "json")
	report := decodeReport(t, stdout)
	if got := findingFor(t, report, shared); got.LandedBy != first || got.PullRequest != 3 {
		t.Errorf("shared commit = %+v, want landed by PR #3 (%s)", got, first)
	}
	if got := findingFor(t, report, own); got.LandedBy != second || got.PullRequest != 4 {
		t.Errorf("second topic's own commit = %+v, want landed by PR #4 (%s)", got, second)
	}
}

// Squash and rebase landings put every commit on the mainline, so nothing is landed by
// a merge and the 1.10 summary line is reproduced byte for byte.
func TestAdmissionSquashAndRebaseLandingsAreUnchanged(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.commit("feat: squashed (#5)\n\nWorkflow-Admission: PR #5\n", map[string]string{"a.txt": "1\n"})
	repo.commit("feat: rebased one", map[string]string{"b.txt": "1\n"})
	repo.commit("feat: rebased two", map[string]string{"b.txt": "2\n"})

	code, stdout, _ := repo.exec(t, "admission", "--branch", "main", "--since", floor, "--offline")
	if code != cli.ExitFailure {
		t.Fatalf("exit = %d, want 1 for the two trailerless rebased commits\n%s", code, stdout)
	}
	if !strings.Contains(stdout, "\nSummary: 0 T0, 1 pull request, 0 handoff, 0 release, 2 unadmitted\n") {
		t.Errorf("summary line drifted from the 1.10 shape:\n%s", stdout)
	}
	if strings.Count(stdout, CodeMissing) != 2 {
		t.Errorf("want both rebased commits reported %s:\n%s", CodeMissing, stdout)
	}
}

// The floor is exclusive (#273), including when it is a merge: a floor at the merge
// exempts the merge and everything it landed; a floor inside the topic branch leaves
// the later topic commit to be landed by the merge; and a floor at a merge that is the
// tip is still an empty range rather than a pass.
func TestAdmissionFloorAtOrInsideAMerge(t *testing.T) {
	t.Parallel()
	t.Run("floor at the merge", func(t *testing.T) {
		repo, _, merge, _ := topicRepo(t, "Merge branch 'topic'\n")
		repo.commit("fix: after\n\nWorkflow-Admission: T0\n", map[string]string{"README.md": "after\n"})
		code, stdout, _ := repo.exec(t,
			"admission", "--branch", "main", "--since", merge, "--offline", "--output", "json")
		if code != cli.ExitOK {
			t.Fatalf("exit = %d, want 0: the unadmitted merge and its topic lie at or before the floor\n%s",
				code, stdout)
		}
		report := decodeReport(t, stdout)
		if report.Commits != 1 || report.Excluded != 4 {
			t.Errorf("commits = %d, excluded = %d; want 1 and 4", report.Commits, report.Excluded)
		}
	})
	t.Run("floor inside the topic branch", func(t *testing.T) {
		repo, _, merge, topic := topicRepo(t, prMerge(1))
		code, stdout, _ := repo.exec(t,
			"admission", "--branch", "main", "--since", topic[0], "--offline", "--output", "json")
		if code != cli.ExitOK {
			t.Fatalf("exit = %d, want 0\n%s", code, stdout)
		}
		report := decodeReport(t, stdout)
		if want := (Counts{PullRequest: 1, LandedByMerge: 1}); report.Counts != want {
			t.Errorf("counts = %+v, want %+v", report.Counts, want)
		}
		if got := findingFor(t, report, topic[1]); got.LandedBy != merge {
			t.Errorf("post-floor topic commit = %+v, want landed by %s", got, merge)
		}
	})
	t.Run("floor at a merge that is the tip", func(t *testing.T) {
		repo, _, merge, _ := topicRepo(t, prMerge(1))
		code, stdout, stderr := repo.exec(t, "admission", "--branch", "main", "--since", merge, "--offline")
		if code != cli.ExitFailure || !strings.Contains(stdout, CodeEmptyRange) {
			t.Fatalf("exit = %d, want 1 naming %s\n%s", code, CodeEmptyRange, stdout)
		}
		if !strings.Contains(stdout, "exclusive lower bound") || !strings.Contains(stderr, "exclusive lower bound") {
			t.Errorf("empty-range report does not say the floor is exclusive:\nstdout:\n%s\nstderr:\n%s",
				stdout, stderr)
		}
	})
}

// #273: the help text states the floor's semantics where an adopter choosing a value
// reads them, not only in the output of a run.
func TestAdmissionHelpStatesTheFloorIsAnExclusiveLowerBound(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	_, _, stderr := repo.exec(t, "admission", "--help")
	for _, want := range []string{
		"exclusive lower bound: the last commit exempt from enforcement",
		"The floor (--since, or admission_floor) is an exclusive lower bound",
		CodeEmptyRange,
	} {
		if !strings.Contains(stderr, want) {
			t.Errorf("help omits %q:\n%s", want, stderr)
		}
	}
}

// onlineEnv serves `GET /repos/example/repo/pulls/N` for each entry of mergeSHAs, as a
// pull request merged into base whose merge commit is that SHA; every other request is
// a 404, which the client reports as an error and the run aborts on.
func onlineEnv(repo *gitRepo, mergeSHAs map[int]string, base string) (*cli.Env, *bytes.Buffer, *ghtest.Transport) {
	routes := map[string]ghtest.Response{}
	for number, sha := range mergeSHAs {
		routes[fmt.Sprintf("GET /repos/example/repo/pulls/%d", number)] = ghtest.Response{
			Status: http.StatusOK,
			Body: fmt.Sprintf(`{"number":%d,"state":"closed","merged":true,"merged_at":"2026-12-01T00:00:00Z",`+
				`"merge_commit_sha":%q,"base":{"ref":%q,"sha":""}}`, number, sha, base),
		}
	}
	transport := &ghtest.Transport{Routes: routes}
	stdout := &bytes.Buffer{}
	return &cli.Env{
		Stdout: stdout, Stderr: &bytes.Buffer{}, WorkDir: repo.dir,
		Tokens: ghtest.TokenSource{Value: "gho_fixturetokenvalue"}, Transport: transport,
		BaseURL: "https://api.github.test",
	}, stdout, transport
}

// --offline and the authenticated path agree whenever GitHub binds the merge's trailer
// to its SHA, and the online path stays fail-closed when it does not. A topic commit
// carrying a stale `PR #99` trailer pins the verification order: were it queried, the
// unrouted request would abort the run.
func TestAdmissionOnlineAndOfflineAgreeOnAMergeLanding(t *testing.T) {
	t.Parallel()
	repo, floor, merge, topic := topicRepo(t, prMerge(1))
	repo.run("checkout", "-q", "-b", "topic2", topic[1])
	repo.commit("feat: stale trailer\n\nWorkflow-Admission: PR #99\n", map[string]string{"c.txt": "1\n"})
	repo.run("checkout", "-q", "main")
	second := repo.mergeTopic("topic2", prMerge(2))
	args := []string{"admission", "--branch", "main", "--since", floor, "--repo", "example/repo", "--output", "json"}

	_, offline, _ := repo.exec(t, append(args, "--offline")...)
	offlineReport := decodeReport(t, offline)

	env, stdout, transport := onlineEnv(repo, map[int]string{1: merge, 2: second}, "main")
	if code := cli.Run(context.Background(), env, args); code != cli.ExitOK {
		t.Fatalf("online exit = %d, want 0\n%s", code, stdout)
	}
	onlineReport := decodeReport(t, stdout.String())
	if onlineReport.Counts != offlineReport.Counts || len(onlineReport.Findings) != len(offlineReport.Findings) {
		t.Fatalf("online counts %+v differ from offline %+v", onlineReport.Counts, offlineReport.Counts)
	}
	for i := range onlineReport.Findings {
		online, offline := onlineReport.Findings[i], offlineReport.Findings[i]
		if online != offline {
			t.Errorf("finding %d: online %+v, offline %+v", i, online, offline)
		}
	}
	if want := (Counts{PullRequest: 2, LandedByMerge: 3}); onlineReport.Counts != want {
		t.Errorf("counts = %+v, want %+v", onlineReport.Counts, want)
	}
	if transport.Count() != 2 {
		t.Errorf("online run made %d requests, want exactly one per mainline pull request", transport.Count())
	}

	// GitHub names a different merge commit for PR #1: the merge is demoted, and the
	// two commits it would have landed fall back to their own (absent) trailers.
	env, stdout, _ = onlineEnv(repo, map[int]string{1: topic[0], 2: second}, "main")
	if code := cli.Run(context.Background(), env, args); code != cli.ExitFailure {
		t.Fatalf("online exit = %d with an unbound PR #1, want 1\n%s", code, stdout)
	}
	report := decodeReport(t, stdout.String())
	if got := findingFor(t, report, merge); got.Code != CodePullRequestState || got.Landed != 0 {
		t.Errorf("merge = %+v, want %s landing nothing", got, CodePullRequestState)
	}
	for _, sha := range topic {
		if got := findingFor(t, report, sha); got.Code != CodeMissing {
			t.Errorf("topic commit = %+v, want %s", got, CodeMissing)
		}
	}
}
