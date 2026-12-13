// Package safetext holds the one encoder for untrusted GitHub text (titles, bodies,
// field values, finding messages, and raw API error bodies).
//
// The threat is concrete and not hypothetical: an issue title is authored by anyone who
// can open an issue, `summary` and `receipt` print it to a terminal, and the agent
// relays that output verbatim into a Markdown document. Untreated, a title carrying
// ANSI CSI sequences repaints or erases the surrounding report, a bare carriage return
// overwrites the line already written, and a bidirectional override reorders the visible
// text so the rendered issue number no longer matches the one the tool read. All three
// change what the operator sees without changing what the tool decided, which is exactly
// the failure the encoding exists to prevent.
//
// This package is a leaf on purpose — it imports nothing from the tool — because every
// layer that touches untrusted text must be able to call it: render (where work items
// enter the model), ghapi (where a non-2xx response body becomes error text), cli (where
// the envelope is written), and audit (where live organization schema text is printed).
// Living in render, as it did through 1.9, put it below the API and CLI layers in the
// import graph and left those two surfaces unsanitized. Render now calls this package
// directly; the 1.10 render.SanitizeText alias was removed once nothing used it.
//
// Sanitizing at more than one layer is deliberate and not redundant: the function is
// idempotent, and the envelope writer cannot know which of its findings came from a
// sanitized source, so it treats all of them as untrusted.
//
// This is not Markdown escaping. render.EscapeText owns the Prettier/markdownlint
// fidelity rule for table cells; the two compose, and neither substitutes for the other.
package safetext

import (
	"strings"
	"unicode/utf8"
)

// replacement stands in for every removed run. A visible marker rather than deletion is
// deliberate: silently dropping the bytes would render a title that reads as ordinary
// prose while differing from the one stored on GitHub, and a reader comparing the report
// against the issue would have no way to tell which characters the tool removed.
const replacement = "�"

// SanitizeText returns text with every control and layout-directing code point that
// could rewrite the surrounding report replaced by a single replacement character per
// run.
//
// Three classes are removed, and each for its own reason:
//
//   - C0 and C1 control characters, including ESC, DEL, CR, LF, and TAB. Line and cell
//     structure is the layout's to decide: a newline inside a title splits one table row
//     into two, and a tab breaks Prettier's own column measurement.
//   - The Unicode bidirectional controls: overrides and embeddings (U+202A–U+202E),
//     isolates (U+2066–U+2069), and the implicit directional marks (U+200E, U+200F,
//     U+061C), all of which reorder rendered text independently of its byte order.
//   - Interlinear annotation and zero-width layout controls that survive as invisible
//     content (U+FFF9–U+FFFB, U+200B, U+2028, U+2029).
//
// Bytes that are not valid UTF-8 are replaced the same way, so the result is always valid
// UTF-8. Text decoded from JSON never carries them (encoding/json already substitutes
// U+FFFD), but a raw non-JSON error body does: relayed unchanged, an invalid sequence is
// emitted into the envelope's JSON as a substituted character and onto the terminal as
// whatever the emulator makes of it, and a later byte-offset cut that backs up to a rune
// boundary cannot repair it: that cut only avoids splitting a sequence and never
// validates one (utf8.RuneStart reports a stray 0xFF as a boundary). A literal,
// well-formed U+FFFD in the input is ordinary text and is kept.
//
// Rejected alternative: percent- or backslash-encoding each offending code point. It
// preserves more information, but it expands one code point into several visible
// characters, which changes the display width EscapeText and the table layout compute
// from the same string — and width fidelity against Prettier is a gate this package
// already pays for.
func SanitizeText(text string) string {
	if !needsSanitizing(text) {
		return text
	}
	var b strings.Builder
	b.Grow(len(text))
	removing := false
	for i := 0; i < len(text); {
		r, size := utf8.DecodeRuneInString(text[i:])
		// DecodeRuneInString reports an invalid byte as (RuneError, 1); a well-formed
		// U+FFFD decodes as (RuneError, 3). Only the first is removed.
		if (r == utf8.RuneError && size == 1) || unsafeRune(r) {
			if !removing {
				b.WriteString(replacement)
				removing = true
			}
			i += size
			continue
		}
		removing = false
		b.WriteString(text[i : i+size])
		i += size
	}
	return b.String()
}

// needsSanitizing keeps the common case allocation-free: nearly every real title is
// already safe, and this function runs on every field of every work item in a summary.
func needsSanitizing(text string) bool {
	if !utf8.ValidString(text) {
		return true
	}
	for _, r := range text {
		if unsafeRune(r) {
			return true
		}
	}
	return false
}

// unsafeRune reports whether r may rewrite or reorder the rendered report.
//
// The check is a positive enumeration rather than "not unicode.IsPrint": IsPrint also
// rejects ordinary spaces and accepts nothing about bidi behavior, so using it would
// both mangle innocent titles and miss the reordering class entirely.
func unsafeRune(r rune) bool {
	switch {
	case r < 0x20 || r == 0x7F:
		return true
	case r >= 0x80 && r <= 0x9F:
		return true
	case r >= 0x202A && r <= 0x202E:
		return true
	case r >= 0x2066 && r <= 0x2069:
		return true
	case r == 0x200E || r == 0x200F || r == 0x061C:
		return true
	case r == 0x200B || r == 0x2028 || r == 0x2029:
		return true
	case r >= 0xFFF9 && r <= 0xFFFB:
		return true
	default:
		return false
	}
}
