package relation

import "strings"

// The two line prefixes of the canonical FR-034 disposition record. The single space after
// each colon is part of the canonical form: it is what `close --pr` writes.
const (
	dispositionPrefix = "Final-Disposition: "
	reasonPrefix      = "Reason: "
)

// DispositionRecord is one canonical `Final-Disposition:` record read from a comment.
type DispositionRecord struct {
	// Value is the recorded token exactly as written. It is NOT validated against the
	// accepted outcomes here: a canonically shaped record with an unknown value is still a
	// record — malformed evidence the gate must report and `close --pr` must refuse — and
	// treating it as absent would let a second, contradicting record be written beside it.
	Value  string
	Reason string
}

// ParseDispositionRecord returns the canonical disposition record a comment body carries,
// and false when the body carries none.
//
// This is the one parser both ends use: the read path (relation's Post-merge predicate,
// which `check` and `receipt` evaluate) and the write path (`close --pr`'s
// recordedDispositions in internal/ghworkflow/mutate). Through payload 1.10 each had its
// own — a column-0 regexp matching the marker on any line, and a whitespace-trimming line
// scan — so an indented marker counted for `close --pr` but not for `check`, and either
// could take a trusted author's quoted example or a mid-comment mention for the record
// itself (#264). A second parser anywhere reopens that divergence.
//
// The canonical shape is FR-034's: the comment's FIRST line is exactly
// `Final-Disposition: VALUE` and its SECOND line is exactly `Reason: S`, with VALUE and S
// nonempty and VALUE carrying no surrounding whitespace. Anything else is ordinary
// discussion, never a partial record:
//
//   - a marker on any later line (prose, a quoted example) is not in record position;
//   - a marker inside fenced code cannot be on the first line, because the fence is;
//   - an indented marker is not exact, so neither path counts it;
//   - a marker without the `Reason:` line is not the shape `close --pr` writes.
//
// Only line endings are normalized (CRLF to LF): GitHub may store a comment edited in a
// browser with CRLF, and that changes no character the operator wrote.
func ParseDispositionRecord(body string) (DispositionRecord, bool) {
	lines := strings.SplitN(strings.ReplaceAll(body, "\r\n", "\n"), "\n", 3)
	if len(lines) < 2 {
		return DispositionRecord{}, false
	}
	value, ok := strings.CutPrefix(lines[0], dispositionPrefix)
	if !ok || value == "" || value != strings.TrimSpace(value) {
		return DispositionRecord{}, false
	}
	reason, ok := strings.CutPrefix(lines[1], reasonPrefix)
	if !ok || strings.TrimSpace(reason) == "" {
		return DispositionRecord{}, false
	}
	return DispositionRecord{Value: value, Reason: strings.TrimSpace(reason)}, true
}

// FormatDispositionRecord renders the canonical record body `close --pr` writes. It is
// the inverse ParseDispositionRecord accepts, kept beside it so the writer cannot produce
// a shape the reader rejects.
func FormatDispositionRecord(value, reason string) string {
	return dispositionPrefix + value + "\n" + reasonPrefix + reason + "\n"
}

// dispositionNativeState is the native Issue state each disposition converges to:
// `dropped` runs the paired terminal transition (closed), every other outcome leaves or
// returns the Issue open. Cross-file contract: mutate/closepr.go convergeDisposition
// performs exactly these transitions; the read predicate must expect what the writer does.
func dispositionNativeState(value string) string {
	if value == DispositionDropped {
		return "closed"
	}
	return "open"
}
