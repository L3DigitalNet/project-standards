package mutate_test

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

// #265: a 2xx `merged: false` answer carries GitHub's reason in `message`, and `merge`
// relays it into the merge step and into the error cli prints to stderr. The message
// here is 5 KB behind an escape sequence; both surfaces must carry at most the 200-byte
// budget plus the ellipsis, encoded.
func TestMergeBoundsAnUnmergedResponseMessage(t *testing.T) {
	t.Parallel()

	f := newPRFixture(t)
	hostile := "\x1b[2J" + strings.Repeat("m", 5000)
	answer, err := json.Marshal(map[string]any{"sha": headSHA, "merged": false, "message": hostile})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	// Wrapped ahead of the fixture's own route, which always merges: GitHub's `merged:
	// false` with a 2xx status is the shape no other fixture produces.
	previous := f.h.transport.inner.RouteFunc
	f.h.transport.inner.RouteFunc = func(req *http.Request) (ghtest.Response, bool) {
		if req.Method == http.MethodPut && req.URL.Path == fixtureRepo+"/pulls/60/merge" {
			return ghtest.Response{Status: http.StatusOK, Body: string(answer)}, true
		}
		return previous(req)
	}

	if code := f.run("merge", "--pr", "60", "--output", "json"); code == cli.ExitOK {
		t.Fatalf("exit = %d, want a failure for a merge GitHub did not perform", code)
	}

	// Each surface is the tool's fixed prefix plus one bounded relayed message, so a
	// generous fixed allowance for the prefix still sits far below the 5 KB input.
	const bound = 200 + len("…") + 200

	envelope := decodeEnvelope(t, f.h.stdout.Bytes())
	var mergeStep *cli.Step
	for i := range envelope.Steps {
		if envelope.Steps[i].Name == "merge" {
			mergeStep = &envelope.Steps[i]
		}
	}
	if mergeStep == nil || mergeStep.Status != cli.StepFailed {
		t.Fatalf("merge step = %+v, want it failed", mergeStep)
	}
	if len(mergeStep.Message) > bound || !strings.Contains(mergeStep.Message, "…") {
		t.Errorf("merge step message is %d bytes, want the relayed text cut to the budget: %q",
			len(mergeStep.Message), mergeStep.Message)
	}

	// The remote reason must survive in bounded form, not be dropped: an empty or
	// generic message would satisfy the size check while telling the operator nothing.
	stderr := f.h.stderr.String()
	if len(stderr) > bound || !strings.Contains(stderr, "did not merge") {
		t.Errorf("stderr is %d bytes, want the bounded refusal: %q", len(stderr), stderr)
	}
	relayed := "\ufffd[2J" + strings.Repeat("m", 200-len("\ufffd[2J")) + "…"
	if !strings.Contains(stderr, relayed) || !strings.Contains(mergeStep.Message, relayed) {
		t.Errorf("the bounded reason %q is missing from stderr %q or the step %q",
			relayed, stderr, mergeStep.Message)
	}
	if strings.Contains(stderr, "\x1b") || !utf8.ValidString(stderr) {
		t.Errorf("stderr = %q, want the relayed message encoded and valid UTF-8", stderr)
	}
}
