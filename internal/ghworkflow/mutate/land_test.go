package mutate_test

import (
	"errors"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/mutate"
)

// #265 B4: the landing proof is a command an operator or agent may paste into a shell,
// built from author-controlled names, so every argument must survive as exactly one word.
func TestLandingProofCommandQuotesEachArgument(t *testing.T) {
	t.Parallel()

	got := mutate.LandingProofCommandForTest("main", headSHA, []ghapi.PullRequestFile{
		{Filename: "docs/release notes.md"},
		{Filename: "it's.md"},
		{Filename: "-rf"},
		{Filename: "$(touch pwned)"},
		{Filename: "plain/path_ok-1.go"},
	})
	want := "git fetch origin main && git --literal-pathspecs diff origin/main " + headSHA + " -- " +
		`'docs/release notes.md' 'it'\''s.md' -rf '$(touch pwned)' plain/path_ok-1.go`
	if got != want {
		t.Errorf("command =\n%s\nwant\n%s", got, want)
	}
}

// A name that cannot be printed unaltered is refused, not sanitized: a sanitized path
// names a different file, and the proof would then prove nothing about the real one.
func TestLandingProofRefusesUnprintableNamesAndCountsThem(t *testing.T) {
	t.Parallel()

	got := mutate.LandingProofMessageForTest("abc123", "main", headSHA, []ghapi.PullRequestFile{
		{Filename: "ok.md"},
		{Filename: "evil\nrm -rf ~"},
		{Filename: "bidi\u202e.md"},
	}, nil)
	if strings.Contains(got, "evil") || strings.Contains(got, "bidi") {
		t.Errorf("message lists an unprintable name: %q", got)
	}
	if !strings.Contains(got, "-- ok.md`") || !strings.Contains(got, "2 more changed paths are not listed") {
		t.Errorf("message = %q, want ok.md listed and the two refused names counted", got)
	}
}

// The path list is capped so the step stays bounded however many files changed.
func TestLandingProofCapsTheListedPaths(t *testing.T) {
	t.Parallel()

	files := make([]ghapi.PullRequestFile, 500)
	for i := range files {
		files[i] = ghapi.PullRequestFile{Filename: fmt.Sprintf("dir/%s-%03d.go", strings.Repeat("n", 150), i)}
	}
	got := mutate.LandingProofMessageForTest("abc123", "main", headSHA, files, nil)
	if n := strings.Count(got, "dir/"); n != 20 {
		t.Errorf("message names %d paths, want 20", n)
	}
	if !strings.Contains(got, "480 more changed paths are not listed") {
		t.Errorf("message does not count the unlisted paths: %q", got[len(got)-120:])
	}
	if len(got) > 8192 {
		t.Errorf("message is %d bytes, over the step budget", len(got))
	}
}

// Ordinary names need no quoting and print bare; the one addition to the 1.10 command is
// the --literal-pathspecs flag (TX7).
func TestLandingProofMessageForOrdinaryInput(t *testing.T) {
	t.Parallel()

	got := mutate.LandingProofMessageForTest("abc123", "testing", headSHA,
		[]ghapi.PullRequestFile{{Filename: "a.go"}, {Filename: "b/c.md", PreviousFilename: "b/old.md"}}, nil)
	want := "merged as abc123; verify with `git fetch origin testing && git --literal-pathspecs diff origin/testing " + headSHA +
		" -- a.go b/c.md b/old.md` (empty output is the proof)"
	if got != want {
		t.Errorf("message =\n%s\nwant\n%s", got, want)
	}
	got = mutate.LandingProofMessageForTest("abc123", "testing", headSHA, nil, errors.New("boom"))
	want = "merged as abc123; the changed paths could not be read (boom), so verify with `git diff origin/testing " +
		headSHA + "`"
	if got != want {
		t.Errorf("degraded message =\n%s\nwant\n%s", got, want)
	}
}

