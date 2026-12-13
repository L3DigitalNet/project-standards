---
schema_version: '1.1'
id: 'reference-22smtw-github-workflow-post-1-10-guidance-remeasurement'
title: 'github-workflow Post-1.10 Guidance Re-measurement'
description: 'Re-measurement of the session-corpus review findings F3, F4, F8 and F10 over the post-1.10 window, with the keep-or-iterate decision against D-012 and D-014 and a statement of why the window is not comparable to the original.'
doc_type: 'reference'
status: 'active'
created: '2026-12-13'
updated: '2026-12-13'
reviewed: '2026-12-13'
owner: 'Chris Purcell / L3DigitalNet'
consumer: 'agent'
tags:
  - 'github-workflow'
  - 'review'
  - 'standards-platform'
aliases:
  - 'github-workflow post-1.10 re-measurement'
related:
  - 'docs/reviews/github-workflow/2026-08-26-0847-github-workflow-session-corpus-efficiency-review.md'
  - 'docs/specs/2026-08-06-github-workflow-package-spec.md'
  - 'standards/github-workflow/README.md'
source: []
confidence: 'low'
visibility: 'internal'
license: null
---

# github-workflow Post-1.10 Guidance Re-measurement

This re-measures four findings of the [session-corpus efficiency review](2026-08-26-0847-github-workflow-session-corpus-efficiency-review.md) after the package's guidance was restructured: F3 (whole-file guidance loads), F4 (`field-vocabulary.md` size), F8 (`help` rediscovery) and F10 (delegated workers bypassing the load path). It answers [issue #191](https://github.com/L3DigitalNet/project-standards/issues/191) and OQ-004 in the [package specification](../../specs/2026-08-06-github-workflow-package-spec.md), and records a keep-or-iterate decision against D-012 and D-014.

## Conclusion

**The window is not comparable to the original, so the issue's acceptance criterion that the report "confirms [the window] is comparable in scale" is not met.** The surviving corpus is small and clustered, and the measurement is evidence of direction, not a firm rate. The disposition of issue #191 is left to the owner.

| Decision | Result | Basis |
| --- | --- | --- |
| D-012 | **Keep as is.** | Neither reopen limb fired: no `org-schema.yaml` substitution, and at most four unread candidate CI-wait calls out of 164. |
| D-014 | **Keep as is, provisionally.** | The `help` limb and the delegated-bypass limb did not fire. The whole-file limb persists and stays **unresolved**, because the trigger requires a comparable window and this one is not. |

Three of the four metrics moved the way the restructure aimed. `help` and `-h` calls fell from 30 to 0. `field-vocabulary.md` loads fell to 4. Delegated workers that mutated work state loaded guidance in 2 of 2 cases, against 1 of 15 before. Guidance is still read whole: 34 of 37 shaped reads.

## Window and comparability

The requested window ran from 2026-09-02, the day after `github-workflow` 1.10 became the deployed version, to 2026-12-13, before the 1.11 cut deploys. Two retention gaps hollow it out.

- Claude Code transcripts survive only from 2026-11-16. Retention is about 30 days and no `cleanupPeriodDays` is set, so every earlier Claude session is gone.
- `project-standards`, the heaviest Claude repository in the original review, has no retained session in the window except the orchestration session that produced this measurement, which is excluded as self-contaminated together with its 15 subagent transcripts.
- `agent-ventures` and `social-ventures` have no sessions anywhere.
- Codex activity in the six repositories falls in three bursts: 2026-09-02, 2026-09-26 and 2026-09-27, plus two stray sessions in October that made no GitHub calls.

|  | Original post-repair era | This window |
| --- | --- | --- |
| Span | 11 days | 103 days nominal, clustered as above |
| Sessions touching GitHub | 58 | 38 parent sessions (Codex 9, Claude 29) |
| Sessions that used the package | not separately counted | 13 (Codex 9, Claude 4) |
| `gh` plus `gh-workflow` invocations | 389 | 791 by the rebuilt counter (Codex 288, Claude 503); 73 are `gh-workflow` |

The invocation total is larger than the original's but is not comparable. Most Claude volume is raw `gh api` work (200 `api repos` calls and 47 `api graphql` read queries) in sessions that are not package work. That inflates the invocation count without touching F3, F4, F8 or F10.

The population also shifted. The original Claude sample was heavy on `project-standards` owner sessions; here the Claude side is a different repository doing mostly security review. One Codex session of about 750 tool calls and its subagent fan-out supplies much of the package-using sample.

## Method and deviations

The method is the original review's [Method](2026-08-26-0847-github-workflow-session-corpus-efficiency-review.md#method) and [Counting rules](2026-08-26-0847-github-workflow-session-corpus-efficiency-review.md#counting-rules-and-a-correction-they-forced): byte cost as the unit, `gh` and `gh-workflow` counted only in command position, ratios firmer than absolute totals. Two deviations apply.

