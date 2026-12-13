package safetext_test

import (
	"testing"
	"unicode/utf8"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/safetext"
)

func TestSanitizeText(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name, in, want string
	}{
		{"safe text is unchanged", "Fix the café table", "Fix the café table"},
		{"ESC of an ANSI sequence is replaced", "a\x1b[2Jb", "a�[2Jb"},
		{"bidi override", "a\u202eb", "a\ufffdb"},
		// The implicit directional marks reorder neutral characters around them just as
		// the overrides do (TX5); they were missing from the enumeration through 1.10.
		{"left-to-right mark", "a\u200eb", "a\ufffdb"},
		{"right-to-left mark", "a\u200fb", "a\ufffdb"},
		{"arabic letter mark", "a\u061cb", "a\ufffdb"},
		// #265: a raw non-JSON error body is the one source that can carry these, and
		// before 1.11 they passed through because no enumerated rune was present.
		{"invalid UTF-8 byte", "bad \xff body", "bad � body"},
		{"run of invalid bytes collapses", "bad \xff\xfe\xfd body", "bad � body"},
		{"truncated multi-byte sequence", "cut \xe2\x82", "cut �"},
		{"invalid byte adjoining a control joins its run", "a\xff\x1bb", "a�b"},
		// A well-formed U+FFFD decodes to the same rune as an invalid byte; it is text,
		// not damage, and must survive. Alone it cannot tell preservation from
		// replacement (both print one U+FFFD), so the second case puts it next to an
		// invalid byte: kept, it stays a separate rune before the marker; treated as
		// unsafe, it would merge into the marker's run and leave one.
		{"literal replacement character is kept", "a\ufffdb", "a\ufffdb"},
		{"literal replacement character is not merged into a run", "a\ufffd\xffb", "a\ufffd\ufffdb"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := safetext.SanitizeText(tc.in)
			if got != tc.want {
				t.Errorf("SanitizeText(%q) = %q, want %q", tc.in, got, tc.want)
			}
			if !utf8.ValidString(got) {
				t.Errorf("SanitizeText(%q) = %q, which is not valid UTF-8", tc.in, got)
			}
			if again := safetext.SanitizeText(got); again != got {
				t.Errorf("SanitizeText is not idempotent: %q then %q", got, again)
			}
		})
	}
}
