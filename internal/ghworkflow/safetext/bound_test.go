package safetext_test

import (
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
)

func TestBound(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name, in string
		budget   int
		want     string
	}{
		{"short text is only sanitized", "open", safetext.FragmentBytes, "open"},
		// #265 B1: a remote fragment composed into a multi-line error must not be able to
		// forge a line, so the newline is encoded like every other control.
		{"newline is encoded", "https://x.test/31\nFORGED SUCCESS", safetext.FragmentBytes,
			"https://x.test/31\ufffdFORGED SUCCESS"},
		{"cut at the budget", strings.Repeat("a", 50), 10, strings.Repeat("a", 10) + "…"},
		{"cut backs up to a rune boundary", "aaaaaaaaa€€", 10, "aaaaaaaaa…"},
		// One invalid byte becomes a 3-byte marker, so measuring before sanitizing would
		// let the result overrun the budget.
		{"sanitize before measuring", strings.Repeat("\xff.", 6), 10, "\ufffd.\ufffd.…"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := safetext.Bound(tc.in, tc.budget)
			if got != tc.want {
				t.Errorf("Bound(%q, %d) = %q, want %q", tc.in, tc.budget, got, tc.want)
			}
			if len(got) > tc.budget+len("…") || !utf8.ValidString(got) {
				t.Errorf("Bound(%q, %d) = %q: over budget or not valid UTF-8", tc.in, tc.budget, got)
			}
		})
	}
}

func TestPrintable(t *testing.T) {
	t.Parallel()

	for in, want := range map[string]bool{
		"docs/release notes.md": true,
		"it's -x.md":            true,
		"a\nb":                  false,
		"a\x1b[2J":              false,
		"a\u202eb":              false,
		"bad \xff":              false,
	} {
		if got := safetext.Printable(in); got != want {
			t.Errorf("Printable(%q) = %v, want %v", in, got, want)
		}
	}
}
