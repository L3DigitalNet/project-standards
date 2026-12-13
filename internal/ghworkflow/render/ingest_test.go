package render_test

import (
	"encoding/json"
	"errors"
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

// decodeIssue builds a ghapi.Issue the way the client does, from JSON.
func decodeIssue(t *testing.T, fields map[string]any) ghapi.Issue {
	t.Helper()
	raw, err := json.Marshal(fields)
	if err != nil {
		t.Fatalf("json.Marshal() error = %v", err)
	}
	var issue ghapi.Issue
	if err := json.Unmarshal(raw, &issue); err != nil {
		t.Fatalf("json.Unmarshal() error = %v", err)
	}
	return issue
}

func singleSelect(name, value string) map[string]any {
	return map[string]any{"issue_field_name": name, "data_type": "single_select", "value": value,
		"single_select_option": map[string]string{"name": value}}
}

// TX2: the model is a display projection and the encoding is many-to-one, so a decision
// on an altered value could treat two different remote values as equal. Ingestion
// records every altered decision-relevant value, and Undecidable refuses the item.
func TestIngestionMarksAnItemUndecidableWhenTheEncodingAltersAValue(t *testing.T) {
	t.Parallel()

	long := strings.Repeat("n", 1024)
	cases := []struct {
		name   string
		fields map[string]any
		want   string
	}{
		{"type differing only by a control character", map[string]any{
			"number": 1, "state": "open", "type": map[string]string{"name": "Bu\x07g"}}, "the Issue Type"},
		{"Workflow value whose encoding contains U+FFFD", map[string]any{
			"number": 1, "state": "open",
			"issue_field_values": []any{singleSelect("Workflow", "Re\x07ady")}}, "the value of Issue Field \"Workflow\""},
		{"native state", map[string]any{"number": 1, "state": "closed\n"}, "the native state"},
		// Two distinct names sharing their first 1024 bytes cut to one key; the second must
		// not silently replace the first.
		{"two long field names sharing a 1024-byte prefix", map[string]any{
			"number": 1, "state": "open", "issue_field_values": []any{
				singleSelect(long+"-first", "A"), singleSelect(long+"-second", "B")}},
			"two different fields encode to it"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			item := render.IssueItem(decodeIssue(t, tc.fields))
			err := item.Undecidable()
			if err == nil {
				t.Fatalf("Undecidable() = nil, want a refusal naming %q", tc.want)
			}
			if !strings.Contains(err.Error(), tc.want) {
				t.Errorf("Undecidable() = %q, want it to name %q", err, tc.want)
			}
			var op interface{ Operational() bool }
			if !errors.As(err, &op) || !op.Operational() {
				t.Errorf("Undecidable() = %T, want an operational error", err)
			}
		})
	}
}

// A genuine item — including a literal U+FFFD, which the encoding keeps — is not
// altered, so ordinary decisions are made on GitHub's own values exactly as before.
func TestIngestionLeavesAnOrdinaryItemDecidable(t *testing.T) {
	t.Parallel()

	item := render.IssueItem(decodeIssue(t, map[string]any{
		"number": 1, "state": "closed", "state_reason": "completed",
		"type":               map[string]string{"name": "Bug"},
		"issue_field_values": []any{singleSelect("Workflow", "Done"), singleSelect("Notes", "a\ufffdb")},
	}))
	if err := item.Undecidable(); err != nil {
		t.Errorf("Undecidable() = %v, want nil for an unaltered item", err)
	}
	if item.Field("Notes") != "a\ufffdb" || item.Field("Workflow") != "Done" {
		t.Errorf("fields = %v, want the original values", item.Fields)
	}
}
