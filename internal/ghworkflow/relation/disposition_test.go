package relation_test

import (
	"slices"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
)

// dispositionRecordCases is the #264 parser corpus: which comment bodies are a canonical
// FR-034 record. mutate's TestDispositionRecordReadAndWritePathsAgree repeats the
// rejection shapes through both command paths.
var dispositionRecordCases = []struct {
	name, body string
	want       string // "" = not a record
}{
	{"canonical record", "Final-Disposition: dropped\nReason: superseded by #9\n", "dropped"},
	{"canonical record with CRLF", "Final-Disposition: blocked\r\nReason: waiting on upstream\r\n", "blocked"},
	{"canonical record followed by discussion", "Final-Disposition: in-review\nReason: reopened\n\nMore context.", "in-review"},
	{"canonical shape with an unknown value is still a record", "Final-Disposition: abandoned\nReason: x\n", "abandoned"},
	{"fenced example", "```\nFinal-Disposition: dropped\nReason: example\n```\n", ""},
	{"fenced example after prose", "Use this shape:\n\n```text\nFinal-Disposition: dropped\nReason: example\n```\n", ""},
	{"prose mention mid-comment", "We could write\nFinal-Disposition: dropped\nReason: maybe\n", ""},
	{"missing Reason line", "Final-Disposition: dropped\n", ""},
	{"empty Reason", "Final-Disposition: dropped\nReason:   \n", ""},
	{"Reason not on the second line", "Final-Disposition: dropped\n\nReason: late\n", ""},
	{"indented marker", "  Final-Disposition: dropped\nReason: indented\n", ""},
	{"no space after the colon", "Final-Disposition:dropped\nReason: x\n", ""},
	{"empty value", "Final-Disposition: \nReason: x\n", ""},
}

func TestParseDispositionRecord(t *testing.T) {
	t.Parallel()

	for _, tc := range dispositionRecordCases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			record, ok := relation.ParseDispositionRecord(tc.body)
			// want "" means REJECTED, asserted through ok — not an accepted record whose
			// value happens to be empty, which a value-only comparison cannot tell apart.
			switch {
			case tc.want == "" && ok:
				t.Errorf("ParseDispositionRecord(%q) accepted a record with value %q, want rejection",
					tc.body, record.Value)
			case tc.want != "" && (!ok || record.Value != tc.want):
				t.Errorf("ParseDispositionRecord(%q) = %q (ok=%v), want %q", tc.body, record.Value, ok, tc.want)
			}
		})
	}
	// The writer's output must round-trip through the reader, or `close --pr` would write
	// evidence its own gate cannot see.
	if record, ok := relation.ParseDispositionRecord(relation.FormatDispositionRecord("dropped", "why")); !ok ||
		record.Value != "dropped" || record.Reason != "why" {
		t.Errorf("FormatDispositionRecord does not round-trip: %+v ok=%v", record, ok)
	}
}

// Read-path convergence checks native state as well as Workflow (#264): `close --pr`
// closes the issue for `dropped` and leaves it open otherwise, so a record whose Workflow
// matches but whose native state does not is not converged.
func TestDispositionConvergenceRequiresNativeState(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name, value, workflow, state string
		want                         []string
	}{
		{"dropped and closed", "dropped", relation.WorkflowDropped, "closed", nil},
		{"dropped but still open", "dropped", relation.WorkflowDropped, "open", []string{"GHW-PR-POSTMERGE-DISPOSITION-SYNC"}},
		{"blocked and open", "blocked", relation.WorkflowBlocked, "open", nil},
		{"blocked but closed", "blocked", relation.WorkflowBlocked, "closed", []string{"GHW-PR-POSTMERGE-DISPOSITION-SYNC"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			topology := openTopology()
			topology.PullRequest.State = "closed"
			topology.PullRequest.Comments = []relation.Comment{
				{Author: "agent", Body: relation.FormatDispositionRecord(tc.value, "decided")},
			}
			topology.GoverningIssue.Workflow, topology.GoverningIssue.State = tc.workflow, tc.state
			var got []string
			for _, finding := range relation.Evaluate(topology, relation.PhasePostMerge).Findings {
				if finding.Phase == relation.PhasePostMerge {
					got = append(got, finding.Code)
				}
			}
			if !slices.Equal(got, tc.want) {
				t.Errorf("post-merge findings = %v, want %v", got, tc.want)
			}
		})
	}
}
