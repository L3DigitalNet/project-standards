package safetext

import (
	"strings"
	"unicode/utf8"
)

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
	// StepBytes bounds one envelope step message. The landing-proof step is the largest
	// legitimate one, and its command is held to ProofCommandBytes, well inside this.
	StepBytes = 8192
	// ProofCommandBytes bounds the landing-proof command after shell quoting. Paths stop
	// being listed once the next one would overrun it, so the step budget can never cut
	// inside the command or drop the notice that counts the unlisted paths: quoting can
	// expand a path up to four times (each `'` becomes four bytes), so a count cap alone
	// does not bound the command.
	ProofCommandBytes = 4096
	// ErrorLineBytes bounds the whole error text cli writes to stderr. Every remote
	// fragment is bounded where it is composed; this is the backstop for the class, so a
	// fragment some site forgot — a decoder error quoting a bad value, a transport error
	// quoting a URL — still cannot flood the terminal.
	ErrorLineBytes = 4096
)

// Output count caps. These bound how many items of a remote list are relayed; the count
// of the rest is always reported, so a cap never hides that more exist.
const (
	// RelayedErrors caps how many GraphQL error messages one failure relays.
	RelayedErrors = 5
	// ListedPaths caps how many changed paths the landing-proof command names, before
	// ProofCommandBytes is consulted.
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
	return Truncate(SanitizeText(text), budget)
}

// Truncate cuts text, which the caller has already sanitized, to at most budget bytes
// plus the ellipsis, on a rune boundary. It exists apart from Bound for the one caller
// that must keep newlines: cli's stderr writer sanitizes line by line, then bounds the
// whole text.
func Truncate(text string, budget int) string {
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

// Printable reports whether text can be printed as exactly itself: it survives
// SanitizeText unchanged — no control or layout-directing code point and no invalid
// UTF-8 — and carries no U+FFFD. Callers that must not alter a value they print (a path
// inside a suggested shell command, where a replaced byte would name a different file)
// refuse it instead of printing a sanitized copy.
//
// U+FFFD is refused even though it is valid text, because a value that reached the tool
// through encoding/json carries it wherever GitHub sent invalid UTF-8: the decoded name
// is then not the real one, and printing it as evidence would point at a different path.
func Printable(text string) bool {
	return !needsSanitizing(text) && !strings.ContainsRune(text, utf8.RuneError)
}
