package mutate

import (
	"context"
	"flag"
	"fmt"
	"strings"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/orgschema"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/render"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
)

// Native state reasons. `reopened` is what GitHub records for a restored issue; the two
// closed reasons are the halves of the terminal pairing the vocabulary reference fixes.
const (
	stateOpen      = "open"
	stateClosed    = "closed"
	reasonReopened = "reopened"
)

// transition is one ordered terminal sequence: the native state and reason to apply
// first, the Workflow value to apply second, and the invocation that reruns it.
type transition struct {
	state    string
	reason   string
	workflow string
	rerun    string
}

func runClose(ctx context.Context, env *cli.Env, args []string) error {
	fs := flag.NewFlagSet("close", flag.ContinueOnError)
	tgt := addTargetFlags(fs, true)
	issue := fs.Int("issue", 0, "issue number to close")
	pull := fs.Int("pr", 0, "pull request number to close unmerged; only a Final PR has this route")
	as := fs.String("as", "", "terminal disposition: done or dropped for --issue; "+
		"in-progress, in-review, blocked, or dropped for --pr")
	prReason := fs.String("reason", "", "one-line reason recorded on the pull request before it closes (--pr only)")
	output := fs.String("output", string(cli.OutputHuman), "output format: human or json")
	if err := parse(fs, env, args, "Usage: gh-workflow close --issue N --as done|dropped [flags]\n"+
		"       gh-workflow close --pr P --as OUTCOME --reason S [flags]\n\n"+
		"Issue mode applies the terminal transition as an ordered sequence: the native close\n"+
		"with its reason first, then the matching Workflow value. PR mode is the sole route\n"+
		"for intentionally closing an open Final unmerged: it records an immutable\n"+
		"disposition comment, closes the pull request, then converges the governing issue.\n"+
		"Both are idempotent; a partial failure is reported and rerunning converges.\n"); err != nil {
		return err
	}
	mode, err := cli.ParseOutputMode(*output)
	if err != nil {
		return cli.Usagef("%v", err)
	}
	// The two modes are mutually exclusive rather than combinable: they close different
	// objects under different vocabularies, and an invocation naming both has no meaning
	// this command may pick between.
	if *issue > 0 && *pull > 0 {
		return cli.Usagef("pass exactly one of --issue N or --pr P")
	}
	if *pull > 0 {
		return closePullRequest(ctx, env, tgt, mode, *pull, *as, *prReason)
	}
	if err := requireIssue(*issue); err != nil {
		return err
	}
	if *prReason != "" {
		return cli.Usagef("--reason records a pull request's disposition and has no meaning for --issue")
	}

	var workflow string
	switch strings.ToLower(*as) {
	case "done":
		workflow = "Done"
	case "dropped":
		workflow = "Dropped"
	default:
		return cli.Usagef("pass --as done or --as dropped")
	}
	reason, _ := terminalReason(workflow)
	move := transition{
		state:    stateClosed,
		reason:   reason,
		workflow: workflow,
		rerun:    fmt.Sprintf("close --issue %d --as %s", *issue, strings.ToLower(*as)),
	}

	schema, err := tgt.loadSchema(env)
	if err != nil {
		return err
	}
	if err := requireWorkflowValue(schema, workflow); err != nil {
		return err
	}
	return apply(ctx, env, tgt, mode, "close", *issue, move)
}

