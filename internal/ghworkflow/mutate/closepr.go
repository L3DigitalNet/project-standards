package mutate

// `gh-workflow close --pr P --as OUTCOME --reason S` (spec FR-034): the sole paired route
// for intentionally closing an open Final pull request unmerged.
//
// The ordering is the whole point of the command. The disposition record is written
// *before* the PR closes, because a comment written after a failed close is recoverable
// evidence while a close without a record leaves a terminal PR whose intent no later read
// can reconstruct — and FR-029 forbids inferring any lifecycle outcome from closure. The
// record is immutable: the first canonical outcome and reason stand, and a same-outcome
// rerun reuses them even when the operator passes a different `--reason`, because the
// evidence describes the decision that was made, not the last sentence typed about it.
//
// The recorded VALUE is the lowercase disposition token (`in-progress`, `in-review`,
// `blocked`, `dropped`), which is the vocabulary internal/ghworkflow/relation's Post-merge
// predicate reads back out of the comment. FR-034's prose spells the value as the Workflow
// name (`In progress`); writing that spelling would make every record this command writes
// unreadable to the engine that validates it, so the two ends are kept in agreement here
// and the spelling difference is a spec question, not a licence to write evidence the
// package cannot parse. Cross-file contract: the record's shape is owned by
// relation.FormatDispositionRecord and relation.ParseDispositionRecord, which this command
// writes and reads through, and relation's `dispositionWorkflow` map is the value
// counterpart — change either end and update both.

import (
	"context"
	"fmt"
	"strings"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/render"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
)

// The ordered boundaries of the Final-disposition operation.
const (
	stepRecordDisposition = "record-disposition"
	stepClosePR           = "close-pull-request"
	stepConvergeWorkflow  = "converge-issue-workflow"
)

// dispositionOutcomes maps each accepted `--as` value to the Workflow value the governing
// Issue converges to. It is derived from the engine's own disposition vocabulary so the
// writer and the Post-merge validator cannot drift apart.
var dispositionOutcomes = map[string]string{
	relation.DispositionInProgress: relation.WorkflowInProgress,
	relation.DispositionInReview:   relation.WorkflowInReview,
	relation.DispositionBlocked:    relation.WorkflowBlocked,
	relation.DispositionDropped:    relation.WorkflowDropped,
}

// dispositionOrder fixes the order refusals list the vocabulary in, because a map's
// iteration order would make the same refusal read differently on every run.
var dispositionOrder = []string{
	relation.DispositionInProgress, relation.DispositionInReview,
	relation.DispositionBlocked, relation.DispositionDropped,
}

