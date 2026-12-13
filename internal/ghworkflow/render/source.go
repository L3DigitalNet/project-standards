package render

import (
	"context"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/relation"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/topology"
)

// Fetch reads one repository's open work.
//
// Every call is a GET through the injected transport, so the three rendering surfaces
// cannot mutate anything and the whole suite runs offline against a fake. The read is
// timestamped once, up front: the snapshot describes a moment, and deriving "overdue"
// from a clock that moved during the read would make the summary disagree with its own
// header.
//
// The live reads are returned beside the snapshot rather than discarded. The summary then
// loads one topology per pull request, and every one of those loads needs the same
// open-PR list (for the one-open-Final rule) and the same commits' check runs (for the
// Merge gate's required-check predicate) that this function has already read; re-reading
// them per pull request is the repeated shared read NFR-008 forbids.
//
// The returned Prefetched is valid only for this repository and this moment: handing it to
// a load against another repository would answer cardinality and CI questions from the
// wrong corpus.
func Fetch(ctx context.Context, client *ghapi.Client, repo Repository) (*Snapshot, *topology.Prefetched, error) {
	readAt := time.Now().UTC()

	pre := topology.NewPrefetched()

	rawIssues, err := client.ListOpenIssues(ctx, repo.Owner, repo.Name)
	if err != nil {
		return nil, nil, err
	}
	// The open-issue list is the same corpus every governed pull request's topology load
	// then asks for one issue at a time, so it is handed over rather than dropped after the
	// projection below (NFR-008). Only the open ones are indexed; a Final governed by a
	// closed issue still costs its own read, which is what keeps it resolvable.
	pre.SeedOpenIssues(rawIssues)
	issues := make([]WorkItem, 0, len(rawIssues))
	for _, issue := range rawIssues {
		issues = append(issues, issueItem(issue))
	}

	rawPulls, err := client.ListOpenPullRequests(ctx, repo.Owner, repo.Name)
	if err != nil {
		return nil, nil, err
	}
	pre.SeedOpenPullRequests(rawPulls)
	pulls := make([]WorkItem, 0, len(rawPulls))
	for _, pull := range rawPulls {
		item, err := pullItem(ctx, client, repo, pull, pre)
		if err != nil {
			return nil, nil, err
		}
		pulls = append(pulls, item)
	}

	return NewSnapshot(repo.String(), readAt, issues, pulls), pre, nil
}

// FetchIssue reads one issue for a receipt.
func FetchIssue(ctx context.Context, client *ghapi.Client, repo Repository, number int) (WorkItem, error) {
	issue, err := client.GetIssue(ctx, repo.Owner, repo.Name, number)
	if err != nil {
		return WorkItem{}, err
	}
	return issueItem(*issue), nil
}

// PullRequestItem projects an already-read pull request onto the render model.
//
// It is exported so a caller that has just loaded a topology can render the same pull
// request without reading it again: `receipt --pr` holds gate.PR and hands it straight
// here, and the check runs its CI column needs are served from the same pre the Merge
// gate already filled.
func PullRequestItem(ctx context.Context, client *ghapi.Client, repo Repository,
	pull ghapi.PullRequest, pre *topology.Prefetched,
) (WorkItem, error) {
	return pullItem(ctx, client, repo, pull, pre)
}

// IssueItem projects an already-read issue onto the render model.
//
// Exported for `check --issue`, which must read the raw issue itself to tell an issue from
// a pull request (the projection drops the `pull_request` member), and would otherwise read
// the identical object a second time through FetchIssue (NFR-008, E4#5).
func IssueItem(issue ghapi.Issue) WorkItem { return issueItem(issue) }

