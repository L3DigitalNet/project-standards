package admission

// Reading commits for the classifier. This is the only file in the package that runs a
// subprocess, so the rules in classify.go stay testable without a repository.
//
// The module takes no new dependency for this (`go mod tidy -diff` is a gate), so the
// history is read by shelling out to `git` with a fixed argument vector rather than by
// linking a git implementation. Every user-supplied value — the branch, the floor —
// reaches git as one argv element after `--end-of-options`, never through a shell.
//
// FRAMING CONTRACT (#275 review A2). Author-controlled text — subjects, bodies, paths —
// is never delimited by a byte the author could also write. Through 1.10 one `git log`
// stream separated fields with \x01/\x02/\x03 on the belief that git strips control
// characters from messages; it does not (`git commit -F` and `git commit-tree` keep
// them), so a subject carrying \x02 shifted the parent field and a body carrying \x03
// moved the "final paragraph" the trailer is read from. Parents now drive attribution,
// so a shifted field would let a forged graph decide which commits a merge admits.
// The history is therefore read in two unambiguous passes:
//
//  1. `git log --format=%H -z --name-status`: the range's commit ids and touched paths.
//     The only author-controlled tokens are paths, every token is NUL-terminated, and a
//     path cannot contain NUL; the parser tracks position (id, then status/path pairs)
//     and requires each id to be a hex object id, so no path is ever read as a header.
//  2. `git cat-file --batch`: each commit object, LENGTH-PREFIXED by git. The parent
//     list comes from the object's own header lines, before any message text, and the
//     message is exactly the bytes after the header block — no delimiter involved.
//
// Anything that does not parse exactly is an error, never a best guess: a compliance
// check that silently half-reads a commit can attest history it never saw.

import (
	"bufio"
	"bytes"
	"context"
	"fmt"
	"io"
	"os/exec"
	"strconv"
	"strings"
	"unicode"
)

// Range is the commit range to classify. Since is the `admission_floor` or an explicit
// `--since`; empty means the branch's whole history.
//
// Branch is the name the operator gave, used for display and for matching pull-request
// base refs. Tip is that name resolved to one commit by ResolveBranch; when set, it is
// what git reads, so the history examined is pinned to one commit for the whole run.
type Range struct {
	Branch string
	Since  string
	Tip    string
}

// CodeBranchInvalid reports a --branch (or integration_branch) that is not a single
// ref name, or that does not resolve to exactly one commit.
const CodeBranchInvalid = "GHW-ADMISSION-BRANCH-INVALID"

// ResolveBranch refuses a branch argument that is a revision EXPRESSION rather than a
// name, then resolves the name to one commit id.
//
// The branch reaches git as a revision, so before this check `--branch main~1..main`
// classified only the tip, `--branch main^` silently dropped it, and `--branch
// main@{1.week.ago}` attested an old state — each able to report a clean history that
// the branch does not have. A name is what the option promises, so the operators git
// would interpret are refused outright rather than tolerated: range (`..`, `...`),
// parent and ancestor (`^`, `~`), reflog (`@{`), tree path (`:`), a leading `-`
// (option smuggling), and whitespace or control bytes. A local branch, a remote-tracking
// ref (`origin/testing`), a full `refs/...` name, and a commit id all remain valid.
func ResolveBranch(ctx context.Context, workDir, branch string) (string, error) {
	if reason := branchExpression(branch); reason != "" {
		return "", fmt.Errorf("%s: --branch %q %s; name one branch", CodeBranchInvalid, branch, reason)
	}
	// `^{commit}` is appended by this code, after validation, and only peels a tag or
	// branch name to the commit it names; --verify demands exactly one object.
	// #nosec G204 -- fixed argv; the validated name is one element after --end-of-options.
	cmd := exec.CommandContext(ctx, "git", "rev-parse", "--verify", "--quiet",
		"--end-of-options", branch+"^{commit}")
	cmd.Dir = workDir
	out, err := cmd.Output()
	tip := strings.TrimSpace(string(out))
	if err != nil || !isObjectID(tip) {
		return "", fmt.Errorf("%s: --branch %q does not name a commit in this repository", CodeBranchInvalid, branch)
	}
	return tip, nil
}

