---
schema_version: '1.1'
id: 'runbook-p5m7nf-upgrading-from-v4-to-v5'
title: 'Upgrading from v4 to v5'
description: 'Step-by-step runbook for migrating a consuming repository from project-standards v4 authority to the v5 control plane.'
doc_type: 'runbook'
status: 'active'
created: '2026-07-05'
updated: '2026-12-30'
tags:
  - 'migration'
  - 'upgrade'
  - 'versioning'
aliases: []
related:
  - 'CHANGELOG.md'
  - 'docs/usage.md'
  - 'meta/versioning.md'
  - 'standards/README.md'
  - 'standards/agent-handoff/adopt.md'
---

# Upgrading from v4 to v5

`project-standards` 5.0.0 replaces the legacy `.project-standards.yml` and package-specific provenance model with one committed `.standards/` catalog, desired config, and central lock. This is an explicit repository migration, not a pin-only upgrade.

The v5 tool keeps a warned fallback for a repository that still has only `.project-standards.yml`. The YAML is a read-only authority input: v5 never rewrites it or merges YAML and TOML authority, but explicitly mutating compatibility commands such as `fix` retain their documented repository writes. V6 removes that fallback, so every V4 consumer must complete this migration before moving beyond v5.

## Before you start

- Upgrade on a branch with a clean, reviewed working tree.
- Use Python 3.14 or newer.
- Install or invoke the exact v5 release you intend to pin. For 5.31.0:

  ```bash
  uv tool install --force "git+https://github.com/L3DigitalNet/project-standards@v5.31.0"
  project-standards --version || project-standards --version
  ```

  Confirm that the command reports `project-standards 5.31.0` before continuing. The first `--version` probe immediately after a forced install can fail transiently while the freshly installed environment finishes import wiring; retry once before treating a failure as real.

- Preserve `.project-standards.yml`, recognized package locks, and managed artifacts until migration apply succeeds.
- Review the current package-specific [adoption guide](standards/README.md) for option and output changes.
- Inventory the standards the repository actually uses. A copy-adopted package with no legacy configuration namespace cannot be inferred from file presence alone; plan to enable it explicitly after the authority migration.
- Search consumer-owned automation for legacy dependencies before apply:

  ```bash
  rg -n '\.project-standards\.yml|project-standards/.+@v[1-4]' .github scripts
  ```

  Package-known callers are retired by migration. Unrelated consumer-owned workflows are preserved, so update any matches they contain deliberately.

Do not run plain `init` in a legacy repository; it correctly refuses split authority.

## 1. Preview the complete migration

Run both human and JSON previews against the same repository bytes. Keep the machine-readable report outside the repository so it cannot be mistaken for a migration output or committed accidentally:

```bash
report=$(mktemp "${TMPDIR:-/tmp}/project-standards-migration.XXXXXX")
trap 'rm -f -- "$report"' EXIT
project-standards init --catalog 5 --migrate
project-standards init --catalog 5 --migrate --json >"$report"
```

Preview is read-only. Review every selected package, migrated option, recognized artifact, ownership transfer, planned output, finding, and legacy retirement action. Resolve before apply:

- unknown or unsupported legacy versions;
- modified managed files that no preservation path covers;
- duplicate or overlapping ownership claims;
- unsafe paths, symlinks, or unclassified legacy artifacts;
- missing repository intent that a closed package option must preserve.

Rerun preview after each correction. Do not edit the repository between the accepted preview and apply.

Preview exit codes carry the readiness signal: `0` means the plan is applicable with no error findings and is ready to apply; `1` means the plan is blocked and the findings above list what to resolve. The JSON `ok` and `applicable` fields agree with the exit code, so a wrapper may gate on either.

### Resolve common preview findings

| Finding | Meaning | Resolution |
| --- | --- | --- |
| `CP-MIGRATION-STATE` | The repository authority cannot be interpreted as one complete legacy migration input. | Read the accompanying detail before changing files. Remove neither authority. Repair the reported missing, partial, or conflicting control state, then rerun preview. If an earlier migration was interrupted, use the recovery procedure below. |
| `CP-MIGRATION-CONFIG` | A migration provider mapped legacy settings to options the selected package does not accept. | Correct the legacy values or the migration provider mapping. This finding blocks apply but does not suppress other migration findings. |
| `CP-MIGRATION-LEGACY-BLOCK` | A bounded legacy block has partial, duplicated, or reversed markers. | Restore a known managed block or remove the partial markers, then rerun preview. |
| `CP-MIGRATION-SETTING-MISSING` | A migration provider claimed a legacy setting that is not present. | Update the provider declaration or the legacy configuration. |
| `CP-MIGRATION-SETTING-OVERLAP` | Migration providers claimed overlapping legacy settings. | Use the reported package identities to make their setting claims disjoint. |
| `CP-MIGRATION-CLAIM-OVERLAP` | Several packages claimed the same legacy object. | Use the reported package identities to make their package claims disjoint. |
| `CP-MIGRATION-UNCLAIMED-ARTIFACT` | Recognized legacy content has no ownership disposition. | Make the selected migration provider claim or preserve the artifact. |
| `CP-MIGRATION-BOUNDED-ORPHAN` | A bounded legacy block has no safe replacement target. | Add a replacement that preserves content outside the managed block. |
| `CP-MIGRATION-PLATFORM-VERSION` | `standards_version` is absent or is not the recognized platform tag `"v3"` or `"v4"`. | Released repositories may contain a full tool release such as `"v4.3.0"`, or omit the key. Normalize either form to `standards_version: "v4"` before preview. The two accepted tags name the same legacy wire format. |
| `CP-MIGRATION-UNCLAIMED-SETTING` | A legacy setting is not represented by any selected package. | Remove the unknown key from `.project-standards.yml`, or select the package that migrates it. |
| `CP-MIGRATION-LEGACY-DIGEST`, `PT-LEGACY-MODIFIED`, `MT-LEGACY-MODIFIED` | A recognized file's bytes match no shipped package history. | Instruction blocks and bounded JSON/JSONC/YAML units resolve automatically: consumer content outside the package-owned unit is preserved and the preview reports `CP-MIGRATION-BOUNDED-TAKEOVER`. Property-level conflicts inside `.editorconfig` and other semantic targets still block; use the reported identity to restore or remove only the conflicting property. For a customized whole-file target, declare its documented ownership option as `"consumer-owned"` in `.project-standards.yml` before previewing. Migration then preserves the bytes and leaves the file consumer-owned. Otherwise restore the released bytes (adopt again with the old CLI, or check the file out from history) and rerun preview. |
| `CP-MIGRATION-BOUNDED-TAKEOVER` (warning) | Consumer-modified content at a bounded-managed target is preserved; the package takes over only its managed block or properties inside the file. | No action required to apply. After apply, review the preserved file and delete any superseded copy-adopt boilerplate the old release left behind. |
| `CP-MIGRATION-OWNER-RESOLUTION` | A consumer-owned preservation claim is incomplete. | Ensure the legacy configuration supplies the literal `consumer-owned` value through the documented option (for example `python_tooling.workflow_ownership`) and rerun preview. |
| `CP-CONSUMER-CONFLICT` | A pre-existing file value conflicts with a package-owned unit and no lock history explains it. | The finding reports the expected package value, the observed repository value, and — when the package declares them — the governing options that can reproduce the repository intent. Set a listed governing option (in `.project-standards.yml` during migration) so the package renders the intended value, align the value with the reported expected value, or remove the consumer value so the package can create it, then rerun preview. A finding that states no declared option governs the unit means only alignment or ownership resolution can clear it. Unrelated sibling values remain consumer-owned. |

Python Tooling owns the selected `[build-system]`, but it does not claim `[tool.uv].package`. A repository that uses the tooling baseline without publishing an installable package can retain the managed backend while declaring:

```toml
[tool.uv]
package = false
```

That consumer-owned setting survives reconciliation and tells uv not to build or install the project during ordinary environment synchronization.

Python Tooling 1.5 also narrows checker and pytest ownership to the canonical keys it renders. Additional settings in the same tables remain consumer-owned: for example, `[tool.basedpyright].extraPaths` and `[tool.pytest.ini_options].pythonpath` survive V4 migration and later reconciliation. A conflict on a canonical key still blocks before write.

