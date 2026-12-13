package admission

// Regressions for the pre-seal review of the integrated 1.11 tree: the branch must be a
// name pinned to one commit (AD1), GitHub's answer must be about the pull request that
// was asked for and its remote values are displayed bounded (AD2, AD3), git errors keep
// their chain (AD4), the verifier needs no particular construction order (AD5),
// duplicate-claim precedence follows the graph rather than commit dates (AD6), landers
// is pinned directly over synthetic graphs (AD7), and malformed object framing and
// unmerged answers fail closed on their own (AD9).

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

// commitDated commits with both dates fixed, so a test can put a descendant's date
// before its ancestor's — the skew `git log`'s default order follows.
func (g *gitRepo) commitDated(message, date string, files map[string]string) string {
	g.t.Helper()
	for relative, content := range files {
		if err := os.WriteFile(g.dir+"/"+relative, []byte(content), 0o644); err != nil {
			g.t.Fatal(err)
		}
	}
	g.run("add", "-A")
	cmd := exec.Command("git", "commit", "-q", "-m", message)
	cmd.Dir = g.dir
	cmd.Env = append(os.Environ(), "GIT_AUTHOR_DATE="+date, "GIT_COMMITTER_DATE="+date)
	if out, err := cmd.CombinedOutput(); err != nil {
		g.t.Fatalf("git commit: %v\n%s", err, out)
	}
	return g.head()
}

// prBody is one GET /pulls/N reply. number is what GitHub claims to be answering about.
// Built with a real serializer: hostile values carry control bytes, which Go's %q would
// escape in a form JSON does not accept.
func prBody(number int, merged bool, sha, base string) string {
	// The detail endpoint carries merged_at beside merged; the verifier requires both.
	fields := map[string]any{
		"number": number, "state": "closed", "merged": merged, "merge_commit_sha": sha,
		"base": map[string]string{"ref": base, "sha": ""}, "merged_at": nil,
	}
	if merged {
		fields["merged_at"] = "2026-12-01T00:00:00Z"
	}
	body, err := json.Marshal(fields)
	if err != nil {
		panic(err)
	}
	return string(body)
}

func onlineWith(repo *gitRepo, bodies map[int]string) (*cli.Env, *bytes.Buffer, *bytes.Buffer) {
	routes := map[string]ghtest.Response{}
	for number, body := range bodies {
		routes[fmt.Sprintf("GET /repos/example/repo/pulls/%d", number)] = ghtest.Response{Status: http.StatusOK, Body: body}
	}
	stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
	return &cli.Env{
		Stdout: stdout, Stderr: stderr, WorkDir: repo.dir,
		Tokens:    ghtest.TokenSource{Value: "gho_fixturetokenvalue"},
		Transport: &ghtest.Transport{Routes: routes}, BaseURL: "https://api.github.test",
	}, stdout, stderr
}

// AD1: `--branch main~1..main` used to classify only the admitted tip and exit 0 over a
// branch whose parent commit is unadmitted.
func TestAdmissionRefusesABranchThatIsARevisionExpression(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("feat: unadmitted", map[string]string{"a.txt": "1\n"})
	repo.commit("fix: typo\n\nWorkflow-Admission: T0\n", map[string]string{"a.txt": "2\n"})

	for _, branch := range []string{
		"main~1..main", "main...main", "main^", "main~1", "main^{commit}", "main@{0}",
		"main:a.txt", "-main", "ma in", "main\x1b",
	} {
		code, stdout, stderr := repo.exec(t, "admission", "--branch", branch, "--offline")
		if code == cli.ExitOK || !strings.Contains(stderr, CodeBranchInvalid) {
			t.Errorf("--branch %q: exit = %d, stderr = %q, want a %s refusal\n%s",
				branch, code, stderr, CodeBranchInvalid, stdout)
		}
	}
}

// AD1: the legitimate forms still resolve — a local branch, its full ref, a
// remote-tracking ref, and a commit id — and all attest the same history.
func TestAdmissionAcceptsEveryFormOfASingleBranchName(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.commit("fix: typo\n\nWorkflow-Admission: T0\n", map[string]string{"README.md": "seed.\n"})
	repo.run("remote", "add", "origin", "https://example.invalid/repo.git")
	repo.run("update-ref", "refs/remotes/origin/testing", "HEAD")

	for _, branch := range []string{"main", "refs/heads/main", "origin/testing", "refs/remotes/origin/testing", repo.head()} {
		code, stdout, stderr := repo.exec(t, "admission", "--branch", branch, "--since", floor, "--offline")
		if code != cli.ExitOK || !strings.Contains(stdout, "Commits: 1\n") {
			t.Errorf("--branch %q: exit = %d\nstdout:\n%s\nstderr:\n%s", branch, code, stdout, stderr)
		}
	}
}