// branchExpression returns why branch is not a plain name, or "" when it is.
func branchExpression(branch string) string {
	switch {
	case branch == "":
		return "is empty"
	case strings.HasPrefix(branch, "-"):
		return "begins with '-'"
	case strings.Contains(branch, ".."):
		return "is a range ('..')"
	case strings.ContainsAny(branch, "^~"):
		return "selects an ancestor ('^' or '~')"
	case strings.Contains(branch, "@{"):
		return "is a reflog expression ('@{')"
	case strings.Contains(branch, ":"):
		return "names a path or object (':')"
	}
	for _, r := range branch {
		if r <= ' ' || r == 0x7f || unicode.IsSpace(r) {
			return "contains whitespace or a control character"
		}
	}
	return ""
}

// spec renders the range as git's two-dot syntax. A floor is an exclusive lower bound —
// it names the last commit the repository does *not* hold to the rule, so enforcement
// begins with its descendants rather than with the floor commit itself.
func (r Range) spec() string {
	if r.Since == "" {
		return r.Branch
	}
	return r.Since + ".." + r.Branch
}

// tip is the revision git reads for the branch end: the resolved commit when there is
// one, else the name (direct callers of ReadCommits that skipped ResolveBranch).
func (r Range) tip() string {
	if r.Tip != "" {
		return r.Tip
	}
	return r.Branch
}

// gitSpec is spec with the branch end pinned to tip; spec stays the display form.
func (r Range) gitSpec() string {
	if r.Since == "" {
		return r.tip()
	}
	return r.Since + ".." + r.tip()
}

// CodeShallow reports that the checkout's history is truncated, so the range cannot be
// attested: commits past the shallow boundary are invisible, and a merge whose parents
// are cut off would be attributed against a graph that is not the branch's history.
const CodeShallow = "GHW-ADMISSION-SHALLOW"

// RequireCompleteHistory refuses a shallow repository.
//
// A shallow CI checkout (`actions/checkout` defaults to depth 1) would otherwise report
// "every commit admitted" over the one or few commits it fetched while older unadmitted
// commits in the same range are simply absent — the vacuous pass this tool exists to
// refuse. Detecting it costs one cheap git call; guessing a safe depth is impossible.
func RequireCompleteHistory(ctx context.Context, workDir string) error {
	cmd := exec.CommandContext(ctx, "git", "rev-parse", "--is-shallow-repository")
	cmd.Dir = workDir
	out, err := cmd.Output()
	if err != nil {
		return fmt.Errorf("checking whether the repository is shallow: %w", err)
	}
	if strings.TrimSpace(string(out)) != "false" {
		return fmt.Errorf("%s: this checkout has truncated (shallow) history, so admission cannot be "+
			"attested; fetch the full history first (`git fetch --unshallow`, or `fetch-depth: 0` "+
			"in actions/checkout)", CodeShallow)
	}
	return nil
}