// A base ref that cannot be printed, or that `git fetch` would read as an option, gets
// no command at all.
func TestLandingProofRefusesAnUnsafeBaseRef(t *testing.T) {
	t.Parallel()

	for _, ref := range []string{"-upload-pack=evil", "main\nFORGED", "main\x1b[2J"} {
		got := mutate.LandingProofMessageForTest("abc123", ref, headSHA, nil, nil)
		if strings.Contains(got, "git ") || !strings.Contains(got, "verify the landing by hand") {
			t.Errorf("base %q: message = %q, want the command withheld", ref, got)
		}
	}
}

// proofCommand extracts the backquoted command from a landing-proof step message.
func proofCommand(t *testing.T, message string) string {
	t.Helper()
	start := strings.Index(message, "`")
	end := strings.LastIndex(message, "`")
	if start < 0 || end <= start {
		t.Fatalf("message carries no command: %q", message)
	}
	return message[start+1 : end]
}

// TX6: quoting expands a name of apostrophes four times over, so twenty 200-byte names
// would make a ~16 KB command that the 8192-byte step cut bisects, dropping the notice
// that counts the unlisted paths. The command is budgeted itself, so the step is never cut.
func TestLandingProofCommandStaysWithinItsBudget(t *testing.T) {
	t.Parallel()

	files := make([]ghapi.PullRequestFile, 20)
	for i := range files {
		files[i] = ghapi.PullRequestFile{Filename: fmt.Sprintf("%02d", i) + strings.Repeat("'", 198)}
	}
	message := mutate.LandingProofMessageForTest("abc123", "main", headSHA, files, nil)
	if got := len(proofCommand(t, message)); got > safetext.ProofCommandBytes {
		t.Errorf("command is %d bytes, want at most %d", got, safetext.ProofCommandBytes)
	}
	if !strings.HasSuffix(message, "need checking separately)") {
		t.Errorf("message lost the unlisted-path notice: %q", message[len(message)-80:])
	}
	// The envelope's step boundary must leave the message whole.
	envelope := cli.SanitizeEnvelope(cli.Envelope{Steps: []cli.Step{{Name: "landing-proof", Message: message}}})
	if envelope.Steps[0].Message != message {
		t.Error("the step boundary cut the landing-proof message")
	}
	listed := strings.Count(proofCommand(t, message), "'\\''")
	if listed == 0 {
		t.Error("no apostrophe-heavy path was listed at all")
	}
}

// TX8: a name GitHub sent with invalid UTF-8 arrives from encoding/json carrying U+FFFD,
// so the decoded name is not the real path and must be counted, not listed.
func TestLandingProofRefusesANameDecodedWithAReplacementCharacter(t *testing.T) {
	t.Parallel()

	got := mutate.LandingProofMessageForTest("abc123", "main", headSHA, []ghapi.PullRequestFile{
		{Filename: "ok.md"}, {Filename: "bad\ufffdname.md"},
	}, nil)
	if strings.Contains(got, "bad") || !strings.Contains(got, "1 more changed paths are not listed") {
		t.Errorf("message = %q, want the decoded name counted rather than listed", got)
	}
}

// TX12: the 200-byte argument limit, at its boundary. A path of exactly
// safetext.FragmentBytes is listed; one byte more is counted instead.
func TestLandingProofArgumentLimitBoundary(t *testing.T) {
	t.Parallel()

	atLimit := strings.Repeat("a", safetext.FragmentBytes)
	overLimit := strings.Repeat("b", safetext.FragmentBytes+1)
	got := mutate.LandingProofMessageForTest("abc123", "main", headSHA, []ghapi.PullRequestFile{
		{Filename: atLimit}, {Filename: overLimit},
	}, nil)
	if !strings.Contains(got, "-- "+atLimit+"`") {
		t.Errorf("the %d-byte path is not listed: %q", len(atLimit), got)
	}
	if strings.Contains(got, overLimit) || !strings.Contains(got, "1 more changed paths are not listed") {
		t.Errorf("the %d-byte path is not counted instead of listed", len(overLimit))
	}
}