// AD2: a reply about another pull request confirms nothing about the one requested,
// even when every other field would bind.
func TestAdmissionRefusesAnAnswerAboutADifferentPullRequest(t *testing.T) {
	t.Parallel()
	repo, floor, merge, topic := topicRepo(t, prMerge(1))
	env, stdout, _ := onlineWith(repo, map[int]string{1: prBody(2, true, merge, "main")})
	code := cli.Run(context.Background(), env,
		[]string{"admission", "--branch", "main", "--since", floor, "--repo", "example/repo", "--output", "json"})
	if code != cli.ExitFailure {
		t.Fatalf("exit = %d, want 1\n%s", code, stdout)
	}
	report := decodeReport(t, stdout.String())
	if got := findingFor(t, report, merge); got.Code != CodePullRequestUnverified || got.Landed != 0 {
		t.Errorf("merge = %+v, want %s landing nothing", got, CodePullRequestUnverified)
	}
	for _, sha := range topic {
		if got := findingFor(t, report, sha); got.LandedBy != "" {
			t.Errorf("topic commit admitted through an unverified merge: %+v", got)
		}
	}
}

// AD3 and AD9: remote values reach the report bounded and encoded, a merge_commit_sha
// that is not an object id never matches, and an unmerged pull request never binds
// even when GitHub's merge_commit_sha (its test merge) equals this commit.
func TestAdmissionJudgesRemoteAnswersFailClosedAndDisplaysThemBounded(t *testing.T) {
	t.Parallel()
	repo, floor, merge, _ := topicRepo(t, prMerge(1))
	longBase := "feature/" + strings.Repeat("\x1b[31m", 1000)
	cases := []struct {
		name string
		body string
		code string
		// absent must not appear anywhere in the JSON report.
		absent string
	}{
		{"unmerged with matching sha", prBody(1, false, merge, "main"), CodePullRequestState, ""},
		{"control bytes in merge sha", prBody(1, true, "\x1b[2J"+merge[:30], "main"), CodePullRequestState, "\x1b"},
		{"multibyte sha-shaped value", prBody(1, true, strings.Repeat("é", 20), "main"), CodePullRequestState, ""},
		{"sha of the wrong length", prBody(1, true, merge+strings.Repeat("0", 24), "main"), CodePullRequestState, ""},
		{"hostile base ref", prBody(1, true, merge, longBase), CodePullRequestBase, "\x1b"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			env, stdout, _ := onlineWith(repo, map[int]string{1: tc.body})
			code := cli.Run(context.Background(), env,
				[]string{"admission", "--branch", "main", "--since", floor, "--repo", "example/repo", "--output", "json"})
			if code != cli.ExitFailure {
				t.Fatalf("exit = %d, want 1\n%s", code, stdout)
			}
			got := findingFor(t, decodeReport(t, stdout.String()), merge)
			if got.Code != tc.code || got.Landed != 0 {
				t.Errorf("merge = %+v, want %s", got, tc.code)
			}
			// 200-byte fragment budget plus the sentence around it; an unbounded 6 KB
			// base would blow straight through this.
			if len(got.Message) > 400 {
				t.Errorf("message is %d bytes; the remote value was not bounded", len(got.Message))
			}
			if tc.absent != "" && strings.Contains(got.Message, tc.absent) {
				t.Errorf("message relays a raw control sequence: %q", got.Message)
			}
		})
	}
}

