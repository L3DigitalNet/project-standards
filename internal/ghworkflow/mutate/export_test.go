package mutate

import (
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
)

// The two Workflow values the `land` transaction moves between, exposed to the external
// test package so its fixture cannot spell them differently from the command under test.
// A fixture that wrote "ready" in the wrong case would make the advance step skip, and the
// test would still pass while proving nothing.
const (
	WorkflowReadyForTest      = workflowReady
	WorkflowInProgressForTest = relation.WorkflowInProgress
)

// LandingProofCommandForTest renders the landing-proof diff for files exactly as the step
// does — paths selected by landingProofPaths, then quoted into the command — because the
// command is a contract with the operator who runs it rather than an implementation
// detail.
func LandingProofCommandForTest(baseRef, headSHA string, files []ghapi.PullRequestFile) string {
	paths, _ := landingProofPaths(baseRef, headSHA, files)
	return landingProofCommand(baseRef, headSHA, paths)
}

// RecordedDispositionsForTest exposes the write path's record reader so the shared-parser
// table test can feed `close --pr` and the read-path gate the same comments (#264).
var RecordedDispositionsForTest = recordedDispositions

// LandingProofMessageForTest exposes the whole landing-proof step message, whose path cap
// and refusal of unprintable refs are part of the same operator contract.
var LandingProofMessageForTest = landingProofMessage
