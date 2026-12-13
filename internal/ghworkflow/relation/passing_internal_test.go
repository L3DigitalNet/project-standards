package relation

import (
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
)

// The engine's passing-conclusion set and the selector's (ghapi.PassingConclusion) are a
// cross-package contract: if they diverged, a conclusion the selector rejects could clear
// the engine or the reverse. Every check-run conclusion GitHub documents, plus edge words,
// must classify identically.
func TestPassingConclusionSetsAgree(t *testing.T) {
	t.Parallel()

	for _, conclusion := range []string{
		"success", "failure", "neutral", "cancelled", "skipped", "timed_out", "action_required",
		"stale", "startup_failure", "", "Success", "error", "pending",
	} {
		if engine, selector := passingConclusion(conclusion), ghapi.PassingConclusion(conclusion); engine != selector {
			t.Errorf("conclusion %q: relation says %v, ghapi says %v", conclusion, engine, selector)
		}
	}
}