// G4: the detail endpoint carries both `merged` and `merged_at`; when they disagree the
// answer is a contradiction and must not bind, in either direction. ghapi.IsMerged would
// accept either member, which is right for the list endpoint and wrong here.
func TestAdmissionRefusesContradictoryMergedState(t *testing.T) {
	t.Parallel()
	repo, floor, merge, _ := topicRepo(t, prMerge(1))
	body := func(merged bool, mergedAt any) string {
		encoded, err := json.Marshal(map[string]any{
			"number": 1, "state": "closed", "merged": merged, "merged_at": mergedAt,
			"merge_commit_sha": merge, "base": map[string]string{"ref": "main", "sha": ""},
		})
		if err != nil {
			t.Fatal(err)
		}
		return string(encoded)
	}
	for name, answer := range map[string]string{
		"merged false beside a merged_at":     body(false, "2026-12-01T00:00:00Z"),
		"merged true beside a null merged_at": body(true, nil),
	} {
		env, stdout, _ := onlineWith(repo, map[int]string{1: answer})
		code := cli.Run(context.Background(), env,
			[]string{"admission", "--branch", "main", "--since", floor, "--repo", "example/repo", "--output", "json"})
		if code != cli.ExitFailure {
			t.Errorf("%s: exit = %d, want 1\n%s", name, code, stdout)
			continue
		}
		if got := findingFor(t, decodeReport(t, stdout.String()), merge); got.Code != CodePullRequestState || got.Landed != 0 {
			t.Errorf("%s: merge = %+v, want %s landing nothing", name, got, CodePullRequestState)
		}
	}
}

// AD4: the stderr text stays the message, and the process error stays in the chain.
func TestRunGitKeepsTheErrorChain(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)

	cmd := exec.Command("git", "rev-parse", "--verify", "no-such-revision")
	cmd.Dir = repo.dir
	_, err := runGit(cmd)
	var exitErr *exec.ExitError
	if err == nil || !errors.As(err, &exitErr) || !strings.Contains(err.Error(), "fatal") {
		t.Errorf("runGit() = %v, want git's stderr wrapping an *exec.ExitError", err)
	}

	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	cmd = exec.CommandContext(ctx, "git", "log")
	cmd.Dir = repo.dir
	if _, err := runGit(cmd); !errors.Is(err, context.Canceled) {
		t.Errorf("runGit() under a cancelled context = %v, want context.Canceled in the chain", err)
	}
}

// AD5: a verifier whose client is already set — the shape a test double takes — has
// somewhere to record answers.
func TestVerifierWithAPresetClientDoesNotPanic(t *testing.T) {
	t.Parallel()
	transport := &ghtest.Transport{Routes: map[string]ghtest.Response{
		"GET /repos/example/repo/pulls/1": {Status: http.StatusOK, Body: prBody(1, true, shaA, "main")},
	}}
	client, err := ghapi.NewClient("https://api.github.test", "gho_fixturetokenvalue", transport)
	if err != nil {
		t.Fatal(err)
	}
	verifier := &prVerifier{client: client, governed: map[string]bool{"main": true}}
	verifier.repo.Owner, verifier.repo.Name = "example", "repo"
	report := &Report{Findings: []Finding{{SHA: shaA, Class: ClassPullRequest, PullRequest: 1}}}
	if err := verifier.verify(context.Background(), report, func(Finding) bool { return true }); err != nil {
		t.Fatalf("verify() error = %v", err)
	}
	if !report.Findings[0].Admitted() {
		t.Errorf("finding = %+v, want admitted", report.Findings[0])
	}
}

// AD6: the ancestor that declared PR #5 first keeps the claim even when its descendant
// carries an earlier date. The octopus merge gives the ancestor a second path, which is
// what lets `git log`'s date queue print it before its own child — so a claim order
// read from log output gave the number to the descendant.
func TestDuplicateClaimPrecedenceFollowsTheGraphNotCommitDates(t *testing.T) {
	t.Parallel()
	repo := newGitRepo(t)
	repo.commit("chore: seed", map[string]string{"README.md": "seed\n"})
	floor := repo.head()
	repo.run("checkout", "-q", "-b", "b")
	ancestor := repo.commitDated("feat: first\n\n"+TrailerKey+": PR #5\n", "2030-01-01T00:00:00Z",
		map[string]string{"a.txt": "1\n"})
	descendant := repo.commitDated("feat: copy\n\n"+TrailerKey+": PR #5\n", "2001-01-01T00:00:00Z",
		map[string]string{"b.txt": "1\n"})
	repo.run("checkout", "-q", "-b", "c", ancestor)
	repo.commitDated("feat: side", "2002-01-01T00:00:00Z", map[string]string{"c.txt": "1\n"})
	repo.run("checkout", "-q", "main")
	repo.run("merge", "-q", "--no-ff", "-m", "Merge branches b and c\n", "b", "c")

	_, report := offlineJSON(t, repo, floor)
	if got := findingFor(t, report, ancestor); !got.Admitted() || got.Class != ClassPullRequest {
		t.Errorf("ancestor = %+v, want it to keep the PR #5 claim", got)
	}
	if got := findingFor(t, report, descendant); got.Code != CodePullRequestDuplicate {
		t.Errorf("descendant = %+v, want %s", got, CodePullRequestDuplicate)
	}
}

