---
schema_version: '1.1'
id: 'adr-0032-project-standards-repository-level-instruction-file-target'
title: 'ADR 0032: Repository-Level Instruction File Target'
description: 'Lets a consumer choose AGENTS.md as the only root file that receives managed instruction blocks, through one repository-level setting that refuses to apply while a CLAUDE.md would hide it.'
doc_type: 'adr'
status: 'active'
created: '2026-12-23'
updated: '2026-12-23'
reviewed: null
owner: 'Chris Purcell / L3DigitalNet'
consumer: 'mix'
tags:
  - 'adr'
  - 'control-plane'
  - 'agent-instructions'
  - 'configuration'
aliases:
  - 'ADR 0032'
  - 'Instruction file target'
related:
  - 'docs/adr/adr-0021-standard-packaged-skill-installation-methodology.md'
  - 'docs/adr/adr-0022-standard-packaged-hook-installation-methodology.md'
  - 'docs/adr/adr-0023-unified-consumer-standards-control-plane.md'
  - 'docs/specs/2026-07-10-consumer-standards-control-plane-spec.md'
supersedes: []
superseded_by: null
source:
  - 'https://code.claude.com/docs/en/memory#agents-md'
confidence: 'high'
visibility: 'internal'
license: null
project:
  decision_makers:
    - 'chris'
  consulted:
    - 'Claude'
  informed: []
  amends: []
  amended_by: []
---

# ADR 0032: Repository-Level Instruction File Target

MADR status: **accepted**. On 2026-12-23 the owner approved a repository-level setting that keeps the existing behavior as its default. The names, the error severity, and the file-removal rule in D3 are design choices made while implementing it.

## Context and Problem Statement

Five packages write a managed instruction block into the repository root. A package writes to `AGENTS.md` for Codex and to `CLAUDE.md` for Claude Code, so a repository that uses both carries two nearly identical copies.

Claude Code reads `AGENTS.md` natively since 2.1.277, but by default only when no `CLAUDE.md`, `.claude/CLAUDE.md`, or `CLAUDE.local.md` exists in the working directory or above it. Every `CLAUDE.md` that reconciliation creates therefore switches `AGENTS.md` off for Claude Code. A consumer that wants one instruction file cannot have it: two packages contribute to `CLAUDE.md` unconditionally, and for the other three the `claude-code` harness selection also controls hooks the consumer still needs.

**Governed concern:** which repository-root file receives managed instruction blocks, and what must be true before a repository moves to `AGENTS.md` alone. **Applies to** every package that contributes a Markdown block to `AGENTS.md` or `CLAUDE.md`. **Applies when** a consumer reconciles. **Does not apply to** skill and hook placement (ADRs 0021 and 0022), the text of any block, user-level instruction files, or `CLAUDE.md` files in subdirectories. **Remains undecided:** whether `agents-md` becomes the default in a later release.

How should a consumer choose `AGENTS.md` as its only instruction file without Claude Code silently losing the managed instructions?

## Decision Drivers

- The dangerous failure is silent. If blocks leave a `CLAUDE.md` that still exists, Claude Code keeps reading that file and the managed instructions disappear from its context.
- Existing consumers must see no change until they choose one, including in their lock digests.
- Released payloads are immutable, so a design that changes every package costs a new version of each.
- The planner may not branch on package IDs (ADR 0023).

## Considered Options

- **A. One repository-level setting that the planner applies to every package.**
- **B. An option on each package.**
- **C. Change the default to `AGENTS.md` for everyone.**
- **D. Extend the payload condition grammar so each package expresses the choice itself.**
- **E. Let `CLAUDE.md` be a symlink to `AGENTS.md`.**

## Decision Outcome

Chosen option: **A**, because the choice is a property of the repository, not of a package: one package left on the old target would recreate `CLAUDE.md` and hide every other package's block.

### D1 — The setting

The `[project_standards]` header of `.standards/config.toml` accepts `instruction_files`:

| Value | Meaning |
| --- | --- |
| `per-harness` | Default. Each package writes to the files its own declarations select. |
| `agents-md` | Every managed instruction block goes to `AGENTS.md`; nothing is contributed to `CLAUDE.md`. |

Writing the key requires `schema_version = "1.2"`. The default is left out of the config digest, so a repository that does not use the key keeps its lock digest. A chosen value is desired state and does move it.

### D2 — How blocks move

In `agents-md` mode the planner looks only at the declared target. An active contribution to `CLAUDE.md` is replaced by the same package's `AGENTS.md` declaration for the same block, whether or not that declaration's own condition holds. If the package declares no such twin, the contribution itself is retargeted. Hooks and skills keep their existing conditions.

Validators that check their own block receive `instruction_files` in their `snapshots` input, only in `agents-md` mode. Retained payload versions keep exactly the input they were released against. Agent Handoff 1.19 and GitHub Workflow 1.12 honor the key. The other three packages need no new version.

### D3 — Refuse rather than hide

The plan carries the error `CP-INSTRUCTION-FILE-SHADOWED`, and is not applicable, while `CLAUDE.md` would keep any text of its own or `.claude/CLAUDE.md` exists. The managed blocks stay where they are until the consumer has moved the remaining text. `CLAUDE.local.md` raises the same code as a warning, because it is personal, usually uncommitted, and affects one person's sessions. A symlink to `AGENTS.md` is accepted, since both names are the same text.

When only managed blocks were in `CLAUDE.md`, reconciliation deletes the file, even if it predates adoption. This is a deliberate exception to the rule that withdrawing a declaration never removes a container the platform did not create (issue [#198](https://github.com/L3DigitalNet/project-standards/issues/198)). It is limited to `CLAUDE.md`, to a file with nothing but whitespace left, and to a consumer who chose `agents-md`. An empty `CLAUDE.md` would still make Claude Code skip `AGENTS.md`, so keeping it would defeat the choice.

### Rejected options

- **B** lets packages disagree, and the disagreement is exactly the silent failure.
- **C** is unsafe now. Of 21 surveyed consumers with a `CLAUDE.md`, 20 had managed blocks in it and 19 of those also had other text there. Withdrawing the blocks would have left those files in place.
- **D** adds no behavior over A and needs new versions of all five packages plus a wider payload contract.
- **E** does not work with managed targets: the snapshot never follows a symlink at a managed path and reports `CP-MALFORMED-CONTAINER`.

### Consequences

- Good, because a repository can keep one instruction file, and the blocks are the same whichever harnesses it selects.
- Good, because the refusal turns a silent loss into a finding that names the file and the fix.
- Bad, because a repository that pins Agent Handoff 1.18 or earlier fails post-apply verification in `agents-md` mode. GitHub Workflow 1.11 or earlier fails when `claude-code` is the only harness. Selecting the newer version and reconciling again recovers.
- Bad, because an older `project-standards` release rejects a `1.2` header, so the tool has to be updated before the setting is used.
- Neutral, because a `CLAUDE.md` in a subdirectory is not checked. It affects only sessions started there.

### Confirmation

`tests/control_plane/test_instruction_files.py` covers the header contract, retargeting for each harness selection, the refusal, both deletion cases, accepted and refused symlinks, and the validator input.

## More Information

- Claude Code instruction files: <https://code.claude.com/docs/en/memory#agents-md>
- Controlling specification: [SPEC-CP01](../specs/2026-07-10-consumer-standards-control-plane-spec.md), FR-039
- Step-by-step instructions: [`docs/usage.md`](../usage.md#use-agentsmd-as-the-only-instruction-file)