// TX12, end to end: the same limit through the real `land` transaction, where the file
// list arrives from the API and the proof reaches the operator as an envelope step.
func TestLandCountsAnOverLimitPathInTheProofStep(t *testing.T) {
	t.Parallel()

	f := newPRFixture(t)
	overLimit := "docs/" + strings.Repeat("x", safetext.FragmentBytes)
	previous := f.h.transport.inner.RouteFunc
	f.h.transport.inner.RouteFunc = func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodGet && strings.HasSuffix(req.URL.Path, "/pulls/55/files") {
			return ghtest.Response{Status: http.StatusOK,
				Body: `[{"filename":"short.go"},{"filename":"` + overLimit + `"}]`}, true
		}
		return previous(req)
	}
	if code := f.run("land", "--pr", "55", "--output", "json"); code != cli.ExitOK {
		t.Fatalf("exit = %d, want 0\nstderr: %s", code, f.h.stderr)
	}
	var proof string
	for _, step := range decodeEnvelope(t, f.h.stdout.Bytes()).Steps {
		if step.Name == "landing-proof" {
			proof = step.Message
		}
	}
	if !strings.Contains(proof, "-- short.go`") || strings.Contains(proof, overLimit) ||
		!strings.Contains(proof, "1 more changed paths are not listed") {
		t.Errorf("landing proof = %q, want short.go listed and the over-limit path counted", proof)
	}
}

// TX7: Git pathspec magic survives shell quoting and `--`. A changed file literally
// named `:(exclude)*` would make a plain `git diff` exclude every path and print the empty
// output that reads as proof; the printed command must still show the real difference.
// The command is run as printed, by a shell, against a real repository.
func TestLandingProofCommandIsImmuneToPathspecMagic(t *testing.T) {
	t.Parallel()
	if _, err := exec.LookPath("git"); err != nil {
		t.Skip("git is not installed")
	}

	root := t.TempDir()
	origin, work := filepath.Join(root, "origin"), filepath.Join(root, "work")
	git := func(dir string, args ...string) string {
		t.Helper()
		cmd := exec.Command("git", args...)
		cmd.Dir = dir
		cmd.Env = append(os.Environ(), "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_SYSTEM=/dev/null",
			"GIT_AUTHOR_NAME=t", "GIT_AUTHOR_EMAIL=t@example.test",
			"GIT_COMMITTER_NAME=t", "GIT_COMMITTER_EMAIL=t@example.test")
		out, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("git %v: %v\n%s", args, err, out)
		}
		return strings.TrimSpace(string(out))
	}
	write := func(name, body string) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(origin, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.MkdirAll(origin, 0o750); err != nil {
		t.Fatal(err)
	}
	const magic = ":(exclude)*"
	git(origin, "init", "-q", "-b", "main")
	write("a.txt", "base\n")
	write(magic, "base\n")
	git(origin, "add", "-A")
	git(origin, "commit", "-q", "-m", "base")
	git(origin, "checkout", "-q", "-b", "topic")
	write("a.txt", "changed on the head and never landed\n")
	write(magic, "changed\n")
	git(origin, "commit", "-q", "-am", "head")
	head := git(origin, "rev-parse", "HEAD")
	git(origin, "checkout", "-q", "main")
	git(root, "clone", "-q", origin, work)
	git(work, "fetch", "-q", "origin", "topic")

	command := mutate.LandingProofCommandForTest("main", head, []ghapi.PullRequestFile{
		{Filename: "a.txt"}, {Filename: magic},
	})
	cmd := exec.Command("sh", "-c", command)
	cmd.Dir = work
	cmd.Env = append(os.Environ(), "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_SYSTEM=/dev/null")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("the printed command failed: %v\n%s\ncommand: %s", err, out, command)
	}
	if !strings.Contains(string(out), "changed on the head and never landed") {
		t.Errorf("the printed command produced no diff for a.txt, so its empty output would "+
			"falsely read as proof:\ncommand: %s\noutput: %q", command, out)
	}
}