The current package successors also correct three migration and validation edge cases. Markdown Tooling 1.7 safely adopts an exact released caller whose automatic trigger is disabled. Project Specification 1.4 treats a configured corpus with no matching files as an informational success. Agent Handoff 1.4 excludes only exact central-lock-authenticated managed Markdown envelopes from instruction-file size budgets; malformed, unlocked, or drifted lookalikes still count.

The 5.8.0 release advanced three more successors that widen what migrates cleanly. Python Tooling 1.8 adds `pytest.test_paths`, an array of collection roots (unique safe relative paths, default `["tests"]`) that governs the pytest `testpaths`, the checker `include`, the Ruff `src` value, and the VS Code `python.testing.pytestArgs`, but never `coverage.run.source`. A repository whose suite does not live in `tests/` sets it under the `python_tooling` namespace in `.project-standards.yml` to resolve the include/`testpaths` `CP-CONSUMER-CONFLICT` before apply; the conflict now names the governing option instead of `none declared`. Undeclared, every unit renders byte-identically to 1.7. Markdown Tooling 1.8 accepts a `.markdownlint.json` that is byte-for-byte the shipped config re-serialized with literal (non-escaped) UTF-8 punctuation: the proven legacy byte form is parsed-JSON-equal to the shipped resource, so a consumer holding it migrates to managed ownership of the current escaped bytes with no findings on that file instead of blocking as a modified config (`CP-MIGRATION-LEGACY-DIGEST` / `MT-LEGACY-MODIFIED`). Markdown Frontmatter 1.5 adds the `workflow_ownership` escape for `.github/workflows/validate-standards.yml` documented in §3.

The 5.9.0 release advances the current defaults to Python Tooling 1.9, Markdown Tooling 1.9, Agent Handoff 1.5, and CLI Documentation 1.4.

The 5.10.0 release advances the current defaults again, to Python Tooling 1.10, Markdown Tooling 1.10, Agent Handoff 1.6, and Markdown Frontmatter 1.6; CLI Documentation stays at 1.4. Markdown Tooling 1.10 adds `lint_generated_exclusions` (default `true`), which appends `.pytest_cache/**`, `.ruff_cache/**`, `.venv/**`, and `node_modules/**` as negative lint globs after any consumer-declared positive glob; set it to `false` under the `markdown_tooling` namespace to keep the 1.9 lint scope byte-for-byte. Python Tooling 1.10's `scripts/check.py` rejects an unrecognized argument even alongside `--help`, so a CI step that passed a typo and exited `0` will now fail. Removing the retired `.mypy_cache` exclusion during the Python Tooling 1.9 to 1.10 upgrade can leave one whitespace-only line in `.vscode/settings.json`; if a Prettier gate flags the file, run Prettier on it once — reconciliation stays drift-free either way. Review their [current adoption guides](standards/README.md) before migration or same-major refresh; retained predecessor behavior above remains historical release guidance.

The 5.11.0 release advances the current defaults to ADR 1.3, CLI Documentation 1.5, and Project Spec 1.5; Python Tooling stays at 1.10, Markdown Tooling at 1.10, Agent Handoff at 1.6, and Markdown Frontmatter at 1.6. All three successors change documentation links only, with no option, contribution, or output change, so a consumer already reconciled at ADR 1.2, CLI Documentation 1.4, or Project Spec 1.4 needs no migration work for them. One engine change does affect this stage: the Agent Handoff shape checks now fall back to `shape.defaults.max_paragraph_chars` (360 characters in the shipped policy) for a document that declares no limit of its own. The pre-apply `agent-handoff shape-check` run below has no payload provider to defer to, so a long paragraph that passed silently under 5.10.0 can report a finding, and in a document configured at fatal severity — `docs/TODO.md` in the shipped policy — it blocks. Shorten the paragraph, or declare that document's own `max_paragraph_chars`.

The 5.12.0 release advances the current defaults to Markdown Frontmatter 1.7, Markdown Tooling 1.11, and Agent Handoff 1.7; Python Tooling stays at 1.10, ADR at 1.3, CLI Documentation at 1.5, and Project Spec at 1.5. All three successors only widen or correct behavior. Markdown Frontmatter 1.7's `new-doc-id` helper probes for `uv` and runs `uv run --no-project python3 -` when it is present, so a workstation that shims `python3` into a uv-strict wrapper keeps a working identifier source; a consumer without uv keeps the original invocation. Markdown Tooling 1.11 recognizes one more released `.markdownlint.json` byte form as known legacy content, so a consumer holding it migrates to managed ownership instead of blocking as a modified config; no rendered artifact changes. Agent Handoff 1.7's credential checker reports one finding per offending line, naming that line, and exempts genuine runtime acquisition — `$( … )`, and a command-shaped backtick span one of whose tokens names a credential reference — so an assignment that retrieves a credential at runtime stops being reported as one that stores it. That exemption also reaches the shared engine, so it applies on an older Agent Handoff pin too; it only withdraws findings. No option, contribution, or ownership surface changes in any of the three, so a consumer already reconciled at Markdown Frontmatter 1.6, Markdown Tooling 1.10, or Agent Handoff 1.6 needs no migration work beyond the same-major refresh.

## 2. Apply the reviewed migration

```bash
project-standards init --catalog 5 --migrate --apply
```

Apply rechecks the inspected bytes, materializes package outputs, runs unified verification, publishes `.standards/lock.toml`, and only then removes `.project-standards.yml` and recognized package-specific locks. A stale plan, ambiguity, provider refusal, or verification failure preserves recoverable legacy authority and exits non-zero.

When Agent Handoff is selected, run its size and shape reports before apply. Consumer-owned knowledge is preserved, but a pre-existing hard-cap violation in `docs/handoff/state.md` remains a validation error and must be routed to its durable owner rather than copied into the new eager state:

```bash
project-standards agent-handoff size-report --repo .
project-standards agent-handoff shape-check --repo .
```

Running these reports under legacy authority before apply is expected. The tool emits only a factual note — `note: reading legacy .project-standards.yml authority; the V5 control plane takes over after migration` — and does not instruct you to stop; the pre-migration reports this runbook prescribes and the emitted message no longer contradict each other.

The same checkpoint holds when you enable Agent Handoff on a control plane that has already migrated. Between `standards enable` and `reconcile --apply` the package is enabled but absent from `.standards/lock.toml` — the normal state of that window, not an inconsistency — and the read-only reports run there against the desired selection, naming their basis: `note: reading the not-yet-applied selection: agent-handoff@1.8; it is enabled but absent from .standards/lock.toml until project-standards reconcile --apply locks it`. They write nothing, so a hard-cap violation still surfaces before any eager state exists.

