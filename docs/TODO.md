# Project Tasks

## Purpose

This document is the user-visible and agent-visible work queue for the repo-local agent-handoff standard.

## Usage Instructions

- Write each actionable item as an unchecked Markdown task: `- [ ]`.
- When an item is completed during a session, change its marker to `- [x]`.
- During agent-handoff closeout, delete completed standalone items after recording current outcomes in `docs/STATUS.md`.
- Mirror any handoff task, todo, pending item, or follow-up here so the user can track it.
- Do not start or complete TODO items unless the user explicitly asks for that work.

<!-- LLM-EDIT-BOUNDARY: DO NOT EDIT ABOVE THIS LINE -->

## User tasks

- [ ] Define structure and formatting instructions for `docs/STATUS.md`.

  The current snapshot is concise; define durable formatting rules so future updates preserve that shape. _(Owner 2026-07-29: deferred past implementation-plan T12 under the MCP hold.)_

- [ ] **Elevated Priority:** [frontmatter schema migration tool](feature-proposals/feature-proposal-frontmatter-migration.md):

  Specify the adapter-driven migration product from the linked starting brief; keep it separate from durable-reference reconciliation and automatic standards adoption.

- [ ] Assess each standards package for potentially adding a skill for using it.

  The skill would be owned by and ship with the package. The consumer could enable/disable it in the relevant config.

- [ ] In the markdown-frontmatter package: add a governed-document master index.

  Create a script that indexes all Markdown front-matter-governed documents in the consumer repository and generates an LLM-friendly master index for agents working in the repo to search documents and orient themselves.

- [ ] Review cli-documentation standard and ensure it handles Go CLI tools and their subcommands, flags, and options. If it does not, update it.

- [ ] In the python-coding package: Move governance of the Python expert skill (from the current owner `agent-configs` repo) to the python-coding standard.

- [ ] In the ADR standards package: release a versioned ADR template library.

  Turn the docs-only [ADR Library](../standards/adr/library/README.md) drafts into a set of pre-written ADR templates for common decisions. The released library must be versioned and maintained by the ADR standards package; the current drafts are reference input, not package payloads.

- [ ] In the ADR standards package: tighten ADR scoping and authoring guidance.

  Provide tighter guidance on how to write ADRs that are clear, concise, properly scoped, bounded to prevent forcing requirements on non-relevant stakeholders, etc. Particularly for scope, boundaries, and awareness of potentially affected stakeholders, provide a checklist or template for authors to follow.

  Agents have been quite terrible at writing properly scoped ADRs, and this is a major source of friction, amendments, superseding, etc.

- [ ] Create a script that is meant for use by the human-user of the consuming v5 repo.

  This will be a CLI tool that allows the user to select what standards packages they want to enable in their repo, and also choose any optional tooling/skills/features/etc. that they want to enable. The script will then generate the appropriate config files and add them to the repo.

## Agent tasks

### Maintenance

- [ ] Owner: decide when to switch this repository to `instruction_files = "agents-md"` (released in v5.31.0).

  The `agent-configs` pilot landed 2026-12-23 (its PR #172). The rollout to other repositories needs the owner's
  approval. The procedure is in `docs/usage.md` under "Use `AGENTS.md` as the only instruction file".

- [ ] Add two pilot findings to that `docs/usage.md` section (needs a PR).

  First search the repository for code that reads the root `CLAUDE.md`. Where CLI Documentation is enabled, run
  `reconcile --apply` again after editing the usage index, or `--check` reports drift.

- [ ] Provide total-count truncation evidence for array-shaped list endpoints (security finding 4, deferred
  beyond NFR-007's server-misbehavior precondition).

- [ ] Owner: disposition of #191. The post-1.10 re-measurement landed in #289 and answers SPEC-GHW1 OQ-004 in
  part; the issue stays open because its comparable-window criterion is not met. Close or re-scope it.

- [ ] Owner: decide whether to trim `AGENTS.md` and `CLAUDE.md`, which exceed their agent-handoff byte budgets.

  `handoff-validate` reports `AGENTS.md` 5461 against a 4096 cap and `CLAUDE.md` 4036 against 2048 — warnings, not
  errors, so nothing is blocked. Both grew again when the PR-admission rule landed (#208), which is the expected
  cost of stating a non-negotiable precisely. The question is whether the eager budget is still the right size for
  this repository or whether detail should move to a lazy document; both answers are defensible and it is a
  judgment call, not a defect.

- [ ] Owner: resolve SPEC-GSF3 OQ-001, which blocks that plan's T1.

- [ ] Owner: define issue #129 (ADR mechanical guardrails). `Workflow: Needs definition`; the v5.17.0 starting
  brief at `docs/design/adr-conformance/2026-08-05-adr-mechanical-guardrails-v5.17-feature-proposal.md` is preserved
  as historical input, but a formal specification still needs owner decisions and current-state re-derivation.

- [ ] Owner: review the `mcp==2.2.0` pin move (#295) and direct #294.

  #294: the MCP catalog grows about 1.7 KB per retained version.

- [ ] Fill the v5.30.0 and v5.31.0 rows of the wall-clock table in `docs/reference/release-runbook.md` (needs a PR).

  Owner question for the same PR: dispatch hosted `Check` on `testing` before R9? It alone runs on a cold npm cache.

- [ ] `README.md` and SPEC-GHW1 (tree comment) say `gh-workflow` has ten subcommands; the binary lists twelve.
  IR-005 names ten; `admission` (1.9) and `land` (1.10) came later. Decide the wording in the spec first.

- [ ] Design question: render a `.prettierignore` from `markdown-tooling`? 1.17 documents a consumer-owned file because a managed
  whole file hits `CP-CONSUMER-CONFLICT`, `when_any` cannot test non-empty exclusions, and `create-only` misses later changes. Needs engine work.

- [ ] Migrate `agent-ventures` off its `.agents`-only skill tree onto the dual-tree layout, per the 2026-08-26
  session-corpus review's F2 finding.

- [ ] Authorize an MCP roadmap revision that distinguishes delivered v1 work from deferred write and remote phases.

- [ ] Retire `control_plane/provider_inputs.py` in favour of payload-declared provider input shapes.

  The T15 seam consolidated four private per-standard input constructions behind one fail-closed authority — correct for a shared module, but it keeps per-standard knowledge in the engine. The owner recorded payload-declared input shapes as that module's retirement path once the MCP hold lifted (freeze J-N, 2026-07-30, resolution A).

- [ ] Complete the approved future-artifact cleanup.

- [ ] Decide whether Python Coding 0.6 remains reference-only or proceeds toward consumer adoption.

### Future programs

#### Agent-managed repository

- [ ] Revisit self-hosted CI under `agent-managed-repo`; owner deferred it from v5.13.0 on 2026-07-31.

  Use the approved dedicated-group architecture and hardening program in `docs/research/2026-07-31-self-hosted-runner-security-review.md`.

- [ ] Author and approve the Usage Documentation Site specs from the [approved V2 design brief](specs/2026-08-02-usage-documentation-site-v2-design.md).

  Give the new specifications new IDs, dates, and filenames; preserve the original SPEC-U000 through SPEC-U007 bundle and transcript unchanged. Include the compatible CLI Documentation successor needed for a site-contained canonical CLI reference, then review the new set before implementation planning.

- [ ] Design template-repository autopopulation against the now-released `project-toolbox` (v5.21.0).

- [ ] Specify and release the `agent-managed-repo` standard after `project-toolbox`.
  - [ ] After release, reconcile this repository's GitHub settings against `agent-managed-repo`.