func closePullRequest(ctx context.Context, env *cli.Env, tgt *target, mode cli.OutputMode,
	number int, as, reason string,
) error {
	outcome := strings.ToLower(strings.TrimSpace(as))
	workflow, ok := dispositionOutcomes[outcome]
	if !ok {
		// `done` is refused by name because it is the plausible mistake: a Final that
		// earned Done is merged, not closed, and accepting it here would let the command
		// record completion for work that was never admitted.
		return cli.Usagef("pass --as with one of %s; a Final PR that earned %q is merged, not closed",
			strings.Join(dispositionOrder, ", "), relation.WorkflowDone)
	}
	trimmed := strings.TrimSpace(reason)
	if trimmed == "" {
		return cli.Usagef("pass --reason with the one-line reason to record before closing the pull request")
	}
	if strings.ContainsAny(trimmed, "\r\n") {
		// The record's shape is fixed at exactly two lines, and the engine reads the
		// disposition from the first: a multi-line reason would push text into a position
		// where a later read cannot tell reason from record.
		return cli.Usagef("--reason must be a single line; the disposition record's shape is fixed")
	}

	schema, err := tgt.loadSchema(env)
	if err != nil {
		return err
	}
	repo, err := tgt.resolve(env)
	if err != nil {
		return err
	}
	client, err := env.Client(ctx)
	if err != nil {
		return err
	}

	gate, err := loadPRGate(ctx, client, repo, schema, number, relation.PhaseStructural)
	if err != nil {
		return err
	}
	if gate.Decl.Relationship != relation.RelationshipFinal {
		return cli.Usagef("%s#%d declares %s, and this route closes only a Final PR; "+
			"Supporting and Standalone closure is lifecycle-neutral and needs no disposition record",
			repo, number, relationshipLabel(gate.Decl.Relationship))
	}
	if gate.PR.IsMerged() {
		return cli.Usagef("%s#%d is merged, so it has no unmerged disposition to record", repo, number)
	}
	if enabled, _ := gate.PR.AutoMergeEnabled(); enabled {
		return cli.Usagef("%s#%d has auto-merge armed; disable it before recording a disposition, "+
			"or the pull request may merge while the record says it was abandoned", repo, number)
	}

	rec := newSteps(stepRecordDisposition, stepClosePR, stepConvergeWorkflow)
	envelope := cli.NewEnvelope("close", cli.ResultClear, prTarget(repo, number, gate.PR.HTMLURL))
	envelope.Gate = cli.Gate(relation.PhaseStructural)

	// An open PR must be structurally resolvable before its closure is recorded (FR-034).
	// A closed one is not re-gated: its structural findings are immutable terminal evidence
	// (EC-014), and refusing to record the disposition of an already-closed Final would
	// leave exactly the unrecorded terminal state this command exists to prevent.
	if gate.PR.State == stateOpen && !gate.Result.Clear() {
		envelope.Findings = gate.Result.Findings
		envelope.Result = cli.ResultDomainFinding
		envelope.Steps = rec.list()
		if writeErr := cli.WriteEnvelope(envelope, mode, env); writeErr != nil {
			return writeErr
		}
		return domainf("%s#%d is not a structurally resolvable Final: %d finding(s), and nothing was written",
			repo, number, len(gate.Result.Findings))
	}

	// The governing work item must be convergeable before anything is written, in every
	// PR state. The structural gate above runs only for an open PR, so without this a
	// closed Final whose declaration names a pull request would have that pull request
	// closed through the issues endpoint by convergence, and one naming nothing that
	// resolves would report success with convergence skipped.
	if finding, refused := convergenceRefusal(gate, outcome); refused {
		envelope.Findings = append(envelope.Findings, finding)
		envelope.Result = cli.ResultDomainFinding
		envelope.Steps = rec.list()
		if writeErr := cli.WriteEnvelope(envelope, mode, env); writeErr != nil {
			return writeErr
		}
		return domainf("%s#%d: %s, so nothing was written", repo, number, finding.Message)
	}

	stepErr := dispositionSteps(ctx, client, gate, outcome, workflow, trimmed, rec, &envelope)
	envelope.Steps = rec.list()
	switch {
	case stepErr != nil:
		envelope.Result = cli.Classify(stepErr)
	case len(envelope.Findings) > 0:
		envelope.Result = cli.ResultDomainFinding
	}
	if writeErr := cli.WriteEnvelope(envelope, mode, env); writeErr != nil {
		return writeErr
	}
	if stepErr != nil {
		return stepErr
	}
	if envelope.Result == cli.ResultDomainFinding {
		return domainf("%s#%d: the recorded disposition conflicts with this invocation, and nothing was written",
			repo, number)
	}
	return nil
}