A read-only command can use the applied lock before a same-major refresh if the installed release still ships the locked version. For example, `project-standards agent-handoff legacy-report --repo .` names that version in a note when the installed release is newer. If the version has retired, run the report with the matching older tool and [reconcile before upgrading](#prepare-for-the-three-version-cutoff).

If apply is interrupted after unified files appear beside the legacy configuration, keep both authorities. Rerun the migration entry point: it recognizes only a sanctioned migration prefix, previews the recovery, and completes it on apply.

```bash
project-standards init --catalog 5 --migrate
project-standards init --catalog 5 --migrate --apply
```

`reconcile --repair-state` is reserved for interrupted same-major catalog refreshes after legacy authority has already been retired.

Review the result:

```bash
git status --short
git diff --check
project-standards standards list
project-standards reconcile --check
```

If migration changed `pyproject.toml`, refresh the consumer dependency lock before the final reconcile check:

```bash
uv lock
project-standards reconcile --check
```

Commit `.standards/config.toml`, `.standards/catalog.toml`, `.standards/lock.toml`, and every reconciled output together.

Enable any package identified in the pre-migration inventory that had no legacy configuration namespace, then preview and apply that package separately. Do not infer ownership by deleting or adopting copy-pasted files manually.

## 3. Review selectors and package options

Each enabled package has two separate version planes:

- `standards.<id>.version` selects an immutable package payload (`latest` or exact `major.minor`);
- package options such as `contract_version` select supported document/schema behavior inside that payload.

Changing one does not silently change the other. Use `project-standards standards version` for the payload selector, edit only declared package options in `.standards/config.toml`, and preview with `reconcile` before apply.

During legacy migration, `.standards/config.toml` does not exist yet. Every setting a selected package's migration provider recognizes may be set under that package's namespace in `.project-standards.yml`, and the next preview picks it up. That includes ordinary package options — frequently required to resolve a `CP-CONSUMER-CONFLICT` before apply — spelled as nested YAML under the namespace:

```yaml
python_tooling:
  ruff:
    extend_exclude: ['.claude', '.vscode', '*.md']
```

The whole-file ownership escapes are the subset of those options that transfers file ownership instead of shaping rendered values:

```yaml
python_tooling:
  workflow_ownership: consumer-owned # .github/workflows/check.yml
  script_ownership: consumer-owned # scripts/check.py
markdown_tooling:
  markdownlint_config_ownership: consumer-owned # .markdownlint.json
  lint_workflow_ownership: consumer-owned # lint-markdown.yml
  format_workflow_ownership: consumer-owned # format.yml
cli_documentation:
  workflow_ownership: consumer-owned # cli-docs-check.yml
  usage_ownership: consumer-owned # docs/usage.md
spec:
  workflow_ownership: consumer-owned # validate-specs.yml
markdown:
  frontmatter:
    workflow_ownership: consumer-owned # validate-standards.yml
```

Package options remain closed sets: a key that no selected package's migration provider recognizes produces `CP-MIGRATION-UNCLAIMED-SETTING`, while every recognized key — ownership escape or ordinary option — is carried into the migrated configuration. The selected package adoption guides define the same keys for unified `.standards/config.toml` configuration after migration.

A stock workflow from an older package major can differ from the currently recognized migration signature even when nobody customized it. Treat that state explicitly: choose `consumer-owned` if the repository intends to retain the older workflow, or restore the current legacy package bytes before migrating to managed ownership. Do not label or discard the file as accidental drift.

A consumer-owned workflow keeps its job names outside reconciliation, and so does the hosted configuration that depends on them. GitHub branch-protection and ruleset required status checks match the workflow job's display name, which lives in repository settings rather than in Git, so renaming a job to match a new toolchain can orphan a required context and leave later pull requests unmergeable while migration, reconciliation, and every local check still pass. Inspect the hosted required contexts before renaming a check job, and coordinate the rename with the branch-protection or ruleset update.

A relinquished target is intentionally absent from the action list because the resulting package has no ownership claim on it. The migrated option and unchanged target bytes are the confirmation: inspect both in the preview/post-apply review and keep the consumer-owned file in the repository's own verification scope.

`markdown.frontmatter.workflow_ownership: consumer-owned` relinquishes `.github/workflows/validate-standards.yml`, and it carries an obligation the other escapes do not. Markdown Frontmatter composes that caller from four bounded contributions — the workflow `name`, `on` triggers, `permissions`, and the `frontmatter` job — so relinquishing it transfers the whole file, including the job wiring that dispatches the reusable Frontmatter workflow. The package then keeps none of the job reference, permissions, or triggers current; track upstream workflow changes yourself and keep the caller in the repository's own verification scope. This is the declared preservation path for a caller that was hand-edited (added `paths:` filters, comments, or extra jobs) and therefore holds a byte form migration does not recognize — declare the option in the legacy configuration before migration to preserve those exact bytes instead of blocking. The documented path back to managed ownership: restore the shipped caller bytes for your `workflow_mode`, then set `workflow_ownership` back to `managed`; the next reconcile recomposes the four contributions and resumes managing the file.

An exact selector remains pinned. `latest` follows only the compatible default or an explicitly accepted package-major track. Entering or leaving a non-default major requires the matching `--allow-major STANDARD_ID@MAJOR` and a declared migration path.

## 4. Verify provider-backed commands

Under unified authority, validators and authoring commands resolve the selected payload. Read-only providers receive immutable snapshots; authoring providers return typed plans whose writes are performed by the platform executor.

Run the commands for the selected packages, including as applicable:

```bash
project-standards fix
project-standards reconcile --apply
project-standards validate
project-standards spec validate
project-standards spec lint --strict
project-standards agent-handoff validate --repo .
project-standards agent-handoff drift-check --repo .
```

Markdown Tooling's local `npx --no-install` checks require Node plus repository-local `prettier` and `markdownlint-cli2` installations. Install the consumer's declared Node dependencies first (`npm ci` when it has a lockfile); the managed GitHub callers provision their own tooling.

`fix` can change files whose current digests participate in the central lock. Reconcile those reviewed changes before `validate`; otherwise validation correctly reports `CP-DRIFT` against the pre-fix lock.

An explicit `--config .project-standards.yml` is now a legacy/debug-only path and is rejected under unified authority.

### Frontmatter serialization convergence

The 5.8.0 release converged `format-frontmatter` (the format stage of `fix`) with the Markdown Tooling Prettier configuration on one frontmatter serialization. The formatter now emits each scalar in the minimal-escape quote style — the style that needs no escapes, which is Prettier's resting state under `singleQuote: true` — instead of unconditionally single-quoting and doubling apostrophes (`'Apple''s'`). Both quote forms are accepted: a value already spelled single-quoted, or double-quoted when double is the minimal style for that value, is kept verbatim; only a value in neither form is re-spelled. Legacy single-quoted spellings therefore stay valid forever, and no scalar the 5.7.0 checker accepted is now reported as needing reformatting — an additive, previously-passing-safe widening that exact `markdown-frontmatter@1.4` pins inherit through the shared engine. The one-time effect a consumer sees is that `format-frontmatter` keeps a legacy escaped spelling such as `'Apple''s'` byte-identical, while Prettier performs the one-time normalization to the minimal `"Apple's"` form the next time it rewrites the file — a form `format-frontmatter` now also accepts — so the two companion tools no longer each flag the other's output. A latent corruption where control-character values were re-emitted as literal control bytes is fixed at the same time.

## 5. Re-pin workflows and the tool

Pin reusable workflows and the installed CLI to the same v5 release line. Use `@v5` for compatible updates or `@v5.12.0`/a commit SHA for an immutable pin. Never mix a v5 workflow with a v4 `standards-ref`.

Self-hosted package workflow mode removes the remote reusable-workflow dependency for Markdown Tooling or Project Specification, but the repository must then commit the package-managed self-hosted workflow bytes.

V5's live and self-hosted workflows use Node 24-generation actions. GitHub-hosted runners already satisfy the runtime requirement; self-hosted runners must run GitHub Actions Runner v2.327.1 or newer before adopting the v5 workflow bytes. The lockfile-free Markdown formatter keeps setup-node package-manager caching disabled, while workflows that run `npm ci` retain explicit npm caching.

## 6. Understand same-major refresh

A newer v5 tool may carry a compatible updated catalog-5 snapshot. `reconcile` previews that catalog refresh together with affected `latest` package updates; `--apply` publishes the catalog and central lock transactionally.

Refresh preserves available exact pins, package options, accepted-major tracks, referenced extensions, and unrelated files. It refuses an unavailable pin or track, an incompatible default change, an older-tool downgrade, or a catalog-major mismatch.

### Prepare for the three-version cutoff

The first 5.x release after 5.31.0 will ship at most the three newest versions of each package family. Reconcile on 5.31.0 before upgrading, even when every selector says `latest`. The lock records the last applied version. Read-only commands need that version to verify the lock, and a configuration migration may need its payload. For example, an upgrade from Python Tooling 1.11 needs the 1.11 payload that 5.31.0 still ships. Managed consumers must do this for every configured package, including disabled packages.

1. Start from a clean branch. Install the exact 5.31.0 CLI using the command in [Before you start](#before-you-start). Review the package selectors in `.standards/config.toml` and any accepted non-default major tracks in `.standards/lock.toml`.
2. If the lock records a non-default track, use the [documented package-major transition](docs/adr/adr-0024-catalog-scoped-package-version-channels.md#candidate-exit-and-transition) to return to the default major. A `latest` selector alone keeps following an accepted non-default track. Then set older pins to `version = "latest"` in `.standards/config.toml`. Exact pins to the current default can stay in place, but you must advance them before they expire.
3. Run `project-standards reconcile` and review the selected versions and managed changes. Run `project-standards reconcile --apply`, then `project-standards reconcile --check` and `project-standards validate`. Verify that enabled packages resolve to the current default versions. Commit the configuration, lock, and reconciled outputs together.
4. Upgrade the tool and workflow refs together when the new release is available. A reusable workflow on the moving `@v5` tag can pick up the cutoff before your local CLI does. Preview reconciliation with the new CLI before applying the catalog refresh.

If you need to delay the upgrade, [take ownership of each managed caller](meta/versioning.md#consuming-repositories) with your current tool before the cutoff.

1. Start with a clean tree and a committed copy of each caller. Set the relevant workflow ownership options to `"consumer-owned"` in `.standards/config.toml`.
2. Preview reconciliation, then run `project-standards reconcile --apply`. This can delete a caller the tool created or remove managed jobs from a shared workflow. Restore each affected caller from the commit before editing it, for example with `git restore --source=HEAD --worktree -- .github/workflows/validate-standards.yml`. Keep the new config and lock.
3. Pin the caller’s `uses:` ref, its `standards-ref` input when the reusable workflow accepts one, and your local CLI to the same immutable release. Supply `standards-ref` explicitly even if it was absent. Its default can still install the CLI from `v5`.
4. Run `project-standards reconcile --check`, review the restored workflows and commit the config, lock and caller changes together.

If a consumer needs a package version outside the new window, keep the CLI and reusable workflows on the same immutable release that advertises it. An unavailable exact pin stops refresh before apply. To recover after applying a catalog refresh, restore a matching pre-upgrade commit and its tool and workflow refs together.

### Producing repositories

A repository that builds the catalog it publishes is the one exception to the equal-release rule. Between two release trains its installed catalog legitimately carries payloads its committed `.standards/catalog.toml` does not, at an unchanged tool release, and a publishing command would otherwise refuse that state. Declare the repository's side of the contract once in `.standards/config.toml`:

```toml
[project_standards]
schema_version = "1.1"
catalog = "5"
role = "producer"
```

`role` is optional and defaults to `consumer`, whose behavior is exactly what this section describes; a consuming repository changes nothing and keeps its `schema_version = "1.0"` header. The key requires `schema_version = "1.1"`, and a `1.0` header that carries it is rejected.

The declaration widens one rule, in one window: a catalog-publishing command — `init`, `upgrade`, and `reconcile --apply` — accepts an installed catalog that differs from the committed one while the tool release is unchanged, and reports the release classification instead of refusing over it. Everything else is unchanged. An older installed release, a catalog-major mismatch, a central lock that disagrees with the committed catalog lineage, and the package release policy once the release has advanced all still refuse. The role is a local declaration rather than desired state, so writing it does not itself change `.standards/lock.toml`.

### What the 5.16.0 defaults rewrite on refresh

Refreshing onto the 5.16.0 catalog changes bytes in two managed surfaces. Both are expected diffs, not drift; review them once and commit them with the refresh.

**Ruff ownership moves to leaf keys (Python Tooling 1.11 → 1.12).** Through 1.11 the package owned `[tool.ruff]` as one whole table, so any plugin sub-table you added — `[tool.ruff.lint.flake8-bugbear]`, `[tool.ruff.lint.extend-per-file-ignores]`, and the rest — conflicted with the package and no option could express keeping it. From 1.12 the package owns only the eleven Ruff keys it renders; every undeclared `[tool.ruff.*]` sub-table is consumer-owned by construction and survives reconciliation unchanged. Two consequences are visible in the first apply. The three additive Ruff lists (`extend_include`, `extend_select`, `extend_ignore`) now render their keys unconditionally, as empty arrays when the option is empty, because each is a separately owned key and an empty array is inert in Ruff; through 1.11 an empty list emitted no key at all. Coverage `omit` is unchanged and still emits nothing when empty. The 1.11→1.12 migration also relocks the whole-table predecessor, so the transition does not raise `CP-LOCK-INCONSISTENT`.

**The documented Markdown verification commands become corpus-bounded (Markdown Tooling 1.12 → 1.13).** The managed instruction block and the versioned prose now render the local Prettier and markdownlint recipes from the same `markdown_globs` + `config_globs` selection the CI caller uses, rather than a broad glob. The normative form selects tracked files through `git ls-files` with `:(glob)` pathspec magic — the only form that excludes `.git/info/exclude` scratch files — with a bounded-glob fallback for contexts without Git. The selection narrows; nothing that was previously checked in CI stops being checked. If you own the block through `instructions_ownership = "consumer-owned"`, copy the new recipe across by hand.

### What the 5.17.0 defaults rewrite on refresh

Refreshing onto the 5.17.0 catalog is byte-neutral for the three package advances and consumer-acted for the fourth. Markdown Tooling 1.14, Project Specification 1.8, and Markdown Frontmatter 1.10 only add the optional top-level `runner_labels` config option; leave it unset and every managed output renders exactly as its predecessor did, so a refresh that touches nothing but these three is expected to produce no diff beyond the lock. Set it to the labels of a self-hosted runner pool and the caller-mode managed workflows pass them through to the reusable workflows' `runner-labels` input as managed content, which is the supported alternative to hand-editing a generated caller and tripping `CP-MODIFIED-MANAGED`.

**The Agent Handoff SessionStart launcher becomes a committed binary (Agent Handoff 1.9 → 1.10).** The Claude Code and Codex registrations now invoke a statically linked `linux/amd64` executable directly instead of resolving an interpreter for `session_start.py`, and the emitted context is byte-identical on both transports. Two consequences need a decision at refresh time. The payload contract has no policy for retiring a file an earlier version installed, so reconciliation preserves the superseded `session_start.py` — delete it yourself once the binary is registered. And 1.10 ships that one platform, so a consumer who is not `linux/amd64` selects manual startup where 1.9 ran anywhere a supported interpreter did.

### What the 5.18.0 defaults rewrite on refresh

Refreshing onto the 5.18.0 catalog rewrites nothing by default. All four package advances — ADR 1.4 → 1.5, Python Tooling 1.12 → 1.13, Agent Handoff 1.10 → 1.11, and GitHub Workflow 1.0 → 1.1 — are additive or documentation-only, so a refresh that touches nothing but these four is expected to produce no diff beyond the lock.

**ADR 1.5** adds an optional amendment vocabulary: reciprocal `project.amends` / `project.amended_by` frontmatter lists, a blockquote amendment note between the title and Context and Problem Statement, and an optional `### Amendments` subsection under Decision Outcome. Both fields default to empty, no section becomes required, `schema_version` stays `1.1`, and the option surface and validator bytes are 1.4's, so every existing ADR validates untouched. The revised `docs/adr/adr.template.md` reaches new consumers automatically: the scaffold is `policy = "create-only"`, so reconcile writes it when it is absent and never touches it again. A repository that already has one and wants the 1.5 prompts refreshes it by **copying `standards/adr/versions/1.5/templates/adr.md` over its scaffold** and reviewing the result like any other change to a file it owns — the sanctioned mechanism as amended in [ADR 0028](docs/adr/adr-0028-create-only-artifact-refresh.md) on 2026-08-09. Do not delete the scaffold expecting reconcile to recreate it: an applied reconcile records the deletion as a permanent `[[create_only_absences]]` entry in `.standards/lock.toml` and no later reconcile recreates the file. After a copy, `.standards/lock.toml` keeps the digest it recorded when the scaffold was created — a create-only unit is not re-digested on later reconciles — so lock and file disagree by design. That is the documented steady state, not drift: reconcile plans the unit as `preserve` and `reconcile --check` stays clean.

**Python Tooling 1.13** adds `ruff.extend_per_file_ignores`, a typed glob-to-rules table that exempts named rules for one path without disabling them repository-wide. Entries compose into the package-owned `[tool.ruff.lint.per-file-ignores]` table rather than replacing it, and the empty default renders the 1.12 bytes. Ruff's own `[tool.ruff.lint.extend-per-file-ignores]` table stays consumer-owned, so the documented pre-1.13 workaround keeps working and does not become `CP-MODIFIED-MANAGED` drift.

**Agent Handoff 1.11** and **GitHub Workflow 1.1** change no option, artifact, contribution, or provider byte; the Agent Handoff launcher is 1.10's exact executable. GitHub Workflow 1.1 rebuilds `gh-workflow`, whose `ledger` subcommand no longer stamps a read timestamp into `docs/GH-WORKFLOWS.md` — the first regeneration after the refresh therefore drops that line, and every later one against unchanged work state produces no diff at all.

### What the 5.23.0 defaults rewrite on refresh: GitHub Workflow 1.5 removes the ledger

**GitHub Workflow 1.4 → 1.5 removes the `ledger` subcommand**, and with it the generated `docs/GH-WORKFLOWS.md`. This is the one advance in this train that a consumer must act on by hand.

`gh-workflow ledger` now exits `2` as an unknown subcommand; the remaining eight — `audit`, `new`, `set`, `close`, `reopen`, `summary`, `receipt`, `check` — are unchanged, and `summary` and `receipt` render byte-identically to 1.4 for the same work state. Any script, alias, or session habit that invoked `ledger` needs a different answer: `gh-workflow summary` prints the same view to stdout without writing a file.

**Delete `docs/GH-WORKFLOWS.md` yourself if you committed it.** The file was never a payload artifact — no digest, outside drift-check — so reconcile does not know the path and will neither refresh nor remove it, and the package will not delete consumer content on your behalf. `project-standards upgrade` reports it as a warning instead. Left in place it is a frozen snapshot of work state that nothing regenerates and no tool owns. If you ignored the path rather than committing it, drop the `.gitignore` entry; if you excluded it from a tooling scope — a `markdown-frontmatter` `exclude` entry, for example — drop that too, in the same change.

The rest of 1.5 is guidance: `SKILL.md` is now one bounded read carrying a single complete routing-and-flag table, `field-vocabulary.md` keeps only the vocabulary the binary cannot state in a refusal, and the managed `AGENTS.md` / `CLAUDE.md` block carries the routing table, so its bytes change on the first reconcile after the refresh. The Codex companion `agents/openai.yaml` is now delivered under `.agents/` only; the `.claude/` copy is removed on reconcile, because Claude Code never read it. No configuration option changed, so a repository that sets nothing keeps its `.standards/config.toml` as it is.

### What the 5.24.0 defaults rewrite on refresh: Markdown Frontmatter 1.14 adds agent-instruction blocks

**Markdown Frontmatter 1.13 → 1.14** adds a managed `markdown-frontmatter` block to `AGENTS.md` (when `harnesses` contains `codex`) and to `CLAUDE.md` (when `harnesses` contains `claude-code`); a `reconcile --apply` onto this catalog writes the block where it is missing and nothing is removed.

Installed skill and template copies also switch their placeholder token from `xxxxxx` to `XXXXXX`. A copy carried over from before the switch keeps the old token and now fails `validate-id`; run `validate-id --fix` to bring it current.

### What the 5.25.0 defaults rewrite on refresh: GitHub Workflow 1.6 changes the follow-up rule

**GitHub Workflow 1.5 → 1.6 replaces one standing invariant** and nothing else. The rule that discovered durable follow-up work becomes an issue before the session ends is withdrawn. In its place: a related finding a session can address gets no issue — it is fixed in place when the repository being worked in owns it, and filed against the owning repository when an upstream dependency inside the organization owns it. Only a finding large enough to warrant a full separate session goes to the operator as a question, to file or to take on now.

The rule is stated in the packaged `SKILL.md` and in the managed `AGENTS.md` / `CLAUDE.md` block, and `references/pr-standard.md` and `references/summary-format.md` are aligned with it, so those bytes change on the first reconcile after the refresh. Nothing else moves: the delivered tree, the `gh-workflow` binary's eight subcommands, the configuration contract, and every other invariant are 1.5's. No configuration option changed, so a repository that sets nothing keeps its `.standards/config.toml` as it is.

**Agent Handoff 1.15 → 1.16 re-cites one internal comment.** The provider's cross-file contract comment above `_SKILL_TARGETS` named a per-family registry test as the place that pins the skill-target/`payload.toml` agreement; it now names the catalog-wide `tests/package_contract/test_provider_registry.py` (#196). No option, policy value, template, hook, provider behavior, contribution, or artifact target changes, so `reconcile --apply` onto this catalog rewrites nothing for an already-conforming repository.

### What the 5.25.0 defaults rewrite on refresh: Project Specification 1.10 resyncs the templates

**Project Specification 1.9 → 1.10 replaces the three shipped templates** with byte-identical copies of this repository's canonical template source and changes nothing else — no option, provider, schema, artifact, or lint rule moves. `spec new` and `spec upgrade` therefore scaffold the same text the selected package's conformance check measures against, which they had stopped doing after two source edits landed without a payload cut (project-standards issue #199).

Existing specifications are not rewritten by reconciliation, and one surface did move: Appendix D of the Full template closes on a reworded paragraph, because the wording it replaces contained a code span `spec lint` reads as a field to fill — unwinnable inside a checked surface. A **Full** specification carrying the 1.9 text reports `SL-BOILERPLATE` on Appendix D once 1.10 is selected; replace that closing paragraph with the one in `templates/spec-full-template.md`. Light and Standard specifications are unaffected. `project-standards spec lint` names the surface, and `--strict` is what turns it into a CI failure.

### What the 5.26.0 defaults rewrite on refresh: GitHub Workflow 1.7 adds PR admission

**GitHub Workflow 1.6 → 1.7 makes pull-request admission part of the package.** Refreshing onto this catalog rewrites the skill, its six references, and the managed `AGENTS.md` / `CLAUDE.md` block to the 1.7 content on the first reconcile after the refresh; the delivered tree and the two skill trees are otherwise 1.6's, and 1.6 stays retained in the catalog for a repository that pins it explicitly. No configuration option changed (FR-035): the two options, their meanings, and the rendered `policy.toml` are exactly 1.6's, so the upgrade is a version bump.

An admitted change is now either a T0 direct commit — an unambiguous prose repair that touches no protected surface, stays outside active governed work, fits three files and thirty changed lines, and carries exactly one `Workflow-Admission: T0` trailer — or a pull request that declares `Final: #N`, `Supporting: #N`, or `Standalone` under an exact `## Governing work` heading. Agent-created PRs start as drafts; `gh-workflow ready --pr N` and `gh-workflow merge --pr N` are the two paired commands that cross each boundary, and `gh-workflow close --pr N --as OUTCOME --reason S` is the only route for abandoning an open Final.

**A pull request already open before the refresh is repaired only when it is next touched**, by a summary, check, ready, or merge run. Nothing scans for an older PR, and no terminal PR's evidence is rewritten, so there is no migration step and no ledger to keep.

**A script that parsed `gh-workflow`'s exit `1` as "API failure" needs the new exit `3`.** From 1.7 the binary distinguishes a domain finding (exit `1`, validation completed but found something to fix) from an authentication, API, transport, or other operational failure that prevented completion (exit `3`, a new code). Update any caller that treated the two as the same condition.

### What the 5.27.0 defaults rewrite on refresh: one action pin and one corrected reference

**Python Tooling 1.16 → 1.17, Markdown Frontmatter 1.14 → 1.15, and Project Specification 1.10 → 1.11 each advance one pinned action** and nothing else. The `astral-sh/setup-uv` step in each package's rendered CI workflow moves from `v9.0.0` to `v10.0.1` (project-standards issue #201), so the first reconcile after the refresh rewrites `.github/workflows/check.yml`, `validate-markdown-frontmatter.yml`, and `validate-specs.yml` respectively. `setup-uv` publishes no moving major or minor tag from v8.0.0 on, so a repository mirroring a payload byte-exactly could not refresh the pin itself without tripping `CP-MODIFIED-MANAGED`; the refresh has to arrive with the package.

**setup-uv v10 flips one default, and none of the three payloads is exposed to it.** Under `enable-cache: auto`, v10 now disables the cache for `release`, tag pushes, `pull_request_target`, and `workflow_run` events. All three rendered workflows set `enable-cache` explicitly — `true` for Python Tooling, a repository-scoped expression for the other two — so the caching behavior each gate was measured under is unchanged. If you own your workflow (`workflow_ownership = "consumer-owned"`) and wrote `enable-cache: auto` yourself, check whether any of those four events triggers it before you advance your own pin. No configuration option changed in any of the three packages.

**GitHub Workflow 1.7 → 1.8 corrects the risk vocabulary in the delivered reference.** 1.7's `references/pr-standard.md` showed a Standalone PR declaring `Change risk: R2`, but the Ready gate has only ever accepted the four full labels `references/org-schema.yaml` declares. A pull request copying the shipped example verbatim was refused with `GHW-PR-READY-RISK-INVALID` (project-standards issue #202). 1.8 corrects the example to `Change risk: R2 Moderate`, carries the full labels through that reference and `references/review-checklist.md`'s risk ladder, and makes both risk refusals name the four accepted values in the finding's own message rather than only in its remediation — the human output prints the message and drops the remediation, so the refusal is now self-sufficient without `--output json`.

Refreshing rewrites those two references, `SKILL.md`, the `gh-workflow` binary, and the `package_version` stamp inside the rendered `policy.toml` on the first reconcile. **No behavior changes:** the two configuration options, every `policy.toml` value outside that stamp, the ten subcommands, every exit code, and every gate outcome are 1.7's, so a PR body that passed the Ready gate under 1.7 still passes under 1.8. If you keep a PR template or house style that spells the value `R2`, correct it to `R2 Moderate` — that was always what the gate required.

### What the 5.28.0 defaults rewrite on refresh: Python Tooling and Markdown Tooling adoption fixes

**Python Tooling 1.17 → 1.18 corrects three adoption-friction defects**, each found by a fresh adoption that passed preview and then failed at `uv lock` or the pytest gate. No configuration option or schema changes; refreshing rewrites the adoption guide, the provider, and one finding's behavior.

`build_backend = "none"` no longer documents that a repository needs no `[project]` table — it does, because `uv lock` and every `uv run` in the rendered gate require one regardless of build backend (project-standards issue [#204](https://github.com/L3DigitalNet/project-standards/issues/204)). `adopt.md` is corrected, and `PT-PROJECT-METADATA` is now reported for that case on every adoption instead of being short-circuited. **This is a behavior tightening, not only a doc fix**: a repository adopted under the old text was already failing at `uv lock`, so the new finding surfaces a gate that was already red rather than introducing a new one. Add the minimal `[project]` table uv needs (`name`, `version`, `requires-python`; no `[build-system]`, so uv treats the project as virtual) if you have not already worked around this.

`source_layout = "explicit"` adoption guidance now states the import-path prerequisite for a subproject package (project-standards issue [#205](https://github.com/L3DigitalNet/project-standards/issues/205)): declaring `additional_source_roots` reaches the Ruff, basedpyright, and coverage scopes, but does not put the package on the root environment's import path. `pythonpath` under `[tool.pytest.ini_options]` is consumer-owned and one route; a uv workspace with the subproject as a member plus `additional_dev_dependencies` is the documented alternative.

An undeclared `[tool.pytest.ini_options]` leaf key, such as `asyncio_mode`, stays consumer-owned (project-standards issue [#206](https://github.com/L3DigitalNet/project-standards/issues/206)). The package owns exactly `minversion`, `testpaths`, `addopts`, and `markers` in that table and adds no pass-through option; install the plugin through `additional_dev_dependencies` before setting the key, or pytest refuses it under `--strict-config` with `ERROR: Unknown config option: asyncio_mode`. The provider also rejects a non-string `additional_dev_dependencies` entry with a bounded `ValueError` instead of a raw `TypeError`.

**Markdown Tooling 1.15 → 1.16 fixes the documented Prettier gate command and advances one action pin.** The rendered gate command in `AGENTS.md` exited 123 on a completely clean tree because `git ls-files` includes the generated payload projection's symlinks, and Prettier refuses a symlink passed as an explicitly specified pattern (project-standards issue [#209](https://github.com/L3DigitalNet/project-standards/issues/209)). The corrected command filters symlinks out of the corpus before invoking Prettier; the set of regular files checked is unchanged, and a deliberately misformatted tracked file still fails the gate. Separately, the pinned `DavidAnson/markdownlint-cli2-action` advances from `v24` (`6bf21b07…`) to `v24.2.0` (`21c1be1b93ad9ed58fa840aacc3f279cde2a72ff`; project-standards issue [#211](https://github.com/L3DigitalNet/project-standards/issues/211)), and the verify path now tolerates an absent `runner_labels` as the render path already did. Refreshing rewrites the managed gate block in `AGENTS.md` and `.github/workflows/lint-markdown.yml`'s pin on the first reconcile after the refresh; no configuration option changes in either fix.

### What the 5.28.0 defaults rewrite on refresh: GitHub Workflow 1.9 adds four admission classes and a check that is yours to run

**The upgrade itself changes nothing you have to do.** All four options 1.9 adds are optional and defaulted, so a repository that configures none behaves exactly as it did under 1.8. Refreshing rewrites `references/pr-standard.md`, `SKILL.md`, the `gh-workflow` binary, the rendered `policy.toml` (which gains four keys at their defaults), and the managed `AGENTS.md`/`CLAUDE.md` block on the first reconcile.

**What changed is what the delivered guidance obliges.** A commit on a _governed_ branch — your default branch, plus the `integration_branch` if you declare one — is admitted by exactly one of four classes, each carrying one `Workflow-Admission` trailer: `T0`, `PR #N`, `handoff`, or `release`. `merge --pr N` writes the `PR #N` trailer itself, into the merge or squash commit body; GitHub applies a custom commit message to the merge and squash methods only, so a **rebase**-merged pull request carries no trailer and its commits need another class or a floor. If you scripted around the previous squash body, note that `merge` now supplies one.

**The handoff exemption, and its one knob.** A commit whose every path lies in `docs/handoff/**`, `docs/STATUS.md`, or `docs/TODO.md` is admitted directly with `Workflow-Admission: handoff`. The path set is fixed by the standard: `policy.toml` cannot widen it, because an exempt set a repository can extend is one an agent can extend to cover its own change. Set `handoff_admission = "none"` if you have **not** adopted `agent-handoff` and those paths are ordinary documents in your repository. A commit mixing a handoff path with any other path is not a handoff commit and takes the pull-request route.

**Set `admission_floor` before your first run.** `gh-workflow admission --branch <branch>` classifies history, and adoption cannot rewrite history — without a floor, every commit predating the rule is reported forever, and a permanently red control is an ignored one. Point it at the commit-ish where enforcement begins.

**Nothing runs the check for you.** The package contributes no workflow to `.github/`; wire `gh-workflow admission --branch <branch>` into your own CI on the branch where work lands, or the rule has no coverage. If you carry a hand-written admission or handoff carve-out in `AGENTS.md` or `CLAUDE.md`, delete it — the managed block now carries the classes and the exemption, and a hand-written middle ground beside it is the repository-configurable tier the standard refuses.

### What the 5.29.0 defaults rewrite on refresh: Agent Handoff 1.17 re-seals session start, GitHub Workflow 1.10 hardens `gh-workflow`

**Agent Handoff 1.16 → 1.17 closes a startup command-execution path and fixes a stale-launcher diagnostic that answered the wrong version.** The `session-start` launcher ran its Git reads with the full inherited process environment, so a repository-local or ancestor `core.fsmonitor` setting could execute an arbitrary hook before the operator had seen anything the session context assembled (project-standards issue [#235](https://github.com/L3DigitalNet/project-standards/issues/235)). Every read now runs with an explicit minimal environment — `PATH` and `HOME` only, so no `GIT_DIR`, `GIT_WORK_TREE`, or `GIT_CONFIG_*` value from the harness can redirect it — plus `-c core.fsmonitor=`, which outranks every configuration file, and `--no-optional-locks`, so the read cannot race a concurrent write. Separately, 1.15 and 1.16 carried the 1.14 launcher binary forward byte for byte, so `session-start --version` kept answering `1.14` on both — the one question the stale-launcher diagnostic exists to answer, answered with a version the consumer never selected (project-standards issue [#229](https://github.com/L3DigitalNet/project-standards/issues/229)). 1.17 is re-linked from its own payload path and reports `agent-handoff session-start 1.17`; a contract test now pins that equality against the catalog's default version. The launcher is also linked with debug symbols stripped (project-standards issue [#228](https://github.com/L3DigitalNet/project-standards/issues/228)), taking it from 3,906,258 to 2,646,142 bytes (−32.3%); `.gopclntab` is retained, so panic traces still carry function names and line numbers. Injected session context is byte-identical to 1.16. Refreshing rewrites the installed hook because its digest moved; no option, template, provider, or contribution changes, so a repository that configures nothing behaves exactly as it did under 1.16 apart from the corrected `--version` answer.

**GitHub Workflow 1.9 → 1.10 hardens `gh-workflow` against content it did not author and evidence it cannot re-check.** All eight fixes trace to one security read and ship together because payload bytes are immutable — every one of them changes the shipped binary (project-standards issue [#234](https://github.com/L3DigitalNet/project-standards/issues/234)). Disposition evidence — the `Final-Disposition:` pull-request comment `close --pr` and the read-only Post-merge gate both trust — is now accepted only when the authenticated actor authored it; through 1.9 any commenting account could pin a permanent disposition conflict or supply an outcome in place of the operator's own `--reason`. Untrusted text is now encoded where the envelope is written rather than in the `summary` and `receipt` renderers, so an issue body, a comment, or a hostile API error body can no longer repaint a terminal through a finding, a step message, or the JSON an agent pipes into a report; live organization-schema text printed by `audit` is encoded too. `merge --auto` now arms GitHub's auto-merge against the head SHA the gate validated, and `ready` re-observes the head immediately before marking a draft ready and refuses one that has moved since — printed as `GHW-PR-READY-HEAD-MOVED` — though GraphQL's ready mutation takes no `expectedHeadOid`, so that one compare-then-act round trip is documented as a residual race rather than claimed closed. `policy.toml` and `org-schema.yaml` are now resolved only up to the enclosing checkout root, never into an ancestor outside it, and a repository derived from `origin` is refused before any write when that remote's host is not the host the tool addresses. A 403 or 429 response carrying rate-limit headers is now waited out with `Retry-After` and retried within a bounded budget, and reported as `ErrRateLimited` — not a credential rejection — when the limit outlasts the retries. The `release` admission class stays declared but unenforced, exactly as in 1.9 (ADR 0031). No option, subcommand, or gate outcome changes, and the rendered `policy.toml` moves only its `package_version` stamp, so refreshing is a version bump: it rewrites the `gh-workflow` binary and that one line on the first reconcile. The binary is separately linked with `-s -w` from 1.10 forward, taking it from 10,432,350 to 7,348,350 bytes (−30%); `make go-check` verifies the stripped bytes against a reproducible rebuild. `gh-workflow land --pr N [--method M]` — a twelfth subcommand collapsing the hand-driven `ready` + `merge` sequence into one transaction with one receipt — ships in 1.10: it advances a `Ready` governing issue, then runs exactly the `ready` and `merge` code paths with the same fresh gates, stops at the first refusal with every completed step on record, and prints the landing-proof command (`--auto` is deliberately not offered).

**A provider child process now receives an allowlisted environment, not the parent's whole one (project-standards issue [#230](https://github.com/L3DigitalNet/project-standards/issues/230)).** This is a producer-side control-plane change, not a package advance, so it applies the moment the tool release updates and is not gated by any catalog refresh. A Python-kind provider previously received a full copy of `os.environ`, so provider bytes that got past payload integrity verification could read `GITHUB_TOKEN`, `BAO_*`, or any other secret the parent process happened to hold. A child now receives exactly `PATH`, `PYTHONPATH` (recomputed from the parent's active `sys.path`, as before), `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `TMPDIR`, `PYTHONDONTWRITEBYTECODE`, and every `COVERAGE_*` variable. A consumer-authored provider that depends on an inherited variable outside that list must have it passed as typed provider input instead, or it now reads unset where it previously read the parent's value.

### What the 5.30.0 defaults rewrite on refresh: seven package cuts

Each paragraph below is one package successor. A repository on a retained predecessor sees the change on its next `reconcile`; none of the seven adds a required option, so a repository that configures nothing new has nothing to decide except where a paragraph says so.

**Project Specification 1.11 → 1.12 rewrites every managed `validate-specs.yml` caller once.** The enabled caller no longer renders `if: ${{ true }}`, which `actionlint` rejects as a constant condition (project-standards issue [#271](https://github.com/L3DigitalNet/project-standards/issues/271)), and every caller now declares `permissions: contents: read`; the reusable job is bounded by `timeout-minutes: 15` (issue [#279](https://github.com/L3DigitalNet/project-standards/issues/279)). A repository with `ci = false` keeps its explicit `if: ${{ false }}` gate. The rewrite happens whatever `runner_labels` holds, and a repository that owns its caller (`workflow_ownership = "consumer-owned"`) keeps its own bytes. If you pin the reusable workflow to a tag or SHA, advance `uses:` and `standards-ref` together; `meta/versioning.md` describes the `@v5` channel and how to freeze it. `workflow_ownership` exists from package 1.3, so a repository still on 1.1 or 1.2 must upgrade first.

**CLI Documentation 1.6 → 1.7 adds `ci.runner_labels`, and re-rendering is required if CI is enabled.** The rendered `cli-docs-check` workflow now declares top-level `permissions: contents: read`, so a workflow published from a 1.6 rendering reports `CLI-DOCS-DRIFT` until you re-render it (project-standards issue [#276](https://github.com/L3DigitalNet/project-standards/issues/276)). The workflow is consumer-owned, not a contribution the tool writes, so no migration edge applies it: re-render and commit. `runner_labels` is optional; the single `ci.runner` string keeps working, an empty list and a null `runner` each mean unset, and setting `runner` together with a non-empty list is an option-validation error. The `runner` string is still evaluated as a GitHub Actions expression, so never reference pull-request-controlled contexts such as `github.head_ref` in it. A repository on the exact V4 legacy workflow keeps it accepted, without the permissions block.

**Agent Handoff 1.17 → 1.18 rebuilds the `session-start` launcher on a patched Go toolchain.** `govulncheck` reported 14 reachable standard-library vulnerabilities, in `net/http`, `crypto/tls`, `crypto/x509`, and `net/textproto`, against the go1.26.6 toolchain the 1.17 launcher was built with; all are fixed between go1.26.9 and go1.26.12. 1.18 is the same Go source, built with the same link flags (`-buildid= -s -w`, so the binary stays stripped and keeps `.gopclntab`), on go1.26.12. Only the compiled bytes and the `--version` stamp (`agent-handoff session-start 1.18`) differ, and the launcher stays 2,646,142 bytes. Injected session context is byte-identical to 1.17. Refreshing rewrites the installed hook because its digest moved; no option, template, provider, or contribution changes, so a repository that configures nothing behaves exactly as it did under 1.17 apart from the `--version` answer.

**Markdown Tooling 1.16 → 1.17 rewrites the managed instruction blocks, and adds one optional option.** Every repository with the Prettier or markdownlint check enabled sees the `markdown-tooling` block in `AGENTS.md` and `CLAUDE.md` gain one paragraph: the local checks read the Git index, so a new or reconciled file counts only once it is staged with `git add` (project-standards issue [#272](https://github.com/L3DigitalNet/project-standards/issues/272)). Stage the reconciled outputs before you verify. The new `prettier_version` option (issue [#260](https://github.com/L3DigitalNet/project-standards/issues/260)) takes an exact Prettier 3 release such as `"3.8.3"`; left at its default `""`, a caller-mode repository's format and lint callers render byte-identical to 1.16. Setting it makes the format caller pass `prettier-version` to the reusable workflow and renders `npx prettier@<version>` in both instruction blocks, so the reusable workflow must already accept that input at the ref your caller uses; publish or re-pin it first. A repository in `self-hosted` mode, or one that owns its format caller, cannot have the selection reach CI and gets the `MT-PRETTIER-VERSION-UNREACHABLE` warning; the installed workflows themselves change once on upgrade, for the 10-minute job timeouts and the new input. Declare every Prettier exclusion as a typed `exclusions` entry; the guide also describes a consumer-owned `.prettierignore` that repeats the format globs to protect editor and manual `prettier --write` runs, which the typed option does not reach (issue [#278](https://github.com/L3DigitalNet/project-standards/issues/278)).

**Markdown Frontmatter 1.15 → 1.16 removes one sentence from the skill's `id` callout.** "Earlier repo-name-prefixed ids no longer pass." described a migration, not the rule the callout states (project-standards issue [#262](https://github.com/L3DigitalNet/project-standards/issues/262)). Refreshing rewrites the two installed skill copies, which are managed whole files, and nothing else: no option, schema, or other wording changes, and a repository that configures nothing needs no action.

**Python Tooling 1.18 → 1.19 aligns the local gate with CI on one pytest selection.** The managed `markers` key now always registers `performance`, and `scripts/check.py`, the VS Code `check` task, and the agent-instructions gate run `pytest -m 'not performance'`, matching the rendered `check.yml` (project-standards issue [#274](https://github.com/L3DigitalNet/project-standards/issues/274)). Reconciling rewrites those units and needs no migration edge; a repository that already declares a `performance` marker keeps its own line as written. **Three consequences to check.** Performance-marked tests leave the main local gate and run only in the optional CI lane or with `uv run pytest -m performance`. A suite that contains only performance tests now exits `5`, because the gate needs at least one test without that marker. And with `ci.performance = false` those tests run in neither managed gate, so enable the lane or run them yourself. Separately, the `PT-DECLARED-ROOT-MISSING` hint no longer implies that an empty test root passes: it clears the warning, but the gate still needs one collected test (project-standards issue [#277](https://github.com/L3DigitalNet/project-standards/issues/277)).

**GitHub Workflow 1.10 → 1.11 corrects `gh-workflow` admission, required-check, disposition, and relayed-text behavior, and some corrections fail a command or block a merge that 1.10 passed.** The binary is rebuilt on go1.26.12, clearing the 14 standard-library vulnerabilities of the 1.10 build. Refreshing rewrites the skill, its references, and both binary copies; the rendered `policy.toml` moves by `package_version` only, and no option changes. `admission` now admits the topic commits a `PR #N` merge commit landed (project-standards issue [#275](https://github.com/L3DigitalNet/project-standards/issues/275)), so a floor you advanced past such a merge can move back, and it states that `admission_floor` is an exclusive lower bound (issue [#273](https://github.com/L3DigitalNet/project-standards/issues/273)). **Check before the first run:** `admission --branch` refuses a revision expression such as `main~1..main` (`GHW-ADMISSION-BRANCH-INVALID`) and a shallow checkout (`GHW-ADMISSION-SHALLOW`), so a CI job on `actions/checkout`'s default depth needs `fetch-depth: 0`; a repeated `PR #N` trailer, and online a pull request merged into an ungoverned branch or a GitHub answer about a different pull request, are new findings. The Merge gate now blocks on a failing commit status that shares a required check's name, on `workflow_dispatch`-only evidence, and on a non-success run it cannot classify (`GHW-PR-MERGE-CHECK-AMBIGUOUS`), and a 404 or incomplete evidence read exits 3 instead of reading as no evidence (issue [#261](https://github.com/L3DigitalNet/project-standards/issues/261)). A `Final-Disposition:` comment counts only as its first two lines (issue [#264](https://github.com/L3DigitalNet/project-standards/issues/264)). An issue whose state, Issue Type, or field values carry control characters or exceed their display budget makes `check --issue`, `close`, `reopen`, `merge`, `land`, and `close --pr` exit 3 until the value is corrected on GitHub (issue [#265](https://github.com/L3DigitalNet/project-standards/issues/265)). The package README records the residuals accepted for single-operator, personal-token use (issue [#254](https://github.com/L3DigitalNet/project-standards/issues/254)).

### What the 5.31.0 defaults rewrite on refresh: Agent Handoff 1.19 and GitHub Workflow 1.12

Neither cut adds an option, and there is nothing to decide.

**Agent Handoff 1.18 → 1.19** replaces the installed `session-start` launcher, whose version stamp changed. The injected session context is identical to 1.18.

**GitHub Workflow 1.11 → 1.12** rewrites the managed instruction block, which now names `land` and no longer states a wrong subcommand count (project-standards issue [#299](https://github.com/L3DigitalNet/project-standards/issues/299)), and replaces both installed copies of `SKILL.md` and the `gh-workflow` binary.

Both add support for the opt-in setting described next.

### What the first release after 5.31.0 rewrites on refresh: shorter agent instructions

Four package cuts reduce the text that every agent session loads ([#309](https://github.com/L3DigitalNet/project-standards/issues/309)). None adds a required option. Refreshing rewrites the `python-tooling`, `markdown-tooling`, `markdown-frontmatter`, and `agent-handoff` blocks in `AGENTS.md`, and in `CLAUDE.md` where you use it. Each block is now at most 500 bytes.

**Python Tooling 1.19 → 1.20** replaces the command list in the block with one command, `uv run python scripts/check.py`. The script gains `--fix`, and the VS Code `fix` task uses it.

- `--fix` runs `ruff check --fix` and then `ruff format`. It exits non-zero when findings remain, and it does not run the gate.
- With `script_ownership = "consumer-owned"`, reconcile also creates `.standards/packages/python-tooling/check.py`, and the block names that file. Your `scripts/check.py` stays as it is. If agents should run your script instead, say so in your own part of `AGENTS.md`.

**Markdown Tooling 1.17 → 1.18** creates `.standards/packages/markdown-tooling/check.mjs`, unless you disabled both `lint` and `format`, and replaces the command pipelines in the block with it. It checks the same files.

- If your scripts, hooks, or CI jobs copied the old pipelines, replace them with `node .standards/packages/markdown-tooling/check.mjs`. It exits `1` for findings and `2` for errors, where the pipelines exited `123` for both.
- It fails when Git cannot list the files. The pipelines passed in that case.
- `--fix` runs Prettier and needs `format`. Review the diff, because formatting can change text.

**Markdown Frontmatter 1.16 → 1.17** shortens the block to a pointer to the packaged skill and the validation command. The rules it repeated are in the skill.

**Agent Handoff 1.19 → 1.20** replaces the installed `session-start` launcher, which now lists the handoff documents on one line, before the state instead of after the working tree. With automatic startup the block no longer asks agents to load the skill at session startup; manual startup keeps that instruction. Both skill copies change with it.

After the refresh, check the instructions you wrote yourself:

- Text that refers to the old command lists, such as "rerun the gate's `ruff format` without `--check`", no longer has anything to point at. Name the scripts instead.
- If you set `agent_instructions.include_fix_commands = false` only to keep the Python block short, remove it. The fix is now one short clause, `--fix`.

If you pin one of these packages, raise the pin to get the shorter block.

### Moving to `AGENTS.md` as the only instruction file

This is opt-in, and nothing changes until you set it. From 5.31.0, `instruction_files = "agents-md"` in the `[project_standards]` header sends every managed instruction block to `AGENTS.md` and stops contributing to `CLAUDE.md`. Claude Code reads `AGENTS.md` natively from 2.1.277, but only where no `CLAUDE.md` exists.

- Update `project-standards` everywhere the repository is reconciled or validated first. The key needs `schema_version = "1.2"`, which older releases reject.
- If you pin Agent Handoff or GitHub Workflow, move to 1.19 and 1.12 or later first. An older pin makes `reconcile --apply` fail with `CP-VERIFY` after it has written the files; raising the pin and applying again completes the change.
- Text of your own in `CLAUDE.md` blocks the change with `CP-INSTRUCTION-FILE-SHADOWED` until you move it.

[The usage guide](docs/usage.md#use-agentsmd-as-the-only-instruction-file) has the steps.

### Comments inside managed TOML regions

Consumer comments attached to a managed `pyproject.toml` unit survive a rewrite. When an apply re-renders a managed table, keyed-set entry, or key, comments found in the rewritten region — inside a multi-line array, trailing an owned line, or on their own line between owned lines — are re-emitted directly above the statement with the same key or table in the new rendering; a comment whose key no longer exists moves above the rewritten unit. Rewrites consume the old region completely, so they leave no stray blank lines, and a follow-up `reconcile --check` stays a no-op. The rendered layout of the managed unit itself (line breaks, indentation, entry order) belongs to the package, so annotate managed regions with comment lines rather than relying on a specific array layout.

## Verify

Run the repository's own checks plus the generic control-plane gates:

```bash
project-standards reconcile --check
project-standards validate
project-standards standards list
git diff --check
```

A second reconciliation must be a no-op. Package-specific adoption guides list their additional verification and troubleshooting commands.

## Rollback

Before successful apply, rollback is simply no action: preview writes nothing, and a failed apply preserves a recoverable authority state.

After successful apply, do not recreate `.project-standards.yml` beside `.standards/`; that is rejected dual authority. Revert the complete migration commit or replay a reviewed reverse patch that restores the legacy config, package locks, and artifacts together, then re-pin the v4 tool/workflows. Validate the restored V4 state before deleting the migration branch.
