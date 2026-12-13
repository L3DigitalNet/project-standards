package mutate_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

// intercept serves fn's answer ahead of every route the harness already has.
func intercept(h *harness, fn func(req *http.Request) (ghtest.Response, bool)) {
	previous := h.transport.inner.RouteFunc
	h.transport.inner.RouteFunc = func(req *http.Request) (ghtest.Response, bool) {
		if resp, ok := fn(req); ok {
			return resp, true
		}
		if previous == nil {
			return ghtest.Response{}, false
		}
		return previous(req)
	}
}

// assertNothingWritten fails on any non-GET request other than a GraphQL query, which is
// a read that GraphQL requires to travel as POST.
func assertNothingWritten(t *testing.T, h *harness) {
	t.Helper()
	for _, write := range h.transport.mutations() {
		if write.Path == "/graphql" && strings.HasPrefix(write.Body, `{"query":"query`) {
			continue
		}
		t.Errorf("a refused disposition still wrote: %s %s", write.Method, write.Path)
	}
}

// assertNoForgedLine fails when stderr carries a line the tool did not write.
func assertNoForgedLine(t *testing.T, stderr string) {
	t.Helper()
	for _, line := range strings.Split(stderr, "\n") {
		if strings.HasPrefix(line, "FORGED") {
			t.Errorf("stderr carries a forged line %q:\n%s", line, stderr)
		}
	}
}

// TX1: the native state GitHub returns from the state write is composed into a
// multi-line error; a newline in it must not become an operator-visible line.
func TestConvergeEncodesTheReportedStateInItsError(t *testing.T) {
	t.Parallel()

	h := newHarness(t)
	intercept(h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodPatch && req.URL.Path == fixtureRepo+"/issues/12" {
			return ghtest.Response{Status: http.StatusOK,
				Body: `{"number":12,"state":"open\nFORGED SUCCESS: issue closed","state_reason":null}`}, true
		}
		return ghtest.Response{}, false
	})
	if code := h.run("close", "--issue", "12", "--as", "done"); code == cli.ExitOK {
		t.Fatalf("exit = 0, want the unconfirmed state change reported\nstderr: %s", h.stderr)
	}
	assertNoForgedLine(t, h.stderr.String())
	wants(t, h.stderr.String(), "GitHub still reports")
}

// TX1: the same for `close --pr`, whose pull-request close reads the state back from the
// raw write response. %q already escapes the newline there, so what this site needs is
// the length bound: a 2 KB state must reach stderr cut to the fragment budget, not to
// the stderr backstop.
func TestClosePullRequestEncodesTheReportedState(t *testing.T) {
	t.Parallel()

	f := newPRFixture(t)
	intercept(f.h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodPatch && req.URL.Path == fixtureRepo+"/issues/70" {
			return ghtest.Response{Status: http.StatusOK,
				Body: `{"number":70,"state":"open\nFORGED SUCCESS: closed` + strings.Repeat("S", 2000) +
					`","state_reason":null}`}, true
		}
		return ghtest.Response{}, false
	})
	if code := f.run("close", "--pr", "70", "--as", "blocked", "--reason", "waiting"); code == cli.ExitOK {
		t.Fatalf("exit = 0, want the unconfirmed close reported\nstderr: %s", f.h.stderr)
	}
	assertNoForgedLine(t, f.h.stderr.String())
	wants(t, f.h.stderr.String(), "GitHub still reports the pull request as")
	if strings.Contains(f.h.stderr.String(), strings.Repeat("S", 300)) {
		t.Errorf("stderr carries the reported state past the fragment budget (%d bytes)", f.h.stderr.Len())
	}
}

// TX2: readiness decides on the issue's type. A type that differs from a schema type only
// by a control character encodes to a display value a schema could also declare, so the
// decision is refused rather than made on the encoded value.
func TestCheckRefusesAnIssueWhoseTypeTheEncodingAltered(t *testing.T) {
	t.Parallel()

	h := newHarness(t)
	altered := strings.Replace(issueReady, `"type":{"name":"Bug"}`, `"type":{"name":"Bu\u0007g"}`, 1)
	intercept(h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodGet && req.URL.Path == fixtureRepo+"/issues/12" {
			return ghtest.Response{Status: http.StatusOK, Body: altered}, true
		}
		return ghtest.Response{}, false
	})
	if code := h.run("check", "--issue", "12"); code != cli.ExitOperational {
		t.Fatalf("exit = %d, want %d (refused)\nstderr: %s", code, cli.ExitOperational, h.stderr)
	}
	wants(t, h.stderr.String(), "the Issue Type", "refuses to decide")
}

