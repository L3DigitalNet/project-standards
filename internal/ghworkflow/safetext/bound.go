package safetext

import "unicode/utf8"

// Output budgets for remote-supplied text, in one place so every relay site states which
// budget it spends and a reviewer can check the whole surface against one table (#265).
// Byte budgets count the text before the 3-byte ellipsis Bound appends on a cut, so a
// bounded value is at most budget+3 bytes.
//
// Budgets are sized so legitimate GitHub values never reach them — a cut is evidence of a
// hostile or broken response, not routine truncation — while one value can still not
// flood a terminal, a log, or an agent's context:
const (
	// MessageBytes bounds one relayed remote message: a REST error `message` or raw
	// non-JSON body, one GraphQL error, or the reason of a `merged: false` merge answer.
	MessageBytes = 200
	// FragmentBytes bounds one remote value interpolated into a tool-authored sentence:
	// an html_url, a native state or state reason, a rejected login, a request or
	// pagination URL, a branch name, or a changed path in the landing-proof command.
	FragmentBytes = 200
	// FieldBytes bounds one remote value displayed as its own field: an issue or PR
	// title, an Issue Type name, an Issue Field name or value, an audited option. GitHub
	// caps titles at 256 characters, which is at most 1024 bytes of UTF-8.
	FieldBytes = 1024
	// FindingBytes bounds one envelope finding message or remediation, tool-authored
	// prefix included. A finding may quote pull-request text (a malformed governing
	// declaration), which nothing upstream of the envelope bounds.
	FindingBytes = 2048
	// StepBytes bounds one envelope step message. The landing-proof command is the
	// largest legitimate step: ListedPaths paths of at most FragmentBytes each, quoted,
	// plus its fixed text.
	StepBytes = 8192

	// RelayedErrors caps how many GraphQL error messages one failure relays; the count
	// of the rest is reported instead.
	RelayedErrors = 5
	// ListedPaths caps how many changed paths the landing-proof command names; the
	// count of the rest is reported instead.
	ListedPaths = 20
)

// ellipsis marks a cut. It is part of the bounded value's budget arithmetic above.
const ellipsis = "…"

// Bound returns text sanitized and cut to at most budget bytes plus the ellipsis.
//
// It is the one encode-and-bound step for every remote fragment the tool relays: the
// result is valid UTF-8, carries no control or layout-directing code point — newlines
// included, so a fragment composed into a tool-authored multi-line error cannot forge a
// line of its own — and is short enough to print. Callers keep the original value for
// every comparison, identity check, and write; Bound is for display only.
//
// Sanitizing comes first, and the order is load-bearing: the cut backs up to a rune
// boundary, which only avoids splitting a sequence and cannot repair one that was
// already invalid, and sanitizing can lengthen text (one invalid byte becomes a 3-byte
// marker), so measuring before it would under-count.
func Bound(text string, budget int) string {
	text = SanitizeText(text)
	if len(text) <= budget {
		return text
	}
	// Cutting at a fixed byte offset can land inside a multi-byte rune, and the half rune
	// prints as U+FFFD: the operator reads corruption where the tool meant to show a
	// truncated value. Back up to a rune boundary first.
	cut := budget
	for cut > 0 && !utf8.RuneStart(text[cut]) {
		cut--
	}
	return text[:cut] + ellipsis
}

// Printable reports whether text survives SanitizeText unchanged — no control or
// layout-directing code point and no invalid UTF-8. Callers that must not alter a value
// they print (a path inside a suggested shell command, where a replaced byte would name
// a different file) refuse it instead of printing a sanitized copy.
func Printable(text string) bool { return !needsSanitizing(text) }
