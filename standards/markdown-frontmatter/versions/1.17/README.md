# Markdown Frontmatter Standard

**Package version:** `1.17`. **Document contract:** `1.1` (declared per document as `schema_version`; selected independently through `standards.markdown-frontmatter.config.contract_version`). See [Versioning](#versioning).

## Purpose

This standard defines a portable YAML frontmatter profile for project Markdown documents. It is intended for documentation that must be searchable, classifiable, maintainable, and useful to both humans and LLM agents.

It is not an Obsidian schema, a Hugo/Jekyll/Quarto schema, or a publishing schema. Publishing-specific and project-specific data belongs in the sanctioned extension objects described in [Field Values](field-values.md#extensions).

A **managed document** is any Markdown file this standard governs. Consuming repositories choose managed paths through the selected package options in `.standards/config.toml`; managed files must carry conformant frontmatter and validate against the selected schema.

## Standard Layout

The standard is split by responsibility:

| Page | Use it for |
| --- | --- |
| [Structure Requirements](structure.md) | Hard schema, key-order, quoting, ID, list, validation, and compatibility rules. |
| [Field Values](field-values.md) | Field meanings, lifecycle triggers, ownership, canonical global tags, aliases, relationship use, and repository-local extension policy. |
| [Adoption Procedure](adopt.md) | End-to-end setup in a consuming repository. |
| [Markdown Frontmatter Skill](skills/markdown-frontmatter/SKILL.md) | Standard-owned agent operating layer installed into adopting repos. |
| [Repository Frontmatter ADR template](templates/repository-frontmatter-adr.md) | ADR template for documenting a repo's own metadata policy before or during adoption. |

The bundled JSON Schema is authoritative for schema validation. The full local contract also includes ID validation, optional reference validation, and `format-frontmatter` checks for canonical source style.

## Core Profile

Every managed document has eleven required fields:

```yaml
---
schema_version: '1.1'
id: 'note-XXXXXX-human-title'
title: 'Human Title'
description: 'One-sentence description of the document.'
doc_type: 'note'
status: 'draft'
created: 'YYYY-MM-DD'
updated: 'YYYY-MM-DD'
tags: []
aliases: []
related: []
---
```

Most project documentation should use the standard profile, which adds the optional fields that carry ownership, audience, evidence, and exposure policy:

```yaml
---
schema_version: '1.1'
id: 'note-XXXXXX-human-title'
title: 'Human Title'
description: 'One-sentence description of the document.'
doc_type: 'note'
status: 'draft'
created: 'YYYY-MM-DD'
updated: 'YYYY-MM-DD'
reviewed: null
owner: 'repo-maintainers'
consumer: 'mix'
tags: []
aliases: []
related: []
source: []
confidence: 'unknown'
visibility: 'internal'
license: null
---
```

See [Structure Requirements](structure.md#profiles) for the exact structural contract and [Field Values](field-values.md#expected-standard-profile) for how to choose values.

## Managed Scope

Agent-instruction and agent-skill files are harness configuration, not managed documents, and must never carry managed-document frontmatter:

- `CLAUDE.md`
- `AGENTS.md`
- `.claude/**`
- `.agents/**`
- `.codex/**`
- `docs/STATUS.md`
- `docs/TODO.md`
- `docs/handoff/**`

These paths are excluded by default. Keep them outside the managed-document corpus instead of adding document metadata to them. Excluded from the document corpus is not the same as untouched: from package `1.14` the package also owns one marked instruction block inside `AGENTS.md` and `CLAUDE.md` (see [Repo-Local Skill](#repo-local-skill)). That block is body content, never frontmatter, and the surrounding file stays the consumer's. A repository may also exclude its root `README.md` if it prefers not to render a frontmatter table on its public landing page.

## Repo-Local Skill

This standard owns the `markdown-frontmatter` agent skill at [`skills/markdown-frontmatter/`](skills/markdown-frontmatter/). Adoption installs it into each consuming repository twice — at `.agents/skills/markdown-frontmatter` and at `.claude/skills/markdown-frontmatter` — so Claude Code and Codex CLI use the same repo-local operating layer for frontmatter authoring, ID generation, and validation.

The two copies exist because the harnesses disagree about where a project skill lives: Claude Code discovers skills only under `.claude/skills/`, and `.agents/skills/` is Codex's convention. Both copies come from the same packaged source and carry the same declared digest, so they are byte-identical by construction and drift-check reports either one that is edited. They are copies rather than symlinks because a symlink checks out as a plain text file holding the link path on a Windows clone without Developer Mode.

Both installed trees are intentionally excluded from managed-document frontmatter validation, via the `.agents/**` and `.claude/**` entries in the default `exclude` list. Their `SKILL.md` carries agent-skill metadata, not this standard's document metadata profile.

Installing the skill does not by itself put it in an agent's context. Package `1.14` therefore also contributes a managed `markdown-frontmatter` block to `AGENTS.md` (when `harnesses` contains `codex`) and to `CLAUDE.md` (when it contains `claude-code`), each naming the skill and when to use it. The block is a short standing pointer — the field, ordering, and id rules stay in `SKILL.md` and in these pages.

One sidecar breaks the pair: `agents/openai.yaml` is a Codex-only descriptor that Claude Code never reads, so it installs solely at `.agents/skills/markdown-frontmatter/agents/openai.yaml`, gated on the `harnesses` option containing `codex`. No `.claude/skills/markdown-frontmatter/agents/openai.yaml` copy is declared (issue #175).

This standard is deliberately tool-neutral about the Markdown body. Body formatting and linting live in the companion [Markdown Tooling Standard](../../../markdown-tooling/README.md).

## Repository Policy ADR

Structural conformance is not enough for consistent metadata. Each consuming repository should record a small ADR, based on [`templates/repository-frontmatter-adr.md`](templates/repository-frontmatter-adr.md), that defines:

- which paths are governed and which are excluded;
- the default frontmatter profile;
- repo-local owner roles;
- `doc_type`, `status`, `consumer`, `confidence`, and `visibility` rules;
- canonical repo tags and allowed extensions to the global tag set;
- relationship-field and source-field conventions;
- migration and confirmation steps.

This repo dogfoods that expectation in [ADR 0014](../../../../docs/adr/adr-0014-markdown-frontmatter-field-value-policy.md).

## Versioning

Three independent identities are in play:

- **Package payload `1.17`** selects these immutable package resources, providers, and managed outputs through the consumer catalog.
- **Document contract `1.1`** is selected by `contract_version` and recorded in each document as `schema_version`. It changes when the metadata fields or controlled vocabularies change.
- **Tool/catalog release `5.x`** identifies the control-plane implementation and catalog snapshot that resolved and applied the package. It does not replace either package or document-contract versioning.

Catalog roles and defaults decide which package payload a selector such as `latest` resolves to; they are release-channel metadata, not another document contract.

Package `1.9` added an optional `runner-labels` reusable-workflow input to the self-hosted validation workflow (empty keeps the GitHub-hosted runner) and bumped its pinned `setup-uv` action to `v9.0.0` with `prune-cache: true` preserving the prior pruning default. Package `1.10` makes the same selection reachable from `caller` mode through the `runner_labels` option, which renders a `runner-labels` entry into the composed `frontmatter` job's `with:` block as a JSON-array string; the empty default omits the entry, so the composed job stays byte-identical to the one `1.9` produced. Package `1.11` preserves those rendering bytes and adds a non-fatal reconciliation warning when non-empty labels cannot reach the caller because `workflow_ownership = "consumer-owned"` or `workflow_mode = "self-hosted"`. Empty labels and a managed caller remain silent. Package `1.13` installs each skill file a second time under `.claude/skills/markdown-frontmatter/` and changes nothing else — no skill byte, rendered workflow byte, or existing target moves. Package `1.14` adds a managed `markdown-frontmatter` instruction block to `AGENTS.md` (Codex) and `CLAUDE.md` (Claude Code), matching the sibling packages, so an agent sees that this repository's Markdown is governed without loading the skill first; it also revises the skill text and replaces the lowercase placeholder id token shipped in templates and examples with `XXXXXX`. Package `1.15` advances the self-hosted workflow's pinned `setup-uv` action to `v10.0.1` and changes nothing else (issue #201); `enable-cache` stays an explicit boolean rather than `auto`, which v10 makes disable the cache for `release`, tag pushes, `pull_request_target`, and `workflow_run`. Package `1.16` removes the sentence "Earlier repo-name-prefixed ids no longer pass." from the skill's `id` callout, which already states the enforced format and its exact validation error, and changes nothing else (issue #262). Package `1.17` shortens the instruction block to one paragraph: when to use the skill and which command checks the result ([#309](https://github.com/L3DigitalNet/project-standards/issues/309)). The field order, id format, scaffold command, and never-frontmatter paths it used to repeat were already in the skill. None of these releases adds fields, removes fields, or changes controlled vocabularies. New documents should still set `schema_version: '1.1'`.

The placeholder change is deliberate and not cosmetic: the id token must match `^[0-9a-z]{6}$`, so the old lowercase placeholder was itself a valid token and a copied template could ship an unnoticed placeholder id. `XXXXXX` fails validation loudly and `validate-id --fix` rewrites it. The validator's token pattern is unchanged — only the exemplars moved.

Release classification and the previously-passing rule are defined in the [Versioning Standard](../../../../meta/versioning.md).

## Validation

Run schema, ID, and reference validation from a consuming repo:

```bash
uv run project-standards validate
```

That command runs schema validation, ID-format validation, and cross-file reference validation. Reference validation is a no-op unless the repo enables it.

Run the formatter check when you need to verify canonical source style, including quote style, key order, and list layout:

```bash
uv run format-frontmatter --check
```

The standalone commands are also available:

```bash
uv run validate-frontmatter
uv run validate-id
uv run validate-references
```

See [Structure Requirements](structure.md#validation) for exit codes and validation scope.