// ReadCommits returns every commit in the range, newest first (git log's order).
//
// A nonzero git exit is returned as an error rather than as an empty result: an unknown
// branch or an unknown floor must fail the run, because reporting "0 commits, all
// admitted" for a range that does not exist is the one failure mode a compliance check
// cannot have.
func ReadCommits(ctx context.Context, workDir string, rng Range) ([]Commit, error) {
	// `--end-of-options` is load-bearing, not decoration: the branch and the floor come
	// from an operator flag or the rendered policy, and without it a value beginning
	// with `-` would be parsed by git as an option rather than as a revision. With it,
	// the worst a hostile value can do is name a revision that does not resolve, which
	// this function already reports as an error.
	//
	// The diff options are load-bearing for correctness, not for formatting:
	//
	//   --name-status with --no-renames reports BOTH sides of a rename, as a delete of
	//   the old path and an add of the new one. `--name-only` reports a rename as its
	//   destination alone, which admitted a forgery: `git mv <anything> docs/handoff/`
	//   in a commit declaring `Workflow-Admission: handoff` showed only a handoff path,
	//   so an arbitrary file could be moved out of governance under the exemption.
	//
	//   -z makes git emit every token NUL-terminated and, critically, unquoted. Without
	//   it git C-quotes any path containing a non-ASCII or control byte, so a handoff
	//   path would arrive as `"docs/handoff/\303\251.md"` and fail the prefix test.
	//
	//   The trailing `--` terminates revisions: a branch or floor whose name also names
	//   an existing file would otherwise be taken as a pathspec, silently filtering the
	//   history down to that file's commits (or to none) while still exiting 0.
	//
	// #nosec G204 -- the argv is fixed and git is executed directly with no shell; the
	// only variable element is the revision range, contained by --end-of-options above
	// and by the pathspec terminator below.
	cmd := exec.CommandContext(ctx, "git", "log",
		"--format=%H", "-z", "--name-status", "--no-renames",
		"--end-of-options", rng.gitSpec(), "--")
	cmd.Dir = workDir
	out, err := runGit(cmd)
	if err != nil {
		return nil, fmt.Errorf("reading commits for %s: %w", rng.spec(), err)
	}
	records, err := parsePathLog(string(out))
	if err != nil {
		return nil, err
	}
	if len(records) == 0 {
		return nil, nil
	}
	objects, err := readCommitObjects(ctx, workDir, records)
	if err != nil {
		return nil, err
	}
	commits := make([]Commit, 0, len(records))
	for _, record := range records {
		commit := objects[record.sha]
		commit.Paths = record.paths
		commits = append(commits, commit)
	}
	return commits, nil
}

// gitError carries git's stderr as its message while keeping the process error in the
// chain, so errors.Is(err, context.Canceled) and errors.As(err, *exec.ExitError) still
// work for callers. The message is git's own words because they name the bad revision;
// the exit status would only add noise to a report the operator acts on.
type gitError struct {
	detail string
	err    error
}

func (e *gitError) Error() string { return e.detail }
func (e *gitError) Unwrap() error { return e.err }

func runGit(cmd *exec.Cmd) ([]byte, error) {
	var stderr strings.Builder
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		detail := strings.TrimSpace(stderr.String())
		if detail == "" {
			detail = err.Error()
		}
		return nil, &gitError{detail: detail, err: err}
	}
	return out, nil
}

// isObjectID reports whether value is a full lowercase hex object id (SHA-1 or SHA-256),
// which is the only shape git prints for %H and for an object's parent header.
func isObjectID(value string) bool {
	if len(value) != 40 && len(value) != 64 {
		return false
	}
	for i := 0; i < len(value); i++ {
		c := value[i]
		if (c < '0' || c > '9') && (c < 'a' || c > 'f') {
			return false
		}
	}
	return true
}

type pathRecord struct {
	sha   string
	paths []string
}

// parsePathLog reads the `--format=%H -z --name-status --no-renames` stream.
//
// The stream is a flat NUL-terminated token sequence: a commit id, then zero or more
// status/path pairs, then the next commit id. The first status after an id carries a
// leading newline (git's separator between the header and its diff; absent when there
// is no diff, as for a merge). Position alone decides what a token is: a token read in
// path position is a path whatever bytes it holds, and a token in the position after a
// path is either a one-letter status or a hex id — which cannot be confused. Bytes are
// compared exactly, with no trimming, because a path like " docs/handoff/x.md" — whose
// leading space is part of the filename — must not become an exempt handoff path.
func parsePathLog(stream string) ([]pathRecord, error) {
	if stream == "" {
		return nil, nil
	}
	if !strings.HasSuffix(stream, "\x00") {
		return nil, fmt.Errorf("malformed commit stream: not NUL-terminated")
	}
	tokens := strings.Split(strings.TrimSuffix(stream, "\x00"), "\x00")
	records := make([]pathRecord, 0, 64)
	seen := map[string]bool{}
	for i := 0; i < len(tokens); {
		sha := tokens[i]
		if !isObjectID(sha) {
			return nil, fmt.Errorf("malformed commit stream: expected a commit id, got %q", truncate(sha))
		}
		if seen[sha] {
			return nil, fmt.Errorf("malformed commit stream: commit %s listed twice", sha)
		}
		seen[sha] = true
		i++
		record := pathRecord{sha: sha}
		first := true
		for i < len(tokens) {
			status := tokens[i]
			if first {
				var ok bool
				if status, ok = strings.CutPrefix(status, "\n"); !ok {
					break
				}
			}
			if len(status) != 1 || !strings.Contains("ADMTUX", status) {
				if first {
					return nil, fmt.Errorf("commit %s: malformed name-status entry %q", sha, truncate(tokens[i]))
				}
				break
			}
			if i+1 >= len(tokens) {
				return nil, fmt.Errorf("commit %s: name-status entry %q has no path", sha, status)
			}
			record.paths = append(record.paths, tokens[i+1])
			i += 2
			first = false
		}
		records = append(records, record)
	}
	return records, nil
}