- **The counter was rebuilt.** The original analysis scripts were never tracked, so the counter was rewritten from the Method and Counting rules text. It counts every command-position occurrence per tool call, not once per distinct operation key per call, which is a slight overcount. Codex `exec` JavaScript input is scanned as raw text with the same command-position separators. The original's Codex absolute counts did not reconcile against an independent extractor (40 to 60%), so absolute Codex counts here carry at least the same band.
- **Byte figures use 1.10 file sizes for every session.** The package version each session ran is not recoverable from the transcripts. The 2026-09-02 sessions may predate fleet migration to 1.10.

The filter shape, in the form used for Codex (the Claude run applies the same classifier to `Bash` `tool_use` commands), is:

```text
separator   (?:^|[;&|`"'(]|\n|\bdo\b|\bthen\b|\belse\b)\s*
gh-workflow separator + (?:[\w./~$-]*/)?gh-workflow\s+(tail)
help call   tail matches ^help\b | (^|\s)(-h|--help)(\s|$)
raw gh      separator + (?:[\w./~$-]*/)?gh\s+<verb>(\s+<verb>)?
guidance    command uses sed -n | cat | head | tail | nl | awk | bat | less
            and names github-workflow/(SKILL.md|references/<file>)
```

The original review also left its analysis scripts untracked. This review keeps the filter shape above and the byte sizes below in the document, but the script itself is again not preserved here; see [What a conclusive re-measurement needs](#what-a-conclusive-re-measurement-needs).

## Metrics

Original figures come from the original review's F3, F4, F8 and F10 sections.

| Finding | Pre-repair | Post-repair (58 sessions) | Post-1.10 window |
| --- | --- | --- | --- |
| F3 guidance loads | 77 loads, 941,871 B | 108 loads, 1,101,532 B, about 19,000 B per session | 48 loads (Codex 46, Claude 2), about 454 KB at 1.10 sizes |
| F4 `field-vocabulary.md` loads | 16 | 26 of 108 (24%), 12,344 B file | 4 of 46 (8.7%), 3,111 B file |
| F8 `help` and `-h` calls | 9 | 21 (30 in total, 129 KB) | 0 |
| F10 delegated workers loading guidance | not measurable | 1 of 15 mutating workers; 50 of 104 mutations (48%) in workers | 2 of 2 mutating Codex workers; 4 of 40 mutations (10%) in workers |

### F3 — whole-file loads

- Per session, the window loads about 12.0 KB per GitHub-touching session (38 sessions) and about 45 KB per loading session (10 sessions). The original's 19,000 B was per post-repair session; the units differ, so the two are not directly comparable.
- Guidance is still read whole. Of 37 shaped reads, 34 are whole-file: `cat`, or `sed -n '1,Np'` with a range that overshoots the 70-line `SKILL.md`. Three are bounded ranges. The original found every load whole-file.
- Within-session re-reading persists: about 16 re-reads across the 37 shaped loads, in 9 sessions. The largest case read `SKILL.md` 6 times and `pr-standard.md` 5 times in one session. That is about 0.43 re-reads per load. The original's `SKILL.md` re-read count was 43 against 96 `SKILL.md` loads, about 0.45. The units differ (all documents here, `SKILL.md` only there), so this review reports the ratio as no higher than the original's, not as lower.
- The bytes do not isolate the 1.5 restructure. `SKILL.md` and `field-vocabulary.md` are smaller, but `pr-standard.md` grew from about 3.9 KB at 1.5 to 12,354 B and is now 29% of all bytes loaded (13 loads, against 8 of 108 in the original).

Loads by document: `SKILL.md` 19, `pr-standard.md` 13, `field-vocabulary.md` 4, `issue-structure.md` 4, `org-schema.yaml` 3, `review-checklist.md` 3, `summary-format.md` 0.

### F4 — `field-vocabulary.md`

Four loads, all Codex, all whole-file, none from the Claude side outside the excluded session. At 3,111 B the four loads cost about 12.4 KB; 26 loads at the old 12,344 B would have cost about 321 KB. The load count fell and the file is a quarter of its former size.

### F8 — `help` rediscovery

Zero `help`, `-h` or `--help` calls in 73 `gh-workflow` invocations across 13 helper-using sessions. A looser grep over every `gh-workflow` tool command in the six repositories also finds zero. The original had 30 calls in 25 of 59 helper-using sessions. This is the firmest result here: two independent filters agree.

The command surface has also grown since the original, from nine subcommands to a larger set. `ready`, `merge`, `land` and `admission` account for 33 of the 65 Codex `gh-workflow` calls (`merge` 16, `ready` 12, `admission` 3, `land` 2), and have no original-window equivalent.

### F10 — delegated workers

- Codex: 65 of 76 window sessions in the six repositories are subagent-sourced. Only 3 touched `gh-workflow`; 2 of those ran mutations (`new` and `set` in one, `new` twice in the other), and both loaded guidance, 4 loads each.
- Claude: 4 subagent transcripts with calls, none with a `gh-workflow` call, 3 read-only `gh api` calls.
- The population is 3 workers, not 15, so this is a different and much smaller sample than the original's.

Raw `gh` for actions the routing table covers, outside the F10 sample: Codex ran `gh pr close` three times and `gh pr ready 16 --undo` once, all in one parent session that recorded that the helper has no packaged route for Standalone PR closure. Three `gh issue edit --body-file` calls are the table's documented raw row. Claude ran none. Strict violations are 0; 4 are contestable.

## Reopen triggers

The triggers were written against a post-1.5 window. Per the issue's re-scope they are evaluated here against the post-1.10 window instead.

**D-012:** "a post-1.5 corpus window still shows hand-rolled CI wait loops after the routing row exists, or shows agents reading `org-schema.yaml` in full as a vocabulary substitute (OQ-004)."

| Limb | Result | Evidence |
| --- | --- | --- |
| Hand-rolled CI wait loops | **Not fired** | The routing row exists (`SKILL.md` line 41, "one blocking call, never a poll loop"). Of 164 CI-related calls (Codex 96, Claude 68), 34 use `--watch` and 4 combine a check or run command with `sleep`, `while` or `until` (Codex 1, Claude 3). Those 4 were not read, so some may not poll. At most 4 candidates. |
| Reading `org-schema.yaml` in full as a substitute | **Not fired** | 3 whole-file loads, all in Codex sessions that also loaded `field-vocabulary.md`: in addition to it, not instead of it. |

**D-014:** "a comparable post-1.5 corpus window shows the `help` calls, the whole-file re-reads, or the delegated-worker bypass persisting (OQ-004)."

| Limb | Result | Evidence |
| --- | --- | --- |
| `help` calls | **Not fired** | 0 calls, against 30. |
| Whole-file re-reads | **Unresolved** | Persists on its face: 34 of 37 shaped reads whole-file, about 16 re-reads. The trigger requires a comparable window, and this window is not. |
| Delegated-worker bypass | **Not fired** | 2 of 2 mutating Codex workers loaded guidance; no Claude worker ran `gh-workflow`. The population is 3 workers, so this is a weak negative. |

## Decision

- **D-012: keep as is.** Neither limb fired. D-012 is not edited.
- **D-014: keep as is, provisionally.** Two limbs did not fire. The whole-file limb persists but cannot be judged cleared or fired without a comparable window. D-014 is not edited. If the next comparable window still shows whole-file loading and re-reads, that limb should fire and the iterate path opens, with `pr-standard.md`'s size as the first thing to examine.

## Acceptance coverage for issue #191

| Acceptance bullet | Where | Status |
| --- | --- | --- |
| Window start, end, session count, invocation count | [Window and comparability](#window-and-comparability) | Met |
| Confirms the window is comparable in scale to the original | [Window and comparability](#window-and-comparability) | **Not met.** 38 GitHub-touching sessions against 58, a 103-day nominal span clustered into bursts, no Claude sessions before 2026-11-16, and none from `project-standards` |
| Four metrics re-derived against pre- and post-repair figures | [Metrics](#metrics) | Met, with the unit caveats stated per metric |
| Cites Method and Counting rules, notes deviations | [Method and deviations](#method-and-deviations) | Met |
| States whether each reopen trigger fired and records keep or iterate | [Reopen triggers](#reopen-triggers) and [Decision](#decision) | Met |
| Linked from OQ-004 | The specification's OQ-004 row | Met |

## What a conclusive re-measurement needs

These are preconditions, not work done here.

- Transcript retention long enough to cover the window. Claude's default retention of about 30 days removed the window before it could be measured, and will keep sliding.
- A recorded per-session package version, so sessions can be split by what they ran instead of assumed to run 1.10.
- The analysis script kept with the review, so a later measurement does not rebuild the counter and introduce a third counting variant.

Measure the post-1.11 era. A window opened after Claude sessions have accumulated for about 30 days would be more comparable than this one.

## Limits

- The package-using sample is 13 sessions. Four 2026-09-02 sessions and one 2026-09-27 cluster are most of it, so rates are indicative at best.
- Confidence is medium-high that F8 is 0 and that F4 loads are few; medium for the F3 whole-file shape and the F10 improvement; low to medium for any rate comparison with the original.
- Not searched: Codex rollouts before 2026-09-02, Claude sessions before 2026-11-16 (deleted by retention), the F9 correctness check against live GitHub, F1, F2, F5, F6 and F7, token-level cost, and 1.11.
- The transcript stores are workstation state and are not reproducible from the repository. Only counts, command strings and guidance file names appear here.
