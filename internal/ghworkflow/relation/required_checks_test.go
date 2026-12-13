package relation_test

import (
	"slices"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
)

// #261 at the engine boundary: every entry sharing a required name must pass, so the
// engine's verdict cannot depend on the order a caller lists entries in. Through payload
// 1.10 a name-keyed map let the last entry win, which failed both ways.
func TestRequiredChecksAreOrderIndependentInTheEngine(t *testing.T) {
	t.Parallel()

	success := relation.CheckState{Name: "gate", Status: "completed", Conclusion: "success"}
	failure := relation.CheckState{Name: "gate", Status: "completed", Conclusion: "failure"}
	for _, tc := range []struct {
		name    string
		entries []relation.CheckState
		want    []string
	}{
		{"failure then success", []relation.CheckState{failure, success}, []string{"GHW-PR-MERGE-CHECK-FAILING"}},
		{"success then failure", []relation.CheckState{success, failure}, []string{"GHW-PR-MERGE-CHECK-FAILING"}},
		{"duplicated success", []relation.CheckState{success, success}, nil},
		{"ambiguous selection", []relation.CheckState{{Name: "gate", Ambiguous: true, Detail: "x"}},
			[]string{"GHW-PR-MERGE-CHECK-AMBIGUOUS"}},
		{"missing pinned requirement beside a pass", []relation.CheckState{success, {Name: "gate", Missing: true}},
			[]string{"GHW-PR-MERGE-CHECK-MISSING"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			topology := openTopology()
			topology.PullRequest.RequiredChecks = tc.entries
			var got []string
			for _, finding := range relation.Evaluate(topology, relation.PhaseMerge).Findings {
				got = append(got, finding.Code)
			}
			if !slices.Equal(got, tc.want) {
				t.Errorf("findings = %v, want %v", got, tc.want)
			}
		})
	}
}