// convergenceRefusal reports why the governing work item cannot receive the disposition,
// or false when it can. It runs before the record is written, so a refusal leaves the
// pull request and its governing issue exactly as they were.
//
// Three cases refuse, each one a write the read path would not call converged:
//
//   - the declared number resolves to a pull request (the read path's
//     PULL-REQUEST-SHAPED finding), whose native state convergence would change through
//     the issues endpoint;
//   - the declared number does not resolve (ISSUE-UNRESOLVED), where skipping convergence
//     would report success for a disposition applied to nothing;
//   - a nonterminal outcome against an issue whose native state is neither open nor
//     closed. relation's disposition predicate wants state "open" for every nonterminal
//     outcome, so an unfamiliar or missing state is never converged and no write here
//     can make it so. The `dropped` outcome needs no such check: converge compares the
//     native state itself and closes the issue from any state.
//
// The predicate's state table is unexported in relation (dispositionNativeState); this
// check mirrors it locally until relation exports it.
func convergenceRefusal(gate *prGate, outcome string) (relation.Finding, bool) {
	declared := gate.Decl.IssueNumber
	switch {
	case gate.Issue == nil:
		return relation.Finding{
			Code: "GHW-PR-STRUCTURAL-ISSUE-UNRESOLVED", Phase: relation.PhaseStructural,
			Category: relation.CategoryNeedsDefinition, Effect: relation.EffectBlocksReady,
			Kind: relation.KindPullRequest, Number: gate.PR.Number,
			Message: fmt.Sprintf("the declared governing issue #%d does not resolve in this repository",
				declared),
			Remediation: "Correct the declaration to an existing Issue in the same repository, then rerun.",
		}, true
	case gate.Issue.IsPullRequest():
		return relation.Finding{
			Code: "GHW-PR-STRUCTURAL-ISSUE-PULL-REQUEST-SHAPED", Phase: relation.PhaseStructural,
			Category: relation.CategoryNeedsDefinition, Effect: relation.EffectBlocksReady,
			Kind: relation.KindPullRequest, Number: gate.PR.Number,
			Message:     fmt.Sprintf("#%d is a pull request, not an Issue, so it cannot govern work", declared),
			Remediation: "Correct the declaration to the governing Issue's number, then rerun.",
		}, true
	case outcome != relation.DispositionDropped &&
		gate.Issue.State != stateOpen && gate.Issue.State != stateClosed:
		return relation.Finding{
			Code: "GHW-PR-POSTMERGE-DISPOSITION-SYNC", Phase: relation.PhasePostMerge,
			Category: relation.CategorySynchronizationRequired, Effect: relation.EffectRequiresSynchronization,
			Kind: relation.KindIssue, Number: gate.Issue.Number,
			Message: fmt.Sprintf("issue #%d reports the native state %s, which is neither open nor closed, "+
				"so the disposition cannot be converged", gate.Issue.Number,
				quotedOrUnset(safetext.Bound(gate.Issue.State, safetext.FragmentBytes))),
			Remediation: "Inspect the issue on GitHub; rerun once it reports open or closed.",
		}, true
	}
	return relation.Finding{}, false
}

