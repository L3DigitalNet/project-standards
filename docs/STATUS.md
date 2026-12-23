# Project Status

## Current snapshot

- Project Standards 5.29.0 is published from release commit `14fc7f97`, fast-forwarded from `testing` `e3237c0d`;
  signed `v5.29.0` and re-pointed `v5` tags are live, both `GOODSIG`, and all eight hosted checks on that commit
  concluded `success` (Validate project standards, Validate Specs, Format, Lint Markdown, Validate standards graph,
  Go, Dependency graph, Check).
- 5.28.0 (backfilled here, never previously recorded) shipped python-tooling 1.18, markdown-tooling 1.16, and
  github-workflow 1.9 with the ADR 0031 four-class admission model; release commit `25e0094a`, GOODSIG, Latest at
  the time; closed [#203](https://github.com/L3DigitalNet/project-standards/issues/203) and
  [#218](https://github.com/L3DigitalNet/project-standards/issues/218). Full details in `docs/handoff/deployed.md`.
- 5.29.0 is an efficiency/hardening train, no new payload capability: agent-handoff 1.17
  ([#235](https://github.com/L3DigitalNet/project-standards/issues/235),
  [#229](https://github.com/L3DigitalNet/project-standards/issues/229)), github-workflow 1.10
  ([#234](https://github.com/L3DigitalNet/project-standards/issues/234), `land` subcommand, request dedup), provider
  env allowlist + `PosixMode` ([#230](https://github.com/L3DigitalNet/project-standards/issues/230)), control-plane
  perf ([#227](https://github.com/L3DigitalNet/project-standards/issues/227), `reconcile --check` 17.5s→9.5s), and a
  verification-pipeline cut ([#236](https://github.com/L3DigitalNet/project-standards/issues/236)): hosted `Check`
  main-only plus dispatch, Coherence workflow deleted, dependency graph main-only, a parallel trace-core lane, compat
  suite 150→129 rows, fail-fast, tag-only install, and a new `docs/reference/release-runbook.md`. Full battery on
  `e3237c0d`: 29:03 total vs 106 min at v5.27.0.
- Reproducibility and asset byte-verify were **not run** for 5.29.0 this cycle — periodic under owner decision D4,
  not every release.
- **Every commit on `testing` or `main` carries a `Workflow-Admission` trailer.** github-workflow 1.9 replaced the
  two-class rule with four classes — `T0`, `PR #N` (written by `merge --pr N`), `handoff` (a commit touching only
  `docs/handoff/**`, `docs/STATUS.md`, `docs/TODO.md`), and `release`. This repository declares its topology in
  `.standards/config.toml`: `integration_branch = "testing"`, `release_subject_prefix = "release:"`, and an
  `admission_floor` at the v5.28.0 release commit, since adoption cannot rewrite history. The classifier still has
  no CI wiring in this repository — the payload ships no workflow, so nothing runs it for us automatically.
- Owner decisions 2026-09-01 for this train: D1 hosted CI main-only plus one gate; D2/D3 parallel lane and compat
  trim; D4 tag-only install, no prune, R10/R11 periodic; D5 one integrated gate; handoff docs never via PR; idle
  slots do hygiene; minimize verification.
- 5.30.0 is published (2026-12-13, MINOR): release commit `196081e6` on `main`, signed `v5.30.0` and re-pointed `v5` tags (GOODSIG).
  - GitHub release is Latest; details in `docs/handoff/deployed.md`.
- 5.30.0 content is the 2026-12-13 train (PRs #280–#293, #295, #296): seven package cuts, each the new Catalog 5 default.
  - Cuts, predecessors kept: project-spec 1.12, cli-documentation 1.7, agent-handoff 1.18, markdown-tooling 1.17,
    markdown-frontmatter 1.16, python-tooling 1.19, github-workflow 1.11.
  - Go toolchain is go1.26.12; `gh-workflow` and the `session-start` launcher are rebuilt on it.
- Other train fixes: handoff Makefile guard, `cut-successor` rollback (#253), project-spec result-cap recovery.
  - MCP catalog ceiling raised to 262,144; advisories cleared.
- `mcp` pin moved from `2.0.0` to `2.2.0` for five SDK advisories (#295, ADR 0025 amendment).
  - No MCP client was run against 2.2.0; client-matrix measurements not re-run; owner review pending.
- Full battery on the release commit: exit 0, every lane green, 25:54 total.
  - Ordinary 5,868 passed, compatibility 129, performance 5, coverage 90%.
  - `check-release --baseline v5.29.0`: minor, no findings. Reproducibility not run.
- Hosted `Check` on the release commit failed at "Audit Node dependencies" (run `49168017320`).
  - Seven advisories in `markdownlint-cli2` transitive dependencies; lint tooling only, not shipped.
  - Later steps were skipped, so the hosted job gave no test evidence.
- 5.31.0 is published (2026-12-23, MINOR): release commit `c95b507b` on `main`, signed `v5.31.0` and re-pointed `v5` tags (GOODSIG).
  - GitHub release is Latest; details in `docs/handoff/deployed.md`.
  - `instruction_files = "agents-md"` at config `schema_version = "1.2"` keeps `AGENTS.md` as the only instruction file (#301, ADR 0032); the default is unchanged.
  - Agent Handoff 1.19 and GitHub Workflow 1.12 validate that mode; 1.12 also closes #299 (#302).
  - #300: `reconcile` converges when a managed file was deleted before its declaration was withdrawn.
  - #297 and #298 clear the `npm audit` advisories and a cold-cache test failure that left 5.30.0's hosted `Check` red.
- Full battery on `c95b507b`: exit 0, every lane green, 29:37 total.
  - Lanes: statics 1:39, ordinary 11:45, compatibility 14:44, performance 1:26.
  - Ordinary 5,934 passed, compatibility 129, performance 5, coverage 90%. `check-release --baseline v5.30.0`: minor, no findings.
  - Raising the ordinary lane from 16 to 24 workers did not shorten the run (5.30.0 took 25:54).
  - Hosted CI on `c95b507b`: all eight workflows green; `Check` (run `51449703604`) took 1:48, 1:09 of it compatibility.
- `agent-configs` runs on the `agents-md` setting since 2026-12-23 (its PR #172); a real Claude Code session loads `AGENTS.md` once. No other repository has switched.
- Open issues: #129 (needs definition); #191 (re-measurement landed in #289, comparable-window criterion unmet); #294 (MCP catalog ~1.7 KB per retained version).
- Deferred backlog: security finding 4 (total-count evidence for array-shaped list endpoints); `remote-execution#19` (worker deletes excluded paths).
- All 21 consumer repositories on the workstation moved to 5.31.0 on 2026-12-23.
  - `scripts` and `doc-proc-scripts` carry it on `dev`; their `main` branches have diverged and wait for the owner.
  - Dependency findings left open there: Pillow (robotics), yanked crates (fuzzy-dedupe), several packages (doc-proc-scripts).
- Pre-existing consumer CI reds are unrelated and left with the owner: `agent-configs` (ruff testdata, legacy
  `doc_type` keys), `social-ventures` (`SL-BOILERPLATE`).
