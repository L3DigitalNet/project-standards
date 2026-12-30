# Project Status

## Current snapshot

- Project Standards 5.29.0 is published from release commit `14fc7f97`, fast-forwarded from `testing` `e3237c0d`;
  signed `v5.29.0` and re-pointed `v5` tags are live, both `GOODSIG`, and all eight hosted checks on that commit
  concluded `success` (Validate project standards, Validate Specs, Format, Lint Markdown, Validate standards graph,
  Go, Dependency graph, Check).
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
- v5.32.0 is the current release from `main` at `44288840`. Its full gate passed; hosted `Check` failed on a test. See `docs/handoff/deployed.md`.
  - The full gate took 23:52, including statics 1:51, ordinary 7:06, compatibility 13:57 and performance 0:56.
  - It passed 6,136 ordinary, 137 compatibility and five performance tests at 90% coverage.
  - Hosted `Check` run `52787170072`: six compatibility rows took empty directories for shipped versions. CI's uv 0.11.6 writes them.
  - The published wheel is correct. #311 fixes the test on `testing`; hosted `Check` run `52799046159` is green on it.
  - It ships only the newest three versions per family (#294). Reconcile on 5.31.0 first; see [the upgrade guide](../UPGRADING.md#prepare-for-the-three-version-cutoff).
  - Four new defaults keep each managed `AGENTS.md` block at 500 bytes or less (#309). See `CHANGELOG.md`.
- `AGENTS.md` is the only instruction file here and in 20 consumers (#304). ADR 0032 defines `instruction_files = "agents-md"` under schema 1.2.
- All 21 managed consumers are reconciled to 5.32.0. Two of them have it on `dev`; their `main` waits for the owner.
- #191 closed after the owner accepted #289 with 38 of 58 target sessions and a changed mix. OQ-004 still leaves whole-file re-reads unresolved.
- #129 (ADR mechanical guardrails) is the only open issue and needs definition.
- Deferred work includes total-count evidence for array-shaped list endpoints and `remote-execution#19` (worker deletes excluded paths).
- Pre-existing consumer CI reds are unrelated and left with the owner: `agent-configs` (ruff testdata, legacy
  `doc_type` keys), `social-ventures` (`SL-BOILERPLATE`).