// dispositionSteps performs the ordered record, close, and convergence.
func dispositionSteps(ctx context.Context, client *ghapi.Client, gate *prGate,
	outcome, workflow, reason string, rec *steps, envelope *cli.Envelope,
) error {
	repo := render.Repository{Owner: gate.Owner, Name: gate.Name}
	number := gate.PR.Number

	comments, err := client.ListIssueComments(ctx, repo.Owner, repo.Name, number)
	if err != nil {
		return err
	}
	actor, err := client.AuthenticatedLogin(ctx)
	if err != nil {
		return err
	}
	recorded := recordedDispositions(comments, actor)
	switch {
	case len(recorded) == 0:
		body := relation.FormatDispositionRecord(outcome, reason)
		if _, err := client.CreateComment(ctx, repo.Owner, repo.Name, number, body); err != nil {
			rec.fail(stepRecordDisposition, "no disposition was recorded; the pull request is untouched")
			return err
		}
		rec.complete(stepRecordDisposition, "recorded Final-Disposition: "+outcome)
	case len(recorded) == 1 && recorded[0] == outcome:
		// The record is immutable evidence, so a same-outcome rerun reuses it even when the
		// caller passed a different --reason. This is the resume path: the first attempt
		// wrote the record and failed later, and the rerun continues from here.
		rec.skip(stepRecordDisposition, "the pull request already records Final-Disposition: "+outcome)
	default:
		rec.fail(stepRecordDisposition, "the existing disposition record is not this outcome")
		envelope.Findings = append(envelope.Findings, relation.Finding{
			Code: "GHW-PR-POSTMERGE-DISPOSITION-CONFLICT", Phase: relation.PhasePostMerge,
			Category: relation.CategoryDispositionRequired, Effect: relation.EffectRequiresDisposition,
			Kind: relation.KindPullRequest, Number: number,
			Message: fmt.Sprintf("this pull request already records the disposition %s, and %q was requested",
				strings.Join(recorded, ", "), outcome),
			Remediation: "The first canonical record is immutable; resolve the contradiction explicitly rather than recording a second outcome.",
		})
		return nil
	}

	if gate.PR.State == stateClosed {
		rec.skip(stepClosePR, "the pull request is already closed")
	} else {
		// A pull request is closed through the issues endpoint, which is the same object:
		// GitHub serves every pull request as an issue for the shared members, and state is
		// one of them. No close reason is sent — `not_planned` is Issue vocabulary, and the
		// PR's own disposition is the record written above, not a native reason.
		updated, err := client.SetIssueState(ctx, repo.Owner, repo.Name, number, stateClosed, "")
		if err != nil {
			rec.fail(stepClosePR, "the pull request is still open; the disposition record stands and rerunning resumes")
			return err
		}
		if updated.State != stateClosed {
			// The state is the raw write response, so it is bounded before it is quoted.
			state := quotedOrUnset(safetext.Bound(updated.State, safetext.FragmentBytes))
			rec.fail(stepClosePR, "GitHub still reports the pull request as "+state)
			return domainf("%s#%d: GitHub still reports the pull request as %s after the close",
				repo, number, state)
		}
		rec.complete(stepClosePR, "the pull request is closed unmerged")
	}

	// convergenceRefusal already refused an unresolved issue before anything was written;
	// reaching here without one is a broken invariant, and it must not read as success.
	if gate.GoverningIssue() == 0 {
		rec.fail(stepConvergeWorkflow, "no governing issue resolved")
		return fmt.Errorf("%s#%d: no governing issue resolved after the disposition was recorded", repo, number)
	}
	return convergeDisposition(ctx, client, gate, outcome, workflow, rec, envelope)
}