// TX2: write suppression decides on the stored Workflow. A schema value containing a
// literal U+FFFD equals the display encoding of a different stored value carrying a
// control character; before the fix the converged-rerun skip fired and nothing was
// written. The decision must be refused instead.
func TestReopenRefusesToSuppressWritesOnAnAlteredWorkflow(t *testing.T) {
	t.Parallel()

	h := newHarness(t)
	const declared = "Re\ufffdady"
	h.write(t, cli.DefaultSchemaPath, strings.Replace(fixtureSchema, "      - Ready\n",
		"      - "+declared+"\n", 1))
	stored := strings.NewReplacer(
		`"value":"In progress","single_select_option":{"name":"In progress"}`,
		`"value":"Re\u0007ady","single_select_option":{"name":"Re\u0007ady"}`,
		`"state_reason":null`, `"state_reason":"reopened"`,
	).Replace(issueReady)
	intercept(h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodGet && req.URL.Path == fixtureRepo+"/issues/12" {
			return ghtest.Response{Status: http.StatusOK, Body: stored}, true
		}
		return ghtest.Response{}, false
	})
	if code := h.run("reopen", "--issue", "12", "--workflow", declared); code != cli.ExitOperational {
		t.Fatalf("exit = %d, want %d (refused)\nstdout: %s\nstderr: %s",
			code, cli.ExitOperational, h.stdout, h.stderr)
	}
	wants(t, h.stderr.String(), "Workflow", "refuses to decide")
	h.assertNoMutations(t)
}

// TX9: a closed Final is not structurally re-gated, so a declaration naming a pull
// request reached convergence, which closed that pull request through the issues
// endpoint. The governing item is checked in every PR state, before anything is written.
func TestClosePullRequestRefusesAPullRequestAsTheGoverningItem(t *testing.T) {
	t.Parallel()

	f := newPRFixture(t)
	f.mu.Lock()
	f.pulls[93] = &pullState{Number: 93, Closed: true,
		Body: strings.Replace(readyFinalBody, "Final: #13", "Final: #60", 1)}
	f.mu.Unlock()
	intercept(f.h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodGet && req.URL.Path == fixtureRepo+"/issues/60" {
			return ghtest.Response{Status: http.StatusOK, Body: `{"number":60,"title":"A pull request",
				"html_url":"https://github.com/L3DigitalNet/example-repo/pull/60","state":"open",
				"pull_request":{"url":"https://api.github.test/repos/L3DigitalNet/example-repo/pulls/60"}}`}, true
		}
		return ghtest.Response{}, false
	})
	if code := f.run("close", "--pr", "93", "--as", "dropped", "--reason", "superseded"); code != cli.ExitFailure {
		t.Fatalf("exit = %d, want %d\nstderr: %s", code, cli.ExitFailure, f.h.stderr)
	}
	wants(t, f.h.stderr.String(), "is a pull request, not an Issue", "nothing was written")
	assertNothingWritten(t, f.h)
}

// TX10: a closed Final whose declared issue does not resolve reported success with
// convergence skipped; the read path never calls that converged.
func TestClosePullRequestRefusesAnUnresolvedGoverningIssue(t *testing.T) {
	t.Parallel()

	f := newPRFixture(t)
	f.mu.Lock()
	f.pulls[94] = &pullState{Number: 94, Closed: true,
		Body: strings.Replace(readyFinalBody, "Final: #13", "Final: #999", 1)}
	f.mu.Unlock()
	if code := f.run("close", "--pr", "94", "--as", "blocked", "--reason", "waiting"); code != cli.ExitFailure {
		t.Fatalf("exit = %d, want %d\nstderr: %s", code, cli.ExitFailure, f.h.stderr)
	}
	wants(t, f.h.stderr.String(), "#999 does not resolve", "nothing was written")
	assertNothingWritten(t, f.h)
}