func runReopen(ctx context.Context, env *cli.Env, args []string) error {
	fs := flag.NewFlagSet("reopen", flag.ContinueOnError)
	tgt := addTargetFlags(fs, true)
	issue := fs.Int("issue", 0, "issue number to reopen")
	workflow := fs.String("workflow", "", "nonterminal Workflow value to restore")
	output := fs.String("output", string(cli.OutputHuman), "output format: human or json")
	if err := parse(fs, env, args, "Usage: gh-workflow reopen --issue N --workflow VALUE [flags]\n\n"+
		"Reopens the issue and restores a nonterminal Workflow value, in that order and\n"+
		"under the same protocol as close: idempotent steps, divergence reported, rerun to\n"+
		"converge. Which value the work returns to is your judgment, so it is required.\n"); err != nil {
		return err
	}
	mode, err := cli.ParseOutputMode(*output)
	if err != nil {
		return cli.Usagef("%v", err)
	}
	if err := requireIssue(*issue); err != nil {
		return err
	}
	if *workflow == "" {
		return cli.Usagef("pass --workflow with the nonterminal value to restore")
	}

	schema, err := tgt.loadSchema(env)
	if err != nil {
		return err
	}
	if err := requireWorkflowValue(schema, *workflow); err != nil {
		return err
	}
	if _, terminal := terminalReason(*workflow); terminal {
		return cli.Usagef("Workflow %q is a terminal value and pairs with a closed issue; "+
			"reopening restores a nonterminal value: %s",
			*workflow, strings.Join(nonterminalWorkflowValues(schema), ", "))
	}
	return apply(ctx, env, tgt, mode, "reopen", *issue, transition{
		state:    stateOpen,
		reason:   reasonReopened,
		workflow: *workflow,
		rerun:    fmt.Sprintf("reopen --issue %d --workflow %q", *issue, *workflow),
	})
}

// requireWorkflowValue checks a Workflow value against the baseline schema. close's own
// values are fixed by the vocabulary, but validating them anyway means a schema that no
// longer carries `Done` is caught before the sequence starts rather than halfway through.
func requireWorkflowValue(schema *orgschema.Schema, value string) error {
	field, ok := schema.Field(render.FieldWorkflow)
	if !ok {
		return fmt.Errorf("the baseline schema defines no %q field", render.FieldWorkflow)
	}
	return validateValue(field, value)
}

// The two ordered boundaries of the FR-021 terminal sequence, named once so the step
// record a paired command emits and the sequence itself cannot drift apart.
const (
	stepNativeState   = "native-state"
	stepWorkflowField = "workflow-field"
)

// convergeOutcome is what one terminal sequence did: whether it wrote anything, and the
// operator-facing sentence describing the state it left.
type convergeOutcome struct {
	Changed bool
	Message string
}

// apply runs the terminal sequence for the `close` and `reopen` subcommands and prints
// its confirmation.
//
// The rendering split is deliberate: converge owns the protocol and every message it can
// produce, and this wrapper owns only the streams and the repository resolution, so the
// 1.7 paired commands can run the identical sequence as one recorded step (FR-033's "the
// same operation converges the governing Issue through the existing `close --issue N --as
// done` semantics") without a second implementation drifting from this one.
func apply(ctx context.Context, env *cli.Env, tgt *target, mode cli.OutputMode,
	command string, number int, move transition,
) error {
	repo, err := tgt.resolve(env)
	if err != nil {
		return err
	}
	client, err := env.Client(ctx)
	if err != nil {
		return err
	}

	rec := newSteps(stepNativeState, stepWorkflowField)
	outcome, convergeErr := converge(ctx, client, repo, number, move, rec)

	// Human mode keeps the 1.6 confirmation text, which is the surface operators and the
	// skill already read; JSON mode is the DR-004 envelope, whose steps are what make a
	// partially applied terminal sequence machine-readable (ERR-014). The failure text is
	// not duplicated into the envelope message: cli.Run prints the error either way.
	if mode == cli.OutputJSON {
		envelope := cli.NewEnvelope(command, cli.Classify(convergeErr),
			cli.Target{Kind: cli.TargetIssue, Number: number, Repository: repo.String()})
		envelope.Steps = rec.list()
		if writeErr := cli.WriteEnvelope(envelope, mode, env); writeErr != nil {
			return writeErr
		}
		return convergeErr
	}
	if convergeErr != nil {
		return convergeErr
	}
	_, err = fmt.Fprintln(env.Stdout, outcome.Message)
	return err
}