// convergeDisposition applies the recorded outcome to the governing Issue.
//
// `dropped` is the one terminal outcome, so it runs the existing paired terminal sequence
// rather than writing a Workflow value beside an open Issue — the divergence FR-021 exists
// to prevent. A nonterminal outcome against a closed Issue runs the same sequence in the
// reopen direction, for the same reason; against an open Issue it is a single field write,
// because the native state already agrees.
func convergeDisposition(ctx context.Context, client *ghapi.Client, gate *prGate,
	outcome, workflow string, rec *steps, envelope *cli.Envelope,
) error {
	repo := render.Repository{Owner: gate.Owner, Name: gate.Name}
	issueNumber := gate.GoverningIssue()

	if outcome == relation.DispositionDropped {
		move := transition{
			state: stateClosed, reason: "not_planned", workflow: relation.WorkflowDropped,
			rerun: fmt.Sprintf("close --issue %d --as dropped", issueNumber),
		}
		result, err := converge(ctx, client, repo, issueNumber, move, nil)
		if err != nil {
			rec.fail(stepConvergeWorkflow, fmt.Sprintf(
				"the disposition stands; issue #%d did not converge to %s and rerunning retries it",
				issueNumber, relation.WorkflowDropped))
			return err
		}
		rec.complete(stepConvergeWorkflow, result.Message)
		return nil
	}

	if gate.Issue != nil && gate.Issue.State == stateClosed {
		move := transition{
			state: stateOpen, reason: reasonReopened, workflow: workflow,
			rerun: fmt.Sprintf("reopen --issue %d --workflow %q", issueNumber, workflow),
		}
		result, err := converge(ctx, client, repo, issueNumber, move, nil)
		if err != nil {
			rec.fail(stepConvergeWorkflow, fmt.Sprintf(
				"the disposition stands; issue #%d is still closed and rerunning retries it", issueNumber))
			return err
		}
		rec.complete(stepConvergeWorkflow, result.Message)
		return nil
	}

	// Converged means Workflow AND native state, matching relation's disposition
	// predicate; convergenceRefusal has already refused any state other than open or
	// closed, and closed took the branch above, so the state check here is the predicate's
	// own condition restated rather than a new one.
	if gate.Workflow() == workflow && gate.Issue.State == stateOpen {
		rec.skip(stepConvergeWorkflow, fmt.Sprintf("issue #%d is already %q", issueNumber, workflow))
		return nil
	}
	values, err := resolveFieldIDs(ctx, client, repo.Owner,
		[]assignment{{Name: render.FieldWorkflow, Value: workflow}})
	if err != nil {
		// Only a schemaDriftError is drift. Through 1.7-rc every failure of the
		// field-identity read — a 503, an expired token, a truncated page — was reported
		// here as "the live organization schema has drifted", which sent the operator to
		// `gh-workflow audit` over a schema that was never read, and classified an
		// operational failure as a domain verdict. The two now separate exactly as
		// readySteps separates them (ready.go), so an unreachable API still exits 3.
		if finding, drift := driftFinding(err, relation.KindIssue, issueNumber); drift {
			envelope.Findings = append(envelope.Findings, finding)
			rec.fail(stepConvergeWorkflow, "the live organization schema has drifted from the baseline")
			return domainf("%s: %v", repo, err)
		}
		rec.fail(stepConvergeWorkflow, fmt.Sprintf(
			"the disposition stands; issue #%d is still %s and the field identities could not be read",
			issueNumber, quotedOrUnset(gate.Workflow())))
		return err
	}
	if err := client.AddIssueFieldValues(ctx, repo.Owner, repo.Name, issueNumber, values); err != nil {
		rec.fail(stepConvergeWorkflow, fmt.Sprintf(
			"the disposition stands; issue #%d is still %s and rerunning retries it",
			issueNumber, quotedOrUnset(gate.Workflow())))
		return err
	}
	rec.complete(stepConvergeWorkflow, fmt.Sprintf("issue #%d Workflow = %s", issueNumber, workflow))
	return nil
}

// recordedDispositions returns the distinct disposition values already recorded on the
// pull request BY actor, in first-seen order, read through relation.ParseDispositionRecord
// — the parser the gate's Post-merge predicate uses, so `check`/`receipt` and `close --pr`
// classify every comment identically (#264). Duplicates of one value are not a
// contradiction — ERR-015 distinguishes repeated evidence from conflicting evidence, and
// an interrupted rerun may legitimately have written the same record twice.
//
// Only the authenticated actor's comments count, matching relation.trustedAuthor, which
// applies the same rule to the same evidence on the read-only gate path — both ends must
// move together or `check --through post-merge` and `close --pr` disagree about the same
// pull request. Without the filter a third party's comment reaches the conflict branch
// above, where it permanently blocks the record this command exists to write, or matches
// the requested outcome and suppresses the operator's own `--reason`.
func recordedDispositions(comments []ghapi.Comment, actor string) []string {
	seen := map[string]bool{}
	var values []string
	for _, comment := range comments {
		if actor == "" || !strings.EqualFold(comment.AuthorLogin(), actor) {
			continue
		}
		record, ok := relation.ParseDispositionRecord(comment.Body)
		if ok && !seen[record.Value] {
			seen[record.Value] = true
			values = append(values, record.Value)
		}
	}
	return values
}

// relationshipLabel names a parsed relationship the way the PR body declares it.
func relationshipLabel(r relation.Relationship) string {
	switch r {
	case relation.RelationshipFinal:
		return "Final"
	case relation.RelationshipSupporting:
		return "Supporting"
	case relation.RelationshipStandalone:
		return "Standalone"
	case relation.RelationshipNone:
		return "no canonical governing-work relationship"
	default:
		return string(r)
	}
}