// readCommitObjects reads every commit object in one `git cat-file --batch` process.
// git length-prefixes each object, so the message is taken by byte count, never by a
// delimiter that the message itself might contain.
func readCommitObjects(ctx context.Context, workDir string, records []pathRecord) (map[string]Commit, error) {
	var input strings.Builder
	for _, record := range records {
		input.WriteString(record.sha)
		input.WriteByte('\n')
	}
	// #nosec G204 -- fixed argv; the object ids arrive on stdin and were validated as
	// hex by parsePathLog before they got here.
	cmd := exec.CommandContext(ctx, "git", "cat-file", "--batch")
	cmd.Dir = workDir
	cmd.Stdin = strings.NewReader(input.String())
	out, err := runGit(cmd)
	if err != nil {
		return nil, fmt.Errorf("reading commit objects: %w", err)
	}
	return parseBatch(out, records)
}

// parseBatch parses `git cat-file --batch` output: for each requested id, a header line
// `<id> commit <size>`, exactly size bytes of object, then a newline.
func parseBatch(out []byte, records []pathRecord) (map[string]Commit, error) {
	reader := bufio.NewReader(bytes.NewReader(out))
	commits := make(map[string]Commit, len(records))
	for _, record := range records {
		header, err := reader.ReadString('\n')
		if err != nil {
			return nil, fmt.Errorf("commit %s: truncated object stream", record.sha)
		}
		fields := strings.Fields(header)
		if len(fields) != 3 || fields[0] != record.sha || fields[1] != "commit" {
			return nil, fmt.Errorf("commit %s: unexpected object header %q", record.sha, truncate(header))
		}
		size, err := strconv.Atoi(fields[2])
		if err != nil || size < 0 {
			return nil, fmt.Errorf("commit %s: bad object size %q", record.sha, fields[2])
		}
		raw := make([]byte, size+1)
		if _, err := io.ReadFull(reader, raw); err != nil || raw[size] != '\n' {
			return nil, fmt.Errorf("commit %s: truncated object stream", record.sha)
		}
		commit, err := parseCommitObject(record.sha, string(raw[:size]))
		if err != nil {
			return nil, err
		}
		commits[record.sha] = commit
	}
	return commits, nil
}

// parseCommitObject reads parents from the object's header block and the message from
// everything after it. The header block ends at the first empty line; header values
// that span lines (a gpgsig) continue with a leading space, so their inner lines are
// never empty and cannot end the block early.
//
// Parents are validated (hex ids, no self-parent, no repeat) because landing.go walks
// them: a malformed list must fail here rather than mis-attribute or loop there.
func parseCommitObject(sha, raw string) (Commit, error) {
	// No blank line means the object has headers and an empty message (git permits it),
	// so the absent separator is not an error.
	headers, message, _ := strings.Cut(raw, "\n\n")
	lines := strings.Split(headers, "\n")
	if !strings.HasPrefix(lines[0], "tree ") {
		return Commit{}, fmt.Errorf("commit %s: object does not start with a tree header", sha)
	}
	var parents []string
	for _, line := range lines[1:] {
		parent, ok := strings.CutPrefix(line, "parent ")
		if !ok {
			break
		}
		if !isObjectID(parent) || parent == sha {
			return Commit{}, fmt.Errorf("commit %s: invalid parent %q", sha, truncate(parent))
		}
		for _, existing := range parents {
			if existing == parent {
				return Commit{}, fmt.Errorf("commit %s: parent %s listed twice", sha, parent)
			}
		}
		parents = append(parents, parent)
	}
	return Commit{
		SHA:     sha,
		Subject: subjectOf(message),
		Body:    message,
		Parents: parents,
		IsMerge: len(parents) > 1,
	}, nil
}