// converge runs the ordered failure-safe sequence of spec FR-021, recording each boundary
// in rec when one is supplied.
//
// The order is fixed and the direction matters: the native state moves first, so a
// failure between the steps leaves an issue whose GitHub state is terminal and whose
// Workflow field is not — visible in every listing, and exactly what the divergence
// report names. The reverse order would leave a `Done` field on an open issue, which
// reads as a completed item and hides itself.
func converge(ctx context.Context, client *ghapi.Client, repo render.Repository,
	number int, move transition, rec *steps,
) (convergeOutcome, error) {
	before, err := render.FetchIssue(ctx, client, repo, number)
	if err != nil {
		return convergeOutcome{}, err
	}
	// Both the already-converged skip below and every later comparison decide on the
	// projection; an altered one could suppress a write GitHub's real values need, so it
	// is refused before anything is compared or written.
	if err := before.Undecidable(); err != nil {
		return convergeOutcome{}, fmt.Errorf("%s%w", repo, err)
	}
	if before.State == move.state && before.StateReason == move.reason &&
		before.Field(render.FieldWorkflow) == move.workflow {
		// A converged rerun is the normal end of the corrective-retry path, so it reports
		// success and writes nothing: repeating the calls would only add timeline noise
		// and consume the write budget GitHub meters.
		rec.skip(stepNativeState, "already "+nativeState(move.state, move.reason))
		rec.skip(stepWorkflowField, "Workflow is already "+move.workflow)
		return convergeOutcome{Message: fmt.Sprintf(
			"%s#%d is already %s with Workflow = %s; nothing to change.",
			repo, number, nativeState(move.state, move.reason), move.workflow)}, nil
	}

	// Resolving the field id first keeps a drifted schema from stranding the sequence
	// between its two steps: everything that can fail without mutating fails here.
	values, err := resolveFieldIDs(ctx, client, repo.Owner,
		[]assignment{{Name: render.FieldWorkflow, Value: move.workflow}})
	if err != nil {
		return convergeOutcome{}, err
	}

	// A closed issue cannot be reclassified in place. GitHub applies state_reason only when
	// the state itself changes, so PATCHing closed/not_planned to closed/completed answers
	// 200 and changes nothing — and writing the matching Workflow value on the strength of
	// that answer would manufacture the exact divergence this sequence exists to prevent,
	// permanently, since the pre-check would then compare against a reason no rerun can
	// reach. The reclassification is therefore expressed as the transition GitHub honors:
	// reopen, then close with the new reason. If the second step fails the issue is left
	// open, which the rerun converges from.
	//
	// reopenApplied records whether that first move was made, and it is the fact every failure
	// path below turns on: once the reopen lands, the issue is no longer where the operator
	// left it, so a message claiming nothing changed is false — and false in the direction
	// that matters, because it tells someone holding an open issue that there is nothing to
	// finish.
	reopenApplied := false
	if move.state == stateClosed && before.State == stateClosed && before.StateReason != move.reason {
		if _, err := client.SetIssueState(ctx, repo.Owner, repo.Name, number,
			stateOpen, reasonReopened); err != nil {
			return convergeOutcome{}, fmt.Errorf("%s#%d: reopening to reclassify the close reason from %s to %s failed, "+
				"so the issue is unchanged and nothing diverged: %w",
				repo, number, before.StateReason, move.reason, err)
		}
		reopenApplied = true
	}

	updated, err := client.SetIssueState(ctx, repo.Owner, repo.Name, number, move.state, move.reason)
	if err != nil {
		rec.fail(stepNativeState, "the native state change failed")
		if reopenApplied {
			return convergeOutcome{}, fmt.Errorf("%s#%d: the reclassifying reopen was applied but the close that follows "+
				"it failed, so the issue is now open and its Workflow field is untouched, still %s. "+
				"Rerun `gh-workflow %s` to converge; every step is idempotent: %w",
				repo, number, quotedOrUnset(before.Field(render.FieldWorkflow)), move.rerun, err)
		}
		return convergeOutcome{}, fmt.Errorf("%s#%d: the native state change failed, so the Workflow field was left "+
			"untouched and nothing diverged: %w", repo, number, err)
	}
	// The API's own answer is the oracle, not the 2xx. A dropped state_reason comes back as
	// a success carrying the old value, and the Workflow field must not be written against
	// a native state GitHub did not actually record. The reason is checked only for a
	// close: `reopened` is a byproduct of the transition, while a close reason is half of
	// the terminal pairing FR-021 keeps synchronized.
	if updated.State != move.state || (move.state == stateClosed && updated.StateReason != move.reason) {
		rec.fail(stepNativeState, "GitHub reports "+reportedState(updated))
		if reopenApplied {
			return convergeOutcome{}, fmt.Errorf("%s#%d: the reclassifying reopen was applied, so the issue has already "+
				"changed, but GitHub reports %s after the close that should have followed rather than "+
				"the requested %s; the Workflow field was left untouched, still %s. Rerun "+
				"`gh-workflow %s` to converge, or reclassify the issue in GitHub first",
				repo, number, reportedState(updated),
				nativeState(move.state, move.reason),
				quotedOrUnset(before.Field(render.FieldWorkflow)), move.rerun)
		}
		return convergeOutcome{}, fmt.Errorf("%s#%d: GitHub still reports %s after the state change rather than the "+
			"requested %s, so the Workflow field was left untouched and nothing diverged; "+
			"reclassify the issue in GitHub, then rerun `gh-workflow %s`",
			repo, number, reportedState(updated),
			nativeState(move.state, move.reason), move.rerun)
	}

	rec.complete(stepNativeState, "GitHub state "+nativeState(move.state, move.reason))

	if err := client.AddIssueFieldValues(ctx, repo.Owner, repo.Name, number, values); err != nil {
		rec.fail(stepWorkflowField, fmt.Sprintf("Workflow is still %s rather than %q",
			quotedOrUnset(before.Field(render.FieldWorkflow)), move.workflow))
		return convergeOutcome{Changed: true}, fmt.Errorf("%s#%d is now %s on GitHub but its Workflow field is still %s rather than %q.\n"+
			"The terminal pairing has diverged. Rerun `gh-workflow %s` to converge; both steps are "+
			"idempotent: %w",
			repo, number, nativeState(move.state, move.reason),
			quotedOrUnset(before.Field(render.FieldWorkflow)), move.workflow, move.rerun, err)
	}

	rec.complete(stepWorkflowField, "Workflow = "+move.workflow)

	return convergeOutcome{Changed: true, Message: fmt.Sprintf("%s#%d: GitHub state %s; Workflow = %s.",
		repo, number, nativeState(move.state, move.reason), move.workflow)}, nil
}