// AD7: landers over synthetic graphs, including the multiple-tip refusal no git
// repository can produce for a two-dot range.
func TestLandersOverSyntheticGraphs(t *testing.T) {
	t.Parallel()
	c := func(sha string, parents ...string) Commit { return Commit{SHA: sha, Parents: parents} }
	cases := []struct {
		name     string
		commits  []Commit
		landedBy map[string]string
		mainline []string
		wantErr  bool
	}{
		{name: "empty", commits: nil, landedBy: map[string]string{}},
		{name: "two tips", commits: []Commit{c("x", "s"), c("y", "s")}, wantErr: true},
		{
			name:     "linear",
			commits:  []Commit{c("b", "a"), c("a", "floor")},
			landedBy: map[string]string{}, mainline: []string{"a", "b"},
		},
		{
			name:     "octopus",
			commits:  []Commit{c("m", "a", "b", "c"), c("a", "s"), c("b", "s"), c("c", "s")},
			landedBy: map[string]string{"b": "m", "c": "m"}, mainline: []string{"a", "m"},
		},
		{
			// a2 and b2 each merge the other topic's first commit; m1 lands a2 first.
			name: "criss-cross",
			commits: []Commit{
				c("m2", "m1", "b2"), c("m1", "s", "a2"), c("a2", "a1", "b1"), c("b2", "b1", "a1"),
				c("a1", "s"), c("b1", "s"), c("s", "floor"),
			},
			landedBy: map[string]string{"a1": "m1", "b1": "m1", "a2": "m1", "b2": "m2"},
			mainline: []string{"s", "m1", "m2"},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, err := landers(tc.commits)
			if tc.wantErr {
				if err == nil {
					t.Fatalf("landers() = %+v, want an error", got)
				}
				return
			}
			if err != nil {
				t.Fatalf("landers() error = %v", err)
			}
			if fmt.Sprint(got.landedBy) != fmt.Sprint(tc.landedBy) {
				t.Errorf("landedBy = %v, want %v", got.landedBy, tc.landedBy)
			}
			if strings.Join(got.mainline, ",") != strings.Join(tc.mainline, ",") {
				t.Errorf("mainline = %v, want %v", got.mainline, tc.mainline)
			}
			// topo lists every commit once, each after all of its in-range parents.
			position := map[string]int{}
			for i, sha := range got.topo {
				position[sha] = i
			}
			if len(position) != len(tc.commits) || len(got.topo) != len(tc.commits) {
				t.Fatalf("topo = %v, want each of %d commits once", got.topo, len(tc.commits))
			}
			for _, commit := range tc.commits {
				for _, parent := range commit.Parents {
					if at, ok := position[parent]; ok && at > position[commit.SHA] {
						t.Errorf("topo = %v puts %s after its child %s", got.topo, parent, commit.SHA)
					}
				}
			}
		})
	}
}

// AD9: every way the cat-file framing can disagree with what was requested is an
// error, never a half-read commit.
func TestParseBatchRefusesMalformedFraming(t *testing.T) {
	t.Parallel()
	object := "tree " + shaD + "\n\nmessage\n"
	frame := func(header, body string) []byte { return []byte(header + "\n" + body) }
	records := []pathRecord{{sha: shaA}}

	good := frame(fmt.Sprintf("%s commit %d", shaA, len(object)), object+"\n")
	if _, err := parseBatch(good, records); err != nil {
		t.Fatalf("parseBatch() on a well-formed frame: %v", err)
	}
	for name, out := range map[string][]byte{
		"another object's header": frame(fmt.Sprintf("%s commit %d", shaB, len(object)), object+"\n"),
		"not a commit":            frame(fmt.Sprintf("%s tree %d", shaA, len(object)), object+"\n"),
		"missing object":          []byte(shaA + " missing\n"),
		"non-numeric size":        frame(shaA+" commit ten", object+"\n"),
		"size past the end":       frame(fmt.Sprintf("%s commit %d", shaA, len(object)+50), object+"\n"),
		"size short of the end":   frame(fmt.Sprintf("%s commit %d", shaA, len(object)-3), object+"\n"),
		"missing terminator":      frame(fmt.Sprintf("%s commit %d", shaA, len(object)), object),
		"no header line at all":   []byte(shaA),
	} {
		if _, err := parseBatch(out, records); err == nil {
			t.Errorf("%s: parseBatch() accepted malformed framing", name)
		}
	}
}