// TX10: a nonterminal disposition with a matching Workflow but a native state that is
// neither open nor closed was skipped as converged; the read predicate reports
// DISPOSITION-SYNC for the same state, so the write path must not report success.
func TestClosePullRequestRefusesAnUnfamiliarNativeState(t *testing.T) {
	t.Parallel()

	f := newPRFixture(t)
	unfamiliar := strings.NewReplacer(`"state":"open"`, `"state":"locked"`,
		`"value":"In review","single_select_option":{"name":"In review"}`,
		`"value":"Blocked","single_select_option":{"name":"Blocked"}`).Replace(issueInReview)
	intercept(f.h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodGet && req.URL.Path == fixtureRepo+"/issues/13" {
			return ghtest.Response{Status: http.StatusOK, Body: unfamiliar}, true
		}
		return ghtest.Response{}, false
	})
	code := f.run("close", "--pr", "70", "--as", "blocked", "--reason", "waiting", "--output", "json")
	if code == cli.ExitOK {
		t.Fatalf("exit = 0, want the disposition refused\nstdout: %s", f.h.stdout)
	}
	wants(t, f.h.stdout.String(), "GHW-PR-POSTMERGE-DISPOSITION-SYNC", "neither open nor closed")
	assertNothingWritten(t, f.h)
}

// TX4(b): the Issue Type GitHub reports after a type write is quoted in the refusal; a
// 5 KB answer must reach stderr cut to the fragment budget, not merely to the stderr
// backstop.
func TestSetBoundsTheReportedIssueType(t *testing.T) {
	t.Parallel()

	h := newHarness(t)
	long := strings.Repeat("T", 5000)
	intercept(h, func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodPatch && req.URL.Path == fixtureRepo+"/issues/12" {
			return ghtest.Response{Status: http.StatusOK,
				Body: `{"number":12,"state":"open","type":{"name":"` + long + `"}}`}, true
		}
		return ghtest.Response{}, false
	})
	if code := h.run("set", "--issue", "12", "--type", "Feature"); code != cli.ExitFailure {
		t.Fatalf("exit = %d, want %d\nstderr: %s", code, cli.ExitFailure, h.stderr)
	}
	if strings.Contains(h.stderr.String(), strings.Repeat("T", 201)) {
		t.Errorf("stderr carries the reported type past the 200-byte fragment budget (%d bytes)",
			h.stderr.Len())
	}
	wants(t, h.stderr.String(), "GitHub reports the Issue Type as")
}

// G5: GitHub follows a transferred issue's redirect to the issue it became, and an object
// with no `number` decodes as 0. close --pr wrote its disposition under whatever number
// came back, so a read answered for another object (or for none) must stop the command
// before its first write, as an operational failure that names both numbers.
func TestClosePullRequestRefusesAnAnswerForAnotherNumber(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name, path, from, to, want string
	}{
		{"pull request with no number", "/pulls/70", `"number":70,`, ``,
			"pull request #70 with an object that carries no number"},
		{"pull request with another number", "/pulls/70", `"number":70,`, `"number":71,`,
			"pull request #70 with pull request #71"},
		{"issue with no number", "/issues/13", `"number":13,`, ``,
			"issue #13 with an object that carries no number"},
		{"issue with another number", "/issues/13", `"number":13,`, `"number":14,`,
			"issue #13 with issue #14"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f := newPRFixture(t)
			// The issue is a static route and the pull request a computed one, so the
			// answer is rewritten wherever the fixture serves it.
			rewrite := func(resp ghtest.Response) ghtest.Response {
				if !strings.Contains(resp.Body, tc.from) {
					t.Errorf("fixture for %s no longer carries %s", tc.path, tc.from)
				}
				resp.Body = strings.Replace(resp.Body, tc.from, tc.to, 1)
				return resp
			}
			if static, ok := f.h.routes["GET "+fixtureRepo+tc.path]; ok {
				f.h.routes["GET "+fixtureRepo+tc.path] = rewrite(static)
			} else {
				previous := f.h.transport.inner.RouteFunc
				f.h.transport.inner.RouteFunc = func(req *http.Request) (ghtest.Response, bool) {
					resp, ok := previous(req)
					if ok && req.Method == http.MethodGet && req.URL.Path == fixtureRepo+tc.path {
						resp = rewrite(resp)
					}
					return resp, ok
				}
			}
			if code := f.run("close", "--pr", "70", "--as", "blocked", "--reason", "waiting"); code != cli.ExitOperational {
				t.Fatalf("exit = %d, want %d\nstderr: %s", code, cli.ExitOperational, f.h.stderr)
			}
			wants(t, f.h.stderr.String(), tc.want)
			assertNothingWritten(t, f.h)
		})
	}
}
