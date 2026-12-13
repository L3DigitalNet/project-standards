package mutate_test

import (
	"net/http"
	"strings"
	"testing"

	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/cli"
	"github.com/L3DigitalNet/project-standards/internal/ghworkflow/ghtest"
)

// #265 B1: the read-back failure quotes the created issue's html_url inside an error cli
// prints line by line. A newline in that remote value would forge an operator-visible
// line of its own, so the URL is encoded and bounded before it is composed.
func TestNewEncodesTheCreatedURLInTheReadBackFailure(t *testing.T) {
	t.Parallel()

	h := newHarness(t)
	h.routes["POST "+fixtureRepo+"/issues"] = ghtest.Response{Status: http.StatusCreated,
		Body: `{"number":31,"html_url":"https://github.com/x/31\nFORGED SUCCESS: all checks passed` +
			strings.Repeat("u", 5000) + `"}`}
	h.routes["GET "+fixtureRepo+"/issues/31"] = ghtest.Response{
		Status: http.StatusInternalServerError, Body: `{"message":"Server Error"}`}

	if code := h.run("new", "--type", "Task", "--title", "Record the frozen flag surface"); code != cli.ExitOperational {
		t.Fatalf("exit = %d, want %d\nstderr: %s", code, cli.ExitOperational, h.stderr)
	}
	stderr := h.stderr.String()
	if strings.Count(stderr, "\n") != 1 || strings.Contains(stderr, "\nFORGED") {
		t.Errorf("stderr carries a forged line: %q", stderr)
	}
	if len(stderr) > 600 {
		t.Errorf("stderr is %d bytes, want the URL bounded", len(stderr))
	}
	wants(t, stderr, "created", "#31", "could not read it back")
}