// nativeState renders the state and its reason the way GitHub names them, because that is
// the vocabulary the operator will see in the issue and in any follow-up API call.
func nativeState(state, reason string) string {
	if reason == "" {
		return state
	}
	return state + "/" + reason
}

// reportedState renders the native state GitHub returned from a write. Unlike every
// other state this file prints, it comes straight from the response rather than through
// render's ingestion, and it is composed into multi-line errors cli writes line by line:
// unbounded, a newline in it would forge an operator-visible line (#265).
func reportedState(issue *ghapi.Issue) string {
	return nativeState(safetext.Bound(issue.State, safetext.FragmentBytes),
		safetext.Bound(issue.StateReason, safetext.FragmentBytes))
}

func quotedOrUnset(value string) string {
	if value == "" {
		return "unset"
	}
	return fmt.Sprintf("%q", value)
}

// nonterminalWorkflowValues names what reopening may restore to. It is derived from the
// schema in file order rather than listed here, so a vocabulary change cannot leave the
// advice stale.
func nonterminalWorkflowValues(schema *orgschema.Schema) []string {
	field, ok := schema.Field(render.FieldWorkflow)
	if !ok {
		return nil
	}
	values := make([]string, 0, len(field.Values))
	for _, value := range field.Values {
		if _, terminal := terminalReason(value); !terminal {
			values = append(values, value)
		}
	}
	return values
}