// subjectOf reproduces git's %s (pretty.c format_subject): the message's first
// paragraph, leading blank lines skipped, each line right-trimmed, joined by spaces.
func subjectOf(message string) string {
	var parts []string
	for _, line := range strings.Split(message, "\n") {
		trimmed := strings.TrimRight(line, " \t\r")
		if strings.TrimSpace(trimmed) == "" {
			if len(parts) > 0 {
				break
			}
			continue
		}
		parts = append(parts, trimmed)
	}
	return strings.Join(parts, " ")
}

// remotes lists this checkout's configured remote names, so `--branch origin/testing`
// can be compared with a pull request's base ref `testing`. An unreadable list degrades
// to none: the comparison then only gets stricter, never looser.
func remotes(ctx context.Context, workDir string) []string {
	cmd := exec.CommandContext(ctx, "git", "remote")
	cmd.Dir = workDir
	out, err := cmd.Output()
	if err != nil {
		return nil
	}
	return strings.Fields(string(out))
}

// ExcludedByFloor returns how many commits the floor keeps out of the range, after
// proving the floor is genuinely part of the branch's history.
//
// The ancestry check is the load-bearing half. `admission_floor` is the one option that
// silently shrinks what the classifier attests, and a floor on an unrelated branch (a
// stale SHA, a fork's tip, a typo that still resolves) produces a range that is not the
// prefix of history anyone intended — in the worst case an empty one that would read as
// compliance. Refusing an unrelated floor keeps "since the floor" meaning "everything
// after this point on this branch".
//
// The count is reported so a reader can see the size of what was excused. A floor that
// excludes 900 of 1000 commits is a legitimate adoption boundary, but it must be
// visible in the report rather than inferred from a number the report never printed.
func ExcludedByFloor(ctx context.Context, workDir string, rng Range) (int, error) {
	if rng.Since == "" {
		return 0, nil
	}
	// #nosec G204 -- fixed argv; the floor and the branch are contained by
	// --end-of-options and the pathspec terminator, as in ReadCommits above.
	ancestry := exec.CommandContext(ctx, "git", "merge-base", "--is-ancestor",
		"--end-of-options", rng.Since, rng.tip())
	ancestry.Dir = workDir
	if err := ancestry.Run(); err != nil {
		return 0, fmt.Errorf("%s: %s is not an ancestor of %s, so it cannot be that branch's "+
			"enforcement floor (the exclusive lower bound of %s..%s)", CodeFloorUnrelated,
			rng.Since, rng.Branch, rng.Since, rng.Branch)
	}
	// #nosec G204 -- see above.
	count := exec.CommandContext(ctx, "git", "rev-list", "--count",
		"--end-of-options", rng.Since, "--")
	count.Dir = workDir
	var stderr strings.Builder
	count.Stderr = &stderr
	out, err := count.Output()
	if err != nil {
		detail := strings.TrimSpace(stderr.String())
		if detail == "" {
			detail = err.Error()
		}
		return 0, fmt.Errorf("counting the commits excluded by %s: %s", rng.Since, detail)
	}
	excluded, err := strconv.Atoi(strings.TrimSpace(string(out)))
	if err != nil {
		return 0, fmt.Errorf("counting the commits excluded by %s: %w", rng.Since, err)
	}
	return excluded, nil
}

func truncate(value string) string {
	const limit = 60
	if len(value) <= limit {
		return value
	}
	return value[:limit] + "…"
}
