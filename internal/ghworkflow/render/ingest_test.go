package render_test

import (
	"encoding/json"
	"strings"
	"testing"
	"time"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghapi"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/render"
)

// #265 B2: every display string GitHub supplies is encoded and bounded where it enters the
// model — not only the title — so the human receipt and the JSON document agree and
// neither carries the payload. The fixture is decoded from JSON, the shape GitHub sends.
func TestIssueIngestionEncodesEveryRemoteDisplayString(t *testing.T) {
	t.Parallel()

	const hostile = "\x1b[2J\nFORGED"
	raw, err := json.Marshal(map[string]any{
		"number": 12, "title": "Title" + hostile + strings.Repeat("t", 5000),
		"html_url":     "https://github.test/12" + hostile + strings.Repeat("u", 5000),
		"state":        "closed" + hostile,
		"state_reason": "completed" + hostile,
		"type":         map[string]string{"name": "Task" + hostile},
	})
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	var issue ghapi.Issue
	if err := json.Unmarshal(raw, &issue); err != nil {
		t.Fatalf("json.Unmarshal() error = %v", err)
	}
	item := render.IssueItem(issue)

	for name, value := range map[string]string{
		"title": item.Title, "url": item.URL, "state": item.State,
		"state reason": item.StateReason, "type": item.Type,
	} {
		if strings.ContainsAny(value, "\x1b\n") {
			t.Errorf("%s = %q, want it encoded", name, value)
		}
		if len(value) > 1024+len("…") {
			t.Errorf("%s is %d bytes, want it bounded", name, len(value))
		}
	}
	// The state was not a genuine one, and encoding must not make it read as one.
	if item.State == "closed" {
		t.Error("an encoded hostile state compares equal to \"closed\"")
	}

	receipt := render.Receipt(item)
	if strings.Contains(receipt, "\x1b") || strings.Contains(receipt, "\nFORGED") {
		t.Errorf("receipt carries the payload: %q", receipt)
	}
}

// #265 B2: a receipt or summary document is marshaled directly rather than through
// cli.WriteEnvelope, so its embedded envelope needs the envelope's boundary applied by
// the document constructor itself.
func TestCompositeDocumentsEncodeTheirEnvelope(t *testing.T) {
	t.Parallel()

	target := cli.Target{Kind: cli.TargetIssue, Number: 12, Repository: "L3DigitalNet/example",
		URL: "https://github.test/12\x1b[2J"}
	envelope := cli.NewEnvelope("summary", cli.ResultClear, target)
	envelope.Findings = []cli.Finding{{Code: "GHW-X", Message: "quoted \x1b[2J" + strings.Repeat("f", 5000)}}
	envelope.Steps = []cli.Step{{Name: "s", Status: cli.StepFailed, Message: "step \x1b[2J"}}

	documents := map[string]any{
		"receipt": render.NewCreationReceipt("new", target, render.WorkItem{Kind: render.KindIssue, Number: 12}),
		"summary": render.NewSummaryDocument(envelope, render.NewSnapshot(target.Repository, time.Time{}, nil, nil)),
	}
	for name, doc := range documents {
		encoded, err := cli.MarshalJSON(doc)
		if err != nil {
			t.Fatalf("%s: MarshalJSON() error = %v", name, err)
		}
		if strings.Contains(string(encoded), `\u001b`) {
			t.Errorf("%s JSON carries an escape sequence:\n%s", name, encoded)
		}
		if len(encoded) > 4096 {
			t.Errorf("%s JSON is %d bytes, want the finding bounded", name, len(encoded))
		}
	}
}