// issueItem projects one API issue onto the render model.
//
// Every display string that originates with GitHub — title, Issue Type name, each Issue
// Field name and value, the html_url, and the native state and reason — is passed
// through safetext.Bound here, at the single point where remote text enters the model.
// Sanitizing on ingestion rather than in each renderer is what makes the human receipt
// and the JSON document carry identical bytes; see safetext for what the encoding
// removes and the budget each value spends.
//
// The model is a display projection, and the encoding is many-to-one: `A` ESC `B` and
// a literal `A` U+FFFD `B` both become `A` U+FFFD `B`, and two long values sharing a
// prefix cut to the same text. Commands also decide on this model (check's readiness,
// converge's write suppression), so a decision on an altered value could treat two
// different remote values as equal. issueItem therefore records in Altered every
// decision-relevant value — state, state reason, Issue Type, each field name and value —
// that the encoding changed, and every decision site refuses an item with any
// (WorkItem.Undecidable). A genuine value is never altered, so ordinary behavior is the
// original values' behavior exactly. Title and URL are display-only and not recorded.
func issueItem(issue ghapi.Issue) WorkItem {
	var altered []string
	decided := func(label, value string, budget int) string {
		shown := safetext.Bound(value, budget)
		if shown != value {
			altered = append(altered, label)
		}
		return shown
	}
	item := WorkItem{
		Kind:                  KindIssue,
		Number:                issue.Number,
		Title:                 safetext.Bound(issue.Title, safetext.FieldBytes),
		URL:                   safetext.Bound(issue.HTMLURL, safetext.FragmentBytes),
		State:                 decided("the native state", issue.State, safetext.FragmentBytes),
		StateReason:           decided("the state reason", issue.StateReason, safetext.FragmentBytes),
		HasAcceptanceCriteria: hasAcceptanceCriteria(issue.Body),
	}
	if issue.Type != nil {
		item.Type = decided("the Issue Type", issue.Type.Name, safetext.FieldBytes)
	}
	// rawName remembers which remote name produced each key, so two distinct names that
	// encode to the same key are caught rather than the second silently replacing the
	// first: a decision would otherwise read one field's value under another's name.
	rawName := map[string]string{}
	for _, value := range issue.FieldValues {
		display := value.Display()
		if value.Name == "" || display == "" {
			continue
		}
		if item.Fields == nil {
			item.Fields = map[string]string{}
		}
		key := safetext.Bound(value.Name, safetext.FieldBytes)
		// The label names the field at the fragment budget: an error listing several
		// 1 KB keys would otherwise be dominated by them.
		named := safetext.Truncate(key, safetext.FragmentBytes)
		label := fmt.Sprintf("the Issue Field name %q", named)
		if key != value.Name {
			altered = append(altered, label)
		}
		if previous, seen := rawName[key]; seen && previous != value.Name {
			altered = append(altered, label+" (two different fields encode to it)")
			continue
		}
		rawName[key] = value.Name
		item.Fields[key] = decided(fmt.Sprintf("the value of Issue Field %q", named), display, safetext.FieldBytes)
	}
	item.Altered = altered
	return item
}

func pullItem(ctx context.Context, client *ghapi.Client, repo Repository, pull ghapi.PullRequest,
	pre *topology.Prefetched,
) (WorkItem, error) {
	// Routed through topology rather than straight to the client so the check runs this
	// verdict consumes are retained for the Merge-evidence load that follows it in a
	// summary. With a nil pre it is ghapi.Client.CIState verbatim.
	ci, err := topology.CIState(ctx, client, repo.Owner, repo.Name, pull.Head.SHA, pre)
	if err != nil {
		return WorkItem{}, err
	}
	// relation.ParseBody is the only authority on the governing relationship (D15).
	// Payload 1.6 read GitHub's own `Closes #N` syntax here instead; that heuristic is
	// gone, so a PR whose body carries a closing keyword but no `## Governing work`
	// declaration now reads as declaring nothing — which is what it does.
	decl, _ := relation.ParseBody(pull.Body)
	item := WorkItem{
		Kind:   KindPullRequest,
		Number: pull.Number,
		Title:  safetext.Bound(pull.Title, safetext.FieldBytes),
		URL:    safetext.Bound(pull.HTMLURL, safetext.FragmentBytes),
		State:  safetext.Bound(pull.State, safetext.FragmentBytes),
		Draft:  pull.Draft,
		Merged: pull.IsMerged(),
		CI:     ci,
	}
	item.Relationship = relationshipName(decl.Relationship)
	if decl.Relationship.Governed() {
		item.GoverningIssue = decl.IssueNumber
	}
	return item, nil
}

// relationshipName renders a parsed relationship in the spelling the declaration itself
// uses, which is the spelling every reference document and operator message uses. The
// engine's own constants are lowercase because they are identifiers, not display text;
// printing them raw would put `final: #12` in a receipt whose remediation says to write
// `Final: #N`.
func relationshipName(r relation.Relationship) string {
	switch r {
	case relation.RelationshipFinal:
		return "Final"
	case relation.RelationshipSupporting:
		return "Supporting"
	case relation.RelationshipStandalone:
		return "Standalone"
	default:
		return ""
	}
}

var acceptanceHeading = regexp.MustCompile(`(?im)^#{1,6}[ \t]+acceptance criteria[ \t]*$`)

// hasAcceptanceCriteria reports whether the body carries a populated acceptance-criteria
// section. An empty heading does not count: the gap the layouts report is the absence of
// criteria, and a heading with nothing under it is exactly that.
func hasAcceptanceCriteria(body string) bool {
	location := acceptanceHeading.FindStringIndex(body)
	if location == nil {
		return false
	}
	for _, line := range strings.Split(body[location[1]:], "\n") {
		trimmed := strings.TrimSpace(line)
		switch {
		case trimmed == "":
			continue
		case strings.HasPrefix(trimmed, "#"):
			return false
		default:
			return true
		}
	}
	return false
}
