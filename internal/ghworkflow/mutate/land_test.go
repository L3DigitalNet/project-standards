package mutate_test

import (
	"errors"
	"fmt"
	"strings"
	"testing"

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
	want := "git fetch origin main && git diff origin/main " + headSHA + " -- " +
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

// Ordinary input renders exactly as it did before quoting existed.
func TestLandingProofMessageIsUnchangedForOrdinaryInput(t *testing.T) {
	t.Parallel()

	got := mutate.LandingProofMessageForTest("abc123", "testing", headSHA,
		[]ghapi.PullRequestFile{{Filename: "a.go"}, {Filename: "b/c.md", PreviousFilename: "b/old.md"}}, nil)
	want := "merged as abc123; verify with `git fetch origin testing && git diff origin/testing " + headSHA +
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
