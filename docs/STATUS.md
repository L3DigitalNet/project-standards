# Project Status

## Current snapshot

- v5.32.0 is the current release from `main` at `44288840`. Its full gate passed; hosted `Check` failed on a test.
  - Older releases, digests and rollouts are in `docs/handoff/deployed.md`.
  - The full gate took 23:52, including statics 1:51, ordinary 7:06, compatibility 13:57 and performance 0:56.
  - It passed 6,136 ordinary, 137 compatibility and five performance tests at 90% coverage.
  - Hosted `Check` run `52787170072`: six compatibility rows took empty directories for shipped versions. CI's uv 0.11.6 writes them.
  - The published wheel is correct. #311 fixes the test on `testing`; hosted `Check` run `52799046159` is green on it.
  - It ships only the newest three versions per family (#294). Reconcile on 5.31.0 first; see [the upgrade guide](../UPGRADING.md#prepare-for-the-three-version-cutoff).
  - Four new defaults keep each managed `AGENTS.md` block at 500 bytes or less (#309). See `CHANGELOG.md`.
- `AGENTS.md` is the only instruction file here and in 20 consumers (#304). ADR 0032 defines `instruction_files = "agents-md"` under schema 1.2.
- All 21 managed consumers are reconciled to 5.32.0 on their default branch.
- Release checks (owner): one integrated local gate, plus hosted `Check` on the release commit before tagging (runbook R6e, #312).
  - The tag is the only install path. Reproducibility and asset verification are periodic, not run for each release.
- **Every commit on `testing` or `main` carries a `Workflow-Admission` trailer.** github-workflow 1.9 replaced the
  two-class rule with four classes — `T0`, `PR #N` (written by `merge --pr N`), `handoff` (a commit touching only
  `docs/handoff/**`, `docs/STATUS.md`, `docs/TODO.md`), and `release`. This repository declares its topology in
  `.standards/config.toml`: `integration_branch = "testing"`, `release_subject_prefix = "release:"`, and an
  `admission_floor` at the v5.28.0 release commit, since adoption cannot rewrite history. The classifier still has
  no CI wiring in this repository — the payload ships no workflow, so nothing runs it for us automatically.
- `mcp` pin moved from `2.0.0` to `2.2.0` for five SDK advisories (#295, ADR 0025 amendment).
  - No MCP client was run against 2.2.0; client-matrix measurements not re-run; owner review pending.
- #191 closed after the owner accepted #289 with 38 of 58 target sessions and a changed mix. OQ-004 still leaves whole-file re-reads unresolved.
- #129 (ADR mechanical guardrails) is the only open issue and needs definition.
- Deferred work includes total-count evidence for array-shaped list endpoints and `remote-execution#19` (worker deletes excluded paths).
- One consumer's `Check` is red on a Pillow advisory (CVE-2026-137940) that had no fixed release when last checked.
