package render_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

// #265 TX3: the human summary renders its attention section from the raw relation
// findings, before the JSON envelope is built, so it needs the envelope's finding
// boundary of its own. A required-check context is configured by whoever administers the
// branch rules and is quoted into the finding that reports it missing; 100 KB of it must
// reach the operator cut to the finding budget, through the real `summary` output.
func TestSummaryBoundsARemoteRequiredContextInTheAttentionSection(t *testing.T) {
	t.Parallel()

	requiredContext := "ctx-" + strings.Repeat("c", 100<<10)
	h := newHarness(t)
	h.transport.Routes["GET /repos/L3DigitalNet/example-repo/rules/branches/main"] = ghtest.Response{
		Status: http.StatusOK,
		Body: `[{"type":"required_status_checks","parameters":{"required_status_checks":[{"context":"` +
			requiredContext + `"}]}}]`,
	}

	code := h.run("summary")
	out := h.stdout.String()
	if code != cli.ExitOK && code != cli.ExitFailure {
		t.Fatalf("summary = %d, want a rendered report (stderr: %s)", code, h.stderr)
	}
	if !strings.Contains(out, "ctx-ccc") {
		t.Fatalf("the summary does not report the missing required context at all:\n%.2000s", out)
	}
	if len(out) > 32<<10 {
		t.Errorf("summary is %d bytes for a 100 KB context, want the finding cut to its budget", len(out))
	}
	if strings.Contains(out, strings.Repeat("c", 4096)) {
		t.Error("the summary carries a context run longer than the finding budget")
	}
}
