package admission

// Which commits reached the governed branch through a merge (issue #275).
//
// `pr-standard.md` says a topic branch is ungoverned while it is open and that its
// commits are admitted "when they land on a governed branch, not when they are written";
// `merge --pr N --method merge` writes `Workflow-Admission: PR #N` into the merge commit
// it creates, not into the topic commits that merge brings in. Classifying every commit
// in `floor..branch` on its own trailer therefore reported each topic commit of a
// correctly landed merge as GHW-ADMISSION-MISSING. This file computes the missing piece
// of evidence: for every commit in the range, which mainline commit landed it.
//
// The mainline is the branch tip's first-parent chain inside the range. Every commit in
// the range is either on it, or was introduced by exactly one mainline merge — the
// oldest mainline commit that has it as an ancestor, necessarily through a non-first
// parent. That partition is what lets one merge vouch for a bounded, unambiguous set of
// commits, including the whole of a nested topic branch that itself contains merges.
//
// Only the partition lives here; whether a lander actually vouches is decided in
// command.go (applyLandings), after its `PR #N` trailer has been verified online, so this
// file never needs to know what admits anything.
//
// Rejected: `git log --first-parent`. It would classify the same mainline but drop the
// introduced commits from the report entirely, so a merge with no trailer — which admits
// nothing — would silently hide every commit it brought in instead of leaving them
// reported. Reading the whole range and attributing each commit keeps fail-closed intact.

import "fmt"

// landers returns, for each commit that is NOT on the mainline, the SHA of the mainline
// merge that introduced it (mainline commits are absent from the map), and the mainline
// itself oldest first — the order in which a pull-request number is first claimed.
//
// The graph is built from the range alone: a parent outside the range is an ancestor of
// the floor (or of nothing fetched, in a shallow clone) and is treated as absent, which
// is exactly what "outside the range" means for attribution.
func landers(commits []Commit) (map[string]string, []string, error) {
	inRange := make(map[string]Commit, len(commits))
	for _, commit := range commits {
		inRange[commit.SHA] = commit
	}

	// The tip is the one commit in the range that no other in-range commit names as a
	// parent. Every other commit C is reachable from the tip along a path whose every
	// node is in the range (a node reachable from the floor would make C reachable from
	// it too), so C's child on that path is in the range and C is someone's parent.
	// Finding it from the graph rather than from the log's first record avoids trusting
	// git's date ordering, which clock skew between authors can perturb.
	isParent := make(map[string]bool, len(commits))
	for _, commit := range commits {
		for _, parent := range commit.Parents {
			isParent[parent] = true
		}
	}
	tip := ""
	for _, commit := range commits {
		if isParent[commit.SHA] {
			continue
		}
		if tip != "" {
			// Unreachable for a `floor..branch` range. Refusing rather than guessing a
			// mainline keeps a malformed history from producing an attribution that
			// could admit commits no merge actually landed.
			return nil, nil, fmt.Errorf("the range has more than one tip (%s and %s); cannot determine the mainline",
				shortSHA(tip), shortSHA(commit.SHA))
		}
		tip = commit.SHA
	}
	if tip == "" {
		return map[string]string{}, nil, nil
	}

	// The parent lists were validated by the reader (hex ids, no self-parent, no repeat)
	// and come from content-addressed objects, so the graph is acyclic; onMainline is a
	// second guard so a malformed graph from any other caller ends the walk instead of
	// looping forever.
	mainline := make([]Commit, 0, len(commits))
	onMainline := make(map[string]bool, len(commits))
	for sha := tip; ; {
		commit, ok := inRange[sha]
		if !ok || onMainline[sha] {
			break
		}
		onMainline[sha] = true
		mainline = append(mainline, commit)
		if len(commit.Parents) == 0 {
			break
		}
		sha = commit.Parents[0]
	}

	// Oldest mainline commit first. ORDERING CONTRACT: by the time merge m_k is
	// processed, every in-range ancestor of its first parent has already been claimed
	// (by m_k's older mainline predecessors), so the walk from m_k's other parents
	// stops at claimed commits and claims exactly `m_k^1..m_k` minus m_k itself.
	// Processing newest-first would let a later merge claim commits an earlier merge
	// introduced, and vouch for them under the wrong pull request.
	claimed := make(map[string]bool, len(commits))
	landedBy := make(map[string]string)
	oldestFirst := make([]string, 0, len(mainline))
	for i := len(mainline) - 1; i >= 0; i-- {
		merge := mainline[i]
		oldestFirst = append(oldestFirst, merge.SHA)
		claimed[merge.SHA] = true
		if len(merge.Parents) < 2 {
			continue
		}
		stack := append([]string(nil), merge.Parents[1:]...)
		for len(stack) > 0 {
			sha := stack[len(stack)-1]
			stack = stack[:len(stack)-1]
			commit, ok := inRange[sha]
			if !ok || claimed[sha] {
				continue
			}
			claimed[sha] = true
			landedBy[sha] = merge.SHA
			stack = append(stack, commit.Parents...)
		}
	}
	return landedBy, oldestFirst, nil
}
