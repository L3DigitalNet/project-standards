package mutate_test

import (
	"slices"
	"testing"
	"time"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/mutate"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
)

// #264: `check`/`receipt` (the read-path Post-merge predicate) and `close --pr` (the write
// path's record reader) classify the same comment identically. Through payload 1.10 they
// used two parsers: an indented marker counted for `close --pr` and not for `check`, and
// both took a fenced example or a prose mention for the record.
func TestDispositionRecordReadAndWritePathsAgree(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name, body string
		want       string // "" = not a record
	}{
		{"canonical record", "Final-Disposition: dropped\nReason: superseded\n", "dropped"},
		{"canonical shape with an unknown value", "Final-Disposition: abandoned\nReason: x\n", "abandoned"},
		{"fenced example", "```\nFinal-Disposition: dropped\nReason: example\n```\n", ""},
		{"fenced example after prose", "Shape:\n```\nFinal-Disposition: dropped\nReason: example\n```\n", ""},
		{"prose mention mid-comment", "We might record\nFinal-Disposition: dropped\nReason: x\n", ""},
		{"missing Reason", "Final-Disposition: dropped\n", ""},
		{"indented marker", "   Final-Disposition: dropped\nReason: indented\n", ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			written := mutate.RecordedDispositionsForTest(
				[]ghapi.Comment{{Author: "agent", Body: tc.body}}, "agent")

			topology := relation.Topology{
				PullRequest: relation.PullRequest{
					Number: 40, State: "closed", Body: "## Governing work\n\nFinal: #12\n",
					Comments: []relation.Comment{{Author: "agent", Body: tc.body}},
				},
				GoverningIssue: &relation.Issue{Number: 12, State: "open", IssueType: "Task",
					Workflow: relation.WorkflowInReview},
				Now: time.Date(2026, 12, 13, 0, 0, 0, 0, time.UTC), TrustedAuthors: []string{"agent"},
			}
			readMissing := false
			for _, finding := range relation.Evaluate(topology, relation.PhasePostMerge).Findings {
				if finding.Code == "GHW-PR-POSTMERGE-DISPOSITION-MISSING" {
					readMissing = true
				}
			}

			if tc.want == "" {
				if len(written) != 0 || !readMissing {
					t.Errorf("not a record: close --pr read %v, check reported missing = %v; want none and true",
						written, readMissing)
				}
				return
			}
			if !slices.Equal(written, []string{tc.want}) || readMissing {
				t.Errorf("record %q: close --pr read %v, check reported missing = %v; want [%s] and false",
					tc.want, written, readMissing, tc.want)
			}
		})
	}
}
