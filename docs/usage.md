---
schema_version: '1.1'
id: 'reference-u6b3wn-project-standards-cli-usage'
title: 'project-standards CLI Usage Reference'
description: 'Canonical man-style usage reference for the project-standards command and the six standalone console scripts it ships.'
doc_type: 'reference'
status: 'active'
created: '2026-07-07'
updated: '2026-12-25'
reviewed: '2026-08-11'
owner: ''
consumer: 'mix'
tags:
  - 'cli'
  - 'usage'
  - 'reference'
aliases:
  - 'project-standards-usage'
related:
  - 'standards/cli-documentation/versions/1.7/README.md'
source: []
confidence: 'high'
visibility: 'public'
license: null
---

# project-standards

## NAME

`project-standards` — validate and author standards packages, work with project specs, materialize packaged standards, and maintain Agent Handoff repositories.

## SYNOPSIS

```text
project-standards <command> [<args>...]
project-standards validate [<file>...] [--config <path>] [--schema <path>] [--glob <pattern>] [--no-require-frontmatter] [--quiet]
project-standards fix [<file>...] [--config <path>] [--schema <path>] [--glob <pattern>] [--no-require-frontmatter] [--quiet]
project-standards init --catalog <major> [--migrate [--apply]] [--repo <dir>] [--json]
project-standards reconcile [--check | --apply] [--allow-major <standard>@<major>]... [--repair-state] [--repo <dir>] [--json]
project-standards reconcile --restore-managed <path> [--apply] [--repo <dir>] [--json]
project-standards render <standard-id> <provider-id> [--repo <dir>] [--json]
project-standards mcp [--root-boundary <dir>]
project-standards adopt <standard>... [--dest <dir>] [--force] [--dry-run]
project-standards adopt agent-handoff [<standard>...] [--dest <dir> | --repo <dir>] (--manual | --harness {claude-code | codex}...) [--force] [--dry-run] [--json]
project-standards list [--json]
project-standards spec <verb> [<args>...]
project-standards standards <verb> [<args>...]
project-standards packages <verb> [<args>...]
project-standards agent-handoff <verb> [<args>...]
project-standards {--help | --version}
```

## DESCRIPTION

`project-standards` is the unified command-line surface for this repository's tooling. It exposes 35 leaf commands under one entry point: two frontmatter operations (`validate`, `fix`), 5 control/adoption operations (`init`, `reconcile`, `render`, `adopt`, `list`), the `mcp` server, twelve `standards` operations, one repository-only `packages` release check, seven `spec` verbs, and seven `agent-handoff` verbs.

Under unified authority, `validate` and `fix` invoke the provider selected by the applied Markdown Frontmatter package. Read-only validation consumes one immutable file snapshot; `fix` applies only the provider's typed plan through the platform executor and then revalidates. After `project-standards fix`, run `project-standards reconcile --check`, review the digest-only plan, and run `project-standards reconcile --apply` before the final `project-standards validate`. The standalone schema, ID, reference, ID-fix, and format-write surfaces use the same selected payload while retaining their narrower output contracts. In v5 legacy-only repositories, these commands warn and retain the local validator sequence as a bounded compatibility path. The six standalone console-script names documented under [Standalone commands](#standalone-commands) remain installed for scripting and back-compatibility.

Profile selection (recorded adopter judgment, per the CLI Documentation Standard §3): **Packaged** — 34 leaf commands plus the `spec`, `standards`, `packages`, and `agent-handoff` group overviews, documented on this single page because the group nesting stays navigable at this command count. The deep profile's generated per-command pages are not warranted here.

Except for `mcp`, output goes to standard output for success and results; validation violations, notes, and error summaries go to standard error. The MCP server reserves standard output for JSON-RPC protocol frames and writes diagnostics to standard error. There is no interactive prompt; commands are non-interactive, while `mcp` serves client protocol requests on standard input after its launch arguments are parsed.

`--version` is recognized only as the **first** argument (`project-standards --version`). The control-plane commands (`init`, `reconcile`, and `render`), `validate`, `fix`, `spec`, `standards`, `packages`, `agent-handoff`, and specialized Agent Handoff adoption are dispatched before the top-level argument parser runs. A `--version` placed after one of those commands belongs to the dispatched command rather than the top level — see [NOTES](#notes).

## OPTIONS

### Global options

- **`-h`, `--help`** — Show help for the tool or the named subcommand and exit 0. Available on every command and subcommand.
- **`--version`** — Print `project-standards <version>` and exit 0. Recognized only as the first argument (see [NOTES](#notes)). Scope: top-level dispatcher.

Each leaf command is documented below with its own synopsis, options, and exit status. Every `[project.scripts]` key is a public command.

### `validate`

Validate schema, ID format, and opt-in cross-file references over the configured file set, plus ADR structure when the ADR package is enabled. Unified repositories use the exact applied package provider and effective options; v5 legacy-only repositories run `validate-frontmatter`, `validate-id`, and `validate-references` and return their worst exit code.

`validate` is the command that enforces the ADR package's `require_sections` and `validate_amendments` options; `reconcile --check` checks control-plane state only and passes on an ADR missing required sections. Under unified authority the document checks run as follows: with Markdown Frontmatter enabled, its provider runs and, when `adr` is also enabled, the ADR provider runs over the same file snapshot; with `adr` enabled but Markdown Frontmatter not, the ADR provider runs alone over the default `README.md` and `docs/**/*.md` set (or the given files and `--glob`); with neither enabled, only the control-plane check below runs. No other package contributes document checks to `validate`. Run it in CI alongside `reconcile --check` whenever `adr` is enabled.

```text
project-standards validate [<file>...] [--config <path>] [--schema <path>] [--glob <pattern>] [--no-require-frontmatter] [--quiet]
```

Options (the selected provider and legacy fallback accept the same surface):

- **`<file>...`** — Zero or more Markdown files to validate. With no files, globs, or config includes, the underlying validators default to all `**/*.md` under the current directory.
- **`--config <path>`** — Explicit legacy/debug config path. Unified authority resolves from `.standards/config.toml` by repository root and rejects this override; a path that does not exist is an operator error (exit 2).
- **`--schema <path>`** — Custom JSON Schema to validate against. Frontmatter-only, and it also causes `validate-id` to skip (a custom schema may use a different id convention). Environment/config interaction: overrides the config's `markdown.frontmatter.schema`.
- **`--glob <pattern>`** — Glob (relative to the current directory) to validate instead of the config include list; combines with explicit `<file>` arguments. Note: this scopes `validate-frontmatter` and `validate-id`, but `validate-references` ignores it and always indexes the full configured set (see [NOTES](#notes)).
- **`--no-require-frontmatter`** — Do not fail files that have no frontmatter block. Frontmatter-only; no effect on the id or reference passes.
- **`-q`, `--quiet`** — Suppress per-file success output. Exit code is unaffected.

When `.standards/` exists, `validate` also checks unified desired, applied, catalog, and artifact state without writing. Drift or dual authority exits 1. A legacy-only `.project-standards.yml` remains readable in V5 but emits a migration warning.

Exit status: `0` all valid · `1` validation or control-plane findings · `2` operator error (missing config, bad schema, registry problem).

### `fix`

Under unified authority, request one complete format-and-ID mutation plan from the selected package, apply it through the platform executor, then revalidate against the same provider contract (references included). The v5 legacy-only fallback retains the `format-frontmatter --write` plus `validate-id --fix` sequence.

```text
project-standards fix [<file>...] [--config <path>] [--schema <path>] [--glob <pattern>] [--no-require-frontmatter] [--quiet]
```

Options:

- **`<file>...`** — Markdown files to fix. Omit to use the config include list.
- **`--config <path>`** — Explicit legacy/debug config path. Unified authority resolves from `.standards/config.toml` and rejects this override; a non-existent path exits 2.
- **`--schema <path>`** — Custom JSON Schema override. Because the bundled formatter and ID rules are undefined for a custom schema, `fix` reports the skip and exits 0 without changing files.
- **`--glob <pattern>`** — Glob to select files instead of the include list; combines with explicit `<file>` arguments. Forwarded to each stage.
- **`--no-require-frontmatter`** — Do not require a frontmatter block when the post-fix validation runs. The fix itself still scaffolds schema-valid metadata, including an ID, for a selected document that has no frontmatter.
- **`-q`, `--quiet`** — Suppress per-file output.

Safety: `fix` writes to disk (frontmatter reformatting and id rewrites are in-place, atomic, mode-preserving). It skips entirely, with a note on standard error and exit 0, when a custom schema is in use (via `--schema <path>` or a selected package/legacy config schema path) — custom-schema repos own their own id and format conventions.

In a unified repository, review the fix, run `project-standards reconcile --check`, review the digest-only plan, and run `project-standards reconcile --apply` before the final `project-standards validate`. A fix can change a file whose digest is recorded in the central lock; validating against the old lock correctly reports `CP-DRIFT`.

Exit status: `0` success (or skipped under a custom schema) · `1` findings remain after the fix · `2` operator error (missing/broken config).

### `init`

Create the neutral `.standards/` scaffold for one catalog major, or preview/apply one complete migration from legacy authority. Plain initialization creates only `config.toml`, `catalog.toml`, and `lock.toml`, with no enabled standards.

```text
project-standards init --catalog <major> [--migrate [--apply]] [--repo <dir>] [--json]
```

Options:

- **`--catalog <major>`** — Positive catalog major supplied by the installed distribution. Required.
- **`--migrate`** — Inspect `.project-standards.yml`, registered legacy artifacts, and package-specific provenance; emit one deterministic migration report and reconciliation plan without writing.
- **`--apply`** — Apply the exact migration planned from the current bytes. Requires `--migrate`; a blocked or ambiguous report is never partially applied.
- **`--repo <dir>`** — Repository to initialize. Default: current directory.
- **`--json`** — In plain-init mode, emit the created/idempotent state and exact three-file inventory. In migration mode, emit the complete package reports, findings, reconciliation plan, and apply result without proposed file content.

Always run migration preview first, resolve every unknown version, modified signature, overlapping claim, or unclassified artifact, and rerun the preview against unchanged bytes before apply. Error findings block apply; `CP-MIGRATION-BOUNDED-TAKEOVER` is a warning that records preserved consumer-modified content at a bounded-managed target and does not block. [UPGRADING.md](../UPGRADING.md#resolve-common-preview-findings) documents common preview findings and their resolutions; for any other code, follow the emitted path, identity, and hint. Apply stages the unified files and package outputs, verifies the complete state, publishes the central lock, and only then retires `.project-standards.yml` and recognized package locks. A stale preview or failed verification preserves recoverable legacy authority.

Migration preview exits `0` when the emitted plan is applicable with no error findings — ready to apply — and `1` when the plan is blocked; the JSON `ok` and `applicable` fields carry the same readiness signal as the exit code. Supplying `--apply` to a blocked plan emits the same plan and findings without writing and exits `1`; it is not a partial apply. Human findings include their severity, path, semantic identity, and remediation hint. JSON preview is the stable machine-readable form. Neither form publishes proposed file content; inspect the reviewed post-apply diff before committing.

The command is idempotent only when all three existing files describe the same neutral state or the requested migration is already complete. Plain init refuses legacy YAML, partial state, symlinks, or different content. During v5, legacy-only validation remains a warned read-only compatibility path; v6 removes that fallback, so migration is the required upgrade boundary.

Exit status: `0` plain init succeeded, migration already complete, migration apply succeeded, or the preview plan is applicable and error-free · `1` migration preview is blocked by error findings, apply was refused, or apply failed · `2` invalid arguments, unsafe paths, unavailable catalog, unsupported authority state, or inconsistent existing state.

### `reconcile`

Build one complete plan from `.standards/config.toml`, the committed catalog and lock, installed package payloads, and live repository content. Planning and checking are read-only. Only `--apply` publishes a conflict-free plan, runs read-only verification providers, and replaces the central lock last.

When the installed tool carries a newer compatible snapshot of the same configured catalog major, the plan includes a catalog refresh. Compatible `latest` selections may advance; exact pins, package options, accepted-major tracks, referenced extensions, and unrelated files remain unchanged. An older tool, unavailable pin/track, incompatible default change, or catalog-major mismatch refuses refresh. The default preview lists each advancing selection as `<standard> <previous> -> <current>` indented under the refresh line, the same facts `--json` reports as `catalog_refresh.affected_selections`, so the pre-apply review sees which resolved package versions move and not only the release number.

```text
project-standards reconcile [--check | --apply] [--allow-major <standard>@<major>]... [--repair-state] [--repo <dir>] [--json]
project-standards reconcile --restore-managed <path> [--apply] [--repo <dir>] [--json]
```

Options:

- **`--check`** — Report pending mutations, lock changes, or conflicts without writing. Mutually exclusive with `--apply`.
- **`--apply`** — Apply the current conflict-free plan. The executor rechecks each precondition and does not retry automatically.
- **`--restore-managed <path>`** — Preview restoration of one exact, repo-relative non-glob target. It is available only for an exclusively managed whole file with exact authoritative lock evidence. Preview is non-mutating and reports the target, owner, current digest (or `absent`), lock digest, desired digest, action, and exact apply command. Add `--apply` to perform the revalidated restore; `noop` writes nothing and the command never creates a parent directory. This mode cannot be combined with `--check`, `--repair-state`, or `--allow-major`, and is separate from incomplete-state recovery. Output contains structural evidence only, never file content.
- **`--allow-major <standard>@<major>`** — Authorize one exact package and target major for this invocation. Repeat for independent authorizations.
- **`--repair-state`** — Preview a sanctioned missing-catalog or missing-lock recovery. Recovery writes require both this flag and `--apply`. Missing user config is never inferred.
- **`--repo <dir>`** — Repository to reconcile. Default: current directory.
- **`--json`** — Emit stable plan, action, finding, recovery, or apply fields without proposed file content. The top-level `ok` and `drift` fields are defined below; they are two separate signals.

The default mode displays the plan. Exit 1 means drift, a conflict, an authorization refusal, or a recoverable apply failure — including a conflict-free plan that is only waiting for `--apply`, which the default preview and `--check` both report as exit 1 with no finding. Exit 2 means the command or control authority is invalid.

Plan JSON — the default preview, `--check`, and an `--apply` refused because the plan has error findings — carries these top-level fields:

- **`ok`** — `true` exactly when the plan has no error-severity finding; it equals `plan.applicable`, and warnings never clear it. It says nothing about pending work: a plan with pending creations and no conflict reports `"ok": true`.
- **`drift`** — `true` when the plan contains a `create`, `update`, or `remove` action, or would change the central lock.

The exit status is the readiness signal, and `drift` mirrors it for a conflict-free plan: exit `0` only when `drift` is `false` and `ok` is `true`, otherwise `1`. A preview reporting `"ok": true, "drift": true` with exit `1` is an applicable plan that has not been applied — run `reconcile --apply`, do not treat it as reconciled. This deliberately differs from [`init --migrate --json`](#init), where `ok` is the readiness signal; for `reconcile`, read `drift` or the exit status, never `ok` alone. An authorization refusal reports `"ok": false, "drift": true`. An executed `--apply` emits the apply object instead, where `ok` equals `success` and there is no `drift` field; the other error shapes (exit `2`, busy lock) carry `"ok": false` with `code` and `error`.

Plan verbs are `create`, `adopt`, `update`, `remove`, `preserve`, and `no-op`. `preserve` means the observed consumer bytes remain unchanged. An edit to an already-created create-only scaffold is consumer state and does not churn its locked installation evidence. A genuine lock-metadata-only change still exits 1 even when no target mutation is listed; human output identifies the lock path and the required reconcile apply. A clean `validate` is silent, while a clean `reconcile` prints its explicit reconciled-state confirmation.

Exit status: `0` reconciled or apply succeeded · `1` drift (pending mutations or a lock change, even with no finding)/error findings/apply failure · `2` invocation, authority, package, or filesystem boundary error.

Every finding, refusal, and apply failure carries a stable `CP-` diagnostic code, in human output and as the `code` field under `--json`. [`docs/reference/control-plane-diagnostics.md`](reference/control-plane-diagnostics.md) documents the complete vocabulary — each code's meaning, the condition that raises it, and its remediation — for `reconcile`, `init`, `render`, managed restore, and sanctioned recovery.

#### Use `AGENTS.md` as the only instruction file

By default each package writes its instruction block to the file its harness reads: `AGENTS.md`, `CLAUDE.md`, or both. A repository can send every block to `AGENTS.md` instead:

```toml
[project_standards]
schema_version = "1.2"
catalog = "5"
instruction_files = "agents-md"
```

Claude Code reads `AGENTS.md` natively from 2.1.277, but only where no `CLAUDE.md`, `.claude/CLAUDE.md`, or `CLAUDE.local.md` exists in the working directory or above it. To switch an existing repository:

1. Search the repository for code that reads the root `CLAUDE.md`, such as gate runners, session hooks and tests, and for documents that link to it. Change those in the same commit.
2. Move your own text from `CLAUDE.md` to `AGENTS.md`, outside the managed blocks. Leave the managed blocks in `CLAUDE.md` alone, and delete an `@AGENTS.md` line if there is one.
3. Set the two keys above. Keep any other key in the header, such as `role`.
4. Run `project-standards reconcile` and review the plan, then run it with `--apply`. Reconcile removes the blocks from `CLAUDE.md` and deletes the file.
5. Start a new Claude Code session and check with `/memory` that `AGENTS.md` is listed.

If text of your own is still in `CLAUDE.md`, or `.claude/CLAUDE.md` exists, the plan stops with `CP-INSTRUCTION-FILE-SHADOWED` and changes nothing. `CLAUDE.local.md` only produces a warning, but it hides `AGENTS.md` for whoever has it. A `CLAUDE.md` in a subdirectory is not checked, but a session started there does not see the root `AGENTS.md`. Rename such files to `AGENTS.md` too; where Markdown Frontmatter is enabled, add `**/AGENTS.md` to its `exclude` list. Hooks and skills are not affected by this setting.

The setting needs Agent Handoff 1.19 and GitHub Workflow 1.12 or later where those packages are pinned. With an older pin the preview looks normal, but `--apply` writes the files and then fails with `CP-VERIFY`. Raise the pin and run `--apply` again to finish the change.

Where CLI Documentation is enabled, run `reconcile --apply` again after editing the usage index, or `--check` reports drift.

To go back, remove `instruction_files` and reconcile; `CLAUDE.md` is created again with its managed blocks.

### `render`

Render content from one enabled package's manifest-declared `render` provider. The command resolves the selected package and its effective configuration without building a reconciliation plan or resolving referenced-input files. This permits bootstrapping a consumer-owned file that the selected configuration names but that does not exist yet.

```text
project-standards render <standard-id> <provider-id> [--repo <dir>] [--json]
```

Arguments and options:

- **`<standard-id>`** — Enabled standard whose selected payload declares the provider. Required.
- **`<provider-id>`** — Provider declared by that exact selected payload with the `render` operation. Required.
- **`--repo <dir>`** — Initialized repository whose selected package state supplies the provider configuration. Default: current directory.
- **`--json`** — Emit `{ok, standard_id, provider_id, content}` instead of the raw rendered content.

`render` writes rendered bytes only to standard output through its public interface and has no destination or output-path option. The provider contract forbids repository writes, and installed provider resources are integrity-verified. The runner rechecks declared live snapshot targets and refuses detected changes, but it is not an operating-system sandbox and cannot detect a write to an undeclared path. A detected provider mutation is an integrity incident, not an automatic rollback; inspect and restore any affected path before continuing.

To create a consumer-owned file, render first to an external scratch file, review and validate those complete bytes, and then publish with a no-clobber redirection. Shell redirection is the explicit consumer-owned materialization step:

```bash
set -euo pipefail
workflow_path=.github/workflows/cli-docs-check.yml
scratch=$(mktemp "${TMPDIR:-/tmp}/cli-docs-check.XXXXXX")
trap 'rm -f -- "$scratch"' EXIT
project-standards render cli-documentation render-workflow --repo . >"$scratch"
less "$scratch"
actionlint "$scratch"
mkdir -p "$(dirname "$workflow_path")"
(set -o noclobber; cat -- "$scratch" >"$workflow_path")
```

If rendering or validation fails, `set -e` stops before publication and the trap removes the scratch file. If the destination already exists, Bash's `noclobber` open fails without truncating or overwriting the consumer file. The bounded provider runner also rejects an undeclared provider, a non-render operation, or a payload-selection mismatch.

Exit status: `0` content rendered · `1` another standards operation holds the repository lock · `2` invalid arguments, uninitialized or disabled state, unavailable package/provider, provider refusal, or non-UTF-8 content.

### `mcp`

Serve the installed Catalog 5 standards over local stdio through the Model Context Protocol. The server is read-only: it exposes resources and six read-only tools, never applies a plan, and never infers a repository from its working directory. See [`docs/mcp-server.md`](mcp-server.md) for client configuration, the complete resource and tool schemas, security rules, and troubleshooting.

```text
project-standards mcp [--root-boundary <dir>]
```

Options:

- **`--root-boundary <dir>`** — Optional existing absolute directory that narrows the roots repository-scoped MCP tools may inspect. It never supplies a tool's required explicit `repo_root` argument and never widens access.

The server writes only JSON-RPC protocol messages to standard output after it starts; launch refusals, warnings, and logs go to standard error. It runs until the client closes standard input. There are no `--repo`, server-name, or server-version launch options: each repository-scoped tool receives its absolute `repo_root` in the MCP request.

Exit status: `0` normal server shutdown after standard input closes · `1` structured launch refusal (invalid boundary or invalid installed distribution/catalog) · `2` invalid command-line arguments.

### `adopt`

Compatibility command for existing adoption scripts. It emits a V5 deprecation notice on every invocation.

For every current consumer package in catalog 5, the command wraps initialization, desired-state enablement, and `reconcile --apply`. The V1 bundle path remains only as a v5 compatibility implementation for non-catalog historical surfaces and is removed with the v6 legacy gate. V5 routing never honors `--force`; reconciliation conflicts remain authoritative.

```text
project-standards adopt <standard>... [--dest <dir>] [--force] [--dry-run]
project-standards adopt agent-handoff [<standard>...] [--dest <dir>] (--manual | --harness {claude-code | codex}...) [--force] [--dry-run] [--json]
```

Options:

- **`<standard>...`** — One or more standard ids to adopt (for example `markdown-frontmatter`, `python-tooling`, `markdown-tooling`, `adr`, `cli-documentation`, `agent-handoff`). Required.
- **`--dest <dir>`, `--repo <dir>`** — Destination directory to write artifacts into. `--repo` is the Agent Handoff compatibility alias. Default: the current directory. Must already exist unless `--dry-run` is given (a non-existent destination without `--dry-run` exits 2).
- **`--force`** — Overwrite existing managed files that would otherwise be skipped. Create-only artifacts remain skipped. Safety: destructive for generic managed files — prefer `--dry-run` first.
- **`--dry-run`** — Show what the V1 bundle path would write without changing files. For a V5-advertised package, use explicit `init`, `standards enable`, and `reconcile` preview instead; the wrapper refuses V5 `--dry-run` so it cannot create the initial scaffold during a nominally read-only call.
- **`--manual`** — Agent Handoff only. Select manual startup and declare no automatic harness. Mutually exclusive with `--harness`; one selection is required.
- **`--harness {claude-code | codex}`** — Agent Handoff only. Select an automatic startup profile. Repeat for both harnesses. Values must be unique; mutually exclusive with `--manual`.
- **`--json`** — Agent Handoff only. Emit the aggregate plan/report schema instead of human-readable changes.

Exit status: `0` success · `1` a file write failed · `2` invalid invocation, non-directory `--dest`, or registry/bundle drift · `3` a standard's bundle manifest is missing or malformed.

For a catalog-5 Agent Handoff selection, the wrapper preserves consumer knowledge and publishes ownership in the central `.standards/lock.toml` last; successful legacy migration retires the package-specific manifest. Only the retained V1 fallback writes its package provenance lock last. Another standard may share the same invocation and aggregate plan.

### `list`

List standards that have V1 packaged adopt artifacts. This v5 compatibility command emits a deprecation notice and is removed with the v6 fallback. Use `project-standards standards list` for the complete installed V5 catalog inventory.

```text
project-standards list [--json]
```

Options:

- **`--json`** — Emit the standards, their contract versions, and their artifacts as a JSON array instead of the default human-readable listing. Default: off (text).

Exit status: `0` success · `2` registry/bundle drift · `3` a bundle manifest is missing or malformed.

### `agent-handoff`

Command group for validating and maintaining an Agent Handoff repository. Unified authority routes whichever Agent Handoff package `.standards/config.toml` selects; when unified state is absent, the command emits the V5 migration warning and uses the packaged V1 provider fallback. Running the group with no verb or with `--help` prints the group help and exits 0; an unknown verb exits 2.

```text
project-standards agent-handoff {validate | drift-check | size-report | shape-check | legacy-report | upgrade | delta} [--repo <dir>] [--json]
```

All verbs accept **`--repo <dir>`** (default: current directory). Read-only reports accept **`--json`**. `validate`, `size-report`, and `shape-check` additionally accept **`--since <ref>`**, which keeps a `warning`-severity, line-anchored finding only when its line was added relative to `<ref>`; `error` findings and document-level findings (no line number) are never suppressed by a baseline, and an unresolvable `<ref>` exits `2`. JSON output gains an optional `baseline` object describing the ref, its resolved commit, and the count suppressed. `validate` also accepts **`--view {full,size,shape}`** (default: `full`); `size-report` and `shape-check` are convenience entry points for its `size` and `shape` views. `upgrade` additionally accepts **`--dry-run`**. `delta` additionally requires **`--since <ref>`**.

| Verb | Purpose |
| --- | --- |
| `validate` | Accumulate layout, config, integration, artifact, provenance, reference, size, shape, and credential findings |
| `drift-check` | Report only standard-owned artifact, integration, and provenance drift |
| `size-report` | Project UTF-8 byte targets and hard caps into the common finding schema |
| `shape-check` | Project fatal eager-document and advisory lazy-document shape rules |
| `legacy-report` | Detect recognized and unclassified repo-local historical evidence without mutation |
| `upgrade` | Preview or apply a provenance-guarded refresh of standard-owned artifacts |
| `delta` | Report the session's Git delta since `<ref>`: commits, changed paths, issue references, and uncommitted changes |

Exit status: `0` clean/success · `1` findings or recoverable apply failure · `2` usage/config error · `3` package/provider prerequisite or internal failure.

`legacy-report` is the report-only exception: a successfully emitted inventory exits `0` even when it contains findings. Human and JSON output retain every finding; `validate` and `drift-check` continue to exit `1` when their findings require failure.

`legacy-report` is also the only verb that answers before the package is selected. The inventory is computed from repository bytes, so it resolves the installed catalog's default payload — the version `version = "latest"` would pick — discloses that basis on stderr, and writes and locks nothing. The other verbs report on units an unselected package owns none of, so they still exit `3` rather than returning a green report that would be a false negative.

`validate` and `drift-check` additionally probe the interpreter a pre-1.8 selection's launcher would resolve, because those payloads register `session_start.py` by bare path and its `#!/usr/bin/env python3` shebang picks whatever is first on `PATH`. Where that is a policy shim, a missing interpreter, or one below 3.14, SessionStart injects nothing while every managed byte still matches; the probe emits `AH-LAUNCHER-INTERPRETER` and directs an upgrade to 1.10 or newer, which has no interpreter prerequisite. It never prescribes editing the managed hook or its registration — both are centrally locked, so such an edit would be reported as drift.

### `agent-handoff validate`

Under unified authority, validate the complete selected Agent Handoff repository contract without writing files. Legacy-only repositories use the warned V1 provider fallback.

```text
project-standards agent-handoff validate [--repo <dir>] [--json] [--view {full,size,shape}] [--since <ref>]
```

With `--since <ref>`, a `warning`-severity finding is kept only when its line was added relative to `<ref>`; errors and document-level findings are never suppressed, and an unresolvable `<ref>` exits `2`. `--json` output gains an optional `baseline` object when `--since` is given.

### `agent-handoff drift-check`

Report only standard-owned skill, hook, integration, and provenance drift.

```text
project-standards agent-handoff drift-check [--repo <dir>] [--json]
```

### `agent-handoff size-report`

Report configured UTF-8 byte targets and hard caps through the common finding schema.

```text
project-standards agent-handoff size-report [--repo <dir>] [--json] [--since <ref>]
```

With `--since <ref>`, a `warning`-severity finding is kept only when its line was added relative to `<ref>`; errors and document-level findings are never suppressed, and an unresolvable `<ref>` exits `2`. `--json` output gains an optional `baseline` object when `--since` is given.

### `agent-handoff shape-check`

Report eager and lazy document-shape findings without other conformance checks.

```text
project-standards agent-handoff shape-check [--repo <dir>] [--json] [--since <ref>]
```

With `--since <ref>`, a `warning`-severity finding is kept only when its line was added relative to `<ref>`; errors and document-level findings are never suppressed, and an unresolvable `<ref>` exits `2`. `--json` output gains an optional `baseline` object when `--since` is given.

### `agent-handoff legacy-report`

Detect recognized and unclassified historical repository evidence without mutation or outside-repository inspection.

```text
project-standards agent-handoff legacy-report [--repo <dir>] [--json]
```

### `agent-handoff upgrade`

Preview or apply a provenance-guarded refresh of standard-owned artifacts. Existing consumer knowledge is never overwritten.

```text
project-standards agent-handoff upgrade [--repo <dir>] [--dry-run] [--json]
```

### `agent-handoff delta`

Report the session's Git delta since `<ref>`, for handoff closeout: commits in `<ref>..HEAD`, changed paths grouped as handoff documents, other docs, and code/other, deduplicated `#NNN` and `owner/repo#NNN` issue references collected from commit subjects and bodies, and the uncommitted working-tree remainder. An empty delta (no commits, no uncommitted changes) exits `0`; an unresolvable `<ref>` exits `2`.

```text
project-standards agent-handoff delta [--repo <dir>] --since <ref> [--json]
```

### `standards`

Command group for V5 catalog selection plus V1 graph/catalog maintenance and V2 package authoring. Running `project-standards standards` with no verb prints usage to standard error and exits 2; `project-standards standards --help` prints usage and exits 0.

```text
project-standards standards {list | show | enable | disable | version | validate-graph | render-catalog | cut-successor | validate-packages | render-consumer-catalog | generate-package-schemas | sync-payload-projection} [<args>...]
```

There are no group-level options other than `-h` / `--help`; each verb defines its own flags. An unrecognized verb exits 2.

Exit status: `0` inspection/edit succeeded · `1` another standards operation holds the repository lock · `2` invalid invocation, unknown or non-selectable standard, unavailable version, or unsafe control state.

### `standards list`

List the complete committed catalog with desired and applied summaries.

```text
project-standards standards list [--repo <dir>] [--json]
```

Text output includes selection availability, advertised versions, the default, desired selector, and applied version. Use `standards show <standard>` for its configuration-path facts, or `standards list --json` for the complete machine-readable inventory.

When the installed release differs from the release the committed catalog records, both `list` and `show` print a `note:` line on **stderr** naming the two releases and warning that a package default may advance on `reconcile --apply`. The basis they read is the committed catalog either way; stdout is unchanged, in human and `--json` form alike, and an installation that cannot be identified prints no note rather than failing the inspection.

### `standards show`

Show catalog, desired, applied, and configuration-path facts for one standard.

```text
project-standards standards show <standard> [--repo <dir>] [--json]
```

### `standards enable`

Enable a consumer-selectable standard and optionally set its desired selector. This edits only `.standards/config.toml`.

```text
project-standards standards enable <standard> [--version <latest|major.minor>] [--repo <dir>] [--json]
```

When `--version` is omitted, the desired selector is `latest`; resolution then uses the catalog's compatible default package-major track.

### `standards disable`

Disable a standard while preserving its selector and options. This edits only `.standards/config.toml`.

```text
project-standards standards disable <standard> [--repo <dir>] [--json]
```

### `standards version`

Change one standard's desired selector while preserving its enablement and options. This edits only `.standards/config.toml`.

```text
project-standards standards version <standard> <latest|major.minor> [--repo <dir>] [--json]
```

Every successful selection edit reports that reconciliation remains pending. Run `reconcile` to preview the resulting repository changes. The package selector (`version = "latest"` or an exact `major.minor`) chooses an immutable payload. Package-owned options such as `contract_version` independently choose a supported document/schema behavior inside that resolved payload; `standards version` never rewrites those options.

### `standards validate-graph`

Validate the standard-manifest graph: resource containment, config namespace ownership, provider shape, authority conflicts, relationships, capabilities, and hidden-dependency rules.

```text
project-standards standards validate-graph [--root <path>] [--json] [--require-all-manifests]
```

Options:

- **`--root <path>`** — Repository root to inspect. Default: the current directory.
- **`--json`** — Emit `{ok, findings}` as JSON instead of text. Default: off.
- **`--require-all-manifests`** — Fail when any `standards/<id>/` directory lacks a `standard.toml`. Default: off, so partial retrofit checks can still run.

Exit status: `0` graph clean · `1` graph findings present · `2` invalid invocation or graph-load error.

### `standards render-catalog`

Render the manifest-derived standards catalog, or verify that its checked-in copy is current. Rendering first requires a clean graph with every standard manifest present.

```text
project-standards standards render-catalog [--root <path>] [--output <path>] [--check]
```

Options:

- **`--root <path>`** — Repository root to inspect. Default: the current directory.
- **`--output <path>`** — Catalog path inside the repository root. Default: `standards/catalog.md`.
- **`--check`** — Compare the output file with a fresh render without writing it. Default: off.

Exit status: `0` catalog written or fresh · `1` graph findings or stale output · `2` invalid invocation, unsafe output path, or load/write error.

### `standards cut-successor`

Author `standards/<standard-id>/versions/<version>/` as a copy of its predecessor, stamp the copied `payload.toml` with the new version and freshly computed per-file digests, index the payload in the family's `standard.toml`, advertise it in the catalog major that already carries the family, and then rerun `sync-payload-projection` and `render-catalog`. Released payload bytes are immutable, so this is how every fix and every feature reaches a published family.

The successor inherits the predecessor's catalog role, and a `default` predecessor is demoted to `retained`. A reference-only or internal family therefore keeps its role rather than acquiring a default.

```text
project-standards standards cut-successor <standard-id> <version> [--root <path>] [--from <version>] [--scaffold-test] [--dry-run] [--json]
```

Options:

- **`--root <path>`** — Repository root. Default: the current directory.
- **`--from <version>`** — Predecessor to copy. Default: the family's highest indexed version.
- **`--scaffold-test`** — Write `tests/package_contract/test_<standard-id>_<version>.py` carrying the cut's mechanical assertions and a TODO block listing the predecessor test's behavior cases.
- **`--dry-run`** — Print the resolved plan and write nothing.
- **`--json`** — Emit the plan, the aggregate digest, and the review list as exactly one JSON document on stdout. The follow-on writers' own status lines go to stderr; their combined exit status, and the message of an `OSError` that escaped them, are folded into the document's `follow_on` object (`status`, `error`). A refused cut, or a cut that fails with a filesystem, value, or package-contract error, emits a single error document instead. An unexpected internal exception is not wrapped: it still surfaces as a traceback.

Every line inside the new payload tree that still names the predecessor version is **reported, not rewritten**, with one exception: each migration's `to` endpoint in the copied `payload.toml` is moved onto the successor (the payload contract requires it to name its containing version) and listed as an applied edit. Everything else — `from` endpoints, migration ids, permalinks into the predecessor's published documentation — may be correct history, and only the author can tell it from the references the cut must move. Family landing pages (`README.md`, `agent-summary.md`, `adopt.md` at the family root) are likewise left to the author. The command refuses when the successor directory or the scaffold path already exists (a dangling symlink included), and it creates both exclusively, so a path it did not create is never overwritten or removed. It also refuses — writing nothing — when its textual catalog edit would parse to anything other than the planned role change plus the new entry, for example because the catalog spells a key in quotes. A cut that fails part-way is rolled back on a best-effort basis: the tree and scaffold module this run created are removed, `standard.toml` and the catalog major are restored byte for byte, and a rerun is accepted. Every rollback step is attempted; a step that itself fails is appended to the error message, which then names what was left behind. The rollback does not survive a crash or kill mid-write, and it ends before the follow-on writers run — when they fail, the cut's payload, index, and catalog edits stay in place.

Exit status: `0` cut written and generated artifacts refreshed · `1` the follow-on projection or catalog writer reported findings · `2` invalid invocation, an existing successor, a payload/catalog load or write error, or a follow-on writer's load or write failure.

### `standards validate-packages`

Validate every discovered V2 package family, immutable payload, catalog source, and cross-package graph without executing providers or writing files.

```text
project-standards standards validate-packages [--root <path>] [--json]
```

Options:

- **`--root <path>`** — Repository root to inspect. Default: the current directory. Symlinked or non-directory roots are rejected.
- **`--json`** — Emit the stable `{ok, findings}` envelope instead of human-readable diagnostics.

Exit status: `0` repository clean · `1` contract findings · `2` invalid invocation or unsafe/load-boundary error.

### `standards render-consumer-catalog`

Render the package/version/channel/digest portion of the selected catalog for the consumer control plane. The output path is required; there is no implicit repository destination.

```text
project-standards standards render-consumer-catalog --catalog-major <major> --output <path> [--root <path>] [--tool-release <version>] [--check] [--json]
```

Options:

- **`--catalog-major <major>`** — Catalog source to render from `catalogs/<major>.toml`. Required.
- **`--output <path>`** — Caller-selected output inside the repository root. Required. A symlink or escaping path is rejected.
- **`--root <path>`** — Repository root. Default: the current directory.
- **`--tool-release <version>`** — Release metadata to record. Default: the installed `project-standards` version.
- **`--check`** — Compare regenerated bytes without creating or changing the output.
- **`--json`** — Emit a machine-readable result or finding envelope.

Exit status: `0` written or fresh · `1` package findings or stale output · `2` invalid invocation, unsafe output, or load/write error.

### `standards generate-package-schemas`

Generate the three package-contract and seven control-plane JSON Schemas from their strict typed models.

```text
project-standards standards generate-package-schemas [--root <path>] [--check] [--json]
```

Options:

- **`--root <path>`** — Repository root. Default: the current directory.
- **`--check`** — Compare all ten checked-in schemas without writing them.
- **`--json`** — Emit a machine-readable result.

Exit status: `0` written or fresh · `1` any of the ten generated schemas is stale · `2` invalid invocation or unsafe output boundary.

### `standards sync-payload-projection`

Synchronize relative file symlinks from canonical `standards/<id>/versions/<version>/` payloads into the installed package-data path. It never copies or edits canonical payload bytes.

```text
project-standards standards sync-payload-projection [--root <path>] [--check] [--json]
```

Options:

- **`--root <path>`** — Repository root. Default: the current directory.
- **`--check`** — Report missing, stale, unsafe, or non-symlink projection members without mutation.
- **`--json`** — Emit the stable finding envelope.

In this repository, the command also derives `catalogs/shipping/<major>.toml` and the marked uv `source-exclude` list in `pyproject.toml` from the full authoring catalog. Wheels and source archives ship only the newest three versions per family. The source tree keeps the older links for historical tests.

Apply mode removes stale projection symlinks and empty directories. It refuses regular files and directory symlinks instead of deleting them.

Exit status: `0` synchronized or fresh · `1` projection drift in check mode · `2` invalid invocation or an unsafe projection shape that apply mode refuses.

### `packages`

Repository-only release workflow group. It is separate from reusable standard-package authoring commands because it compares the working repository with this repository's Git release history.

```text
project-standards packages {check-release} [<args>...]
```

Running `project-standards packages` with no verb prints usage to standard error and exits 2; `project-standards packages --help` prints help and exits 0. An unrecognized verb exits 2.

Exit status: `0` group help displayed · `2` missing or unrecognized verb.

### `packages check-release`

Compare every previously released payload and catalog selection with a tagged baseline, then classify the proposed change under ADR 0024.

The comparison protects all published source payloads, including those outside the distribution. The installed catalog may retire a version only when three newer versions of that family take its place.

```text
project-standards packages check-release --baseline <ref> [--root <path>] [--previous-version <version>] [--staged] [--json]
```

Options:

- **`--baseline <ref>`** — Released Git tag or commit to compare. Required. Option-like and unresolved refs are rejected.
- **`--root <path>`** — Repository root. Default: the current directory.
- **`--previous-version <version>`** — Baseline tool SemVer. Required when `<ref>` is not a `vMAJOR.MINOR.PATCH` tag; otherwise derived from the tag.
- **`--staged`** — Report a mid-train working tree, where a landed payload cut legitimately precedes the release-prep version bump and projection refresh. Three findings are labelled expected pre-bump rather than fatal: `PC-RELEASE-PROJECTION`, `PC-RELEASE-PROJECT-VERSION`, and the single `PC-RELEASE-LEVEL` that is raised because the proposed tool version has not advanced beyond the baseline yet. `PC-RELEASE-LEVEL` raised for any other reason — a breaking default promotion without an owner-designated major, a catalog/tool major skew, or a bump at the wrong level — is **not** excused, and neither is any other code, including `PC-RELEASE-PAYLOAD-MUTATED`, `PC-CATALOG-DIGEST-REPLACED`, and `PC-RELEASE-PACKAGE-CURRENT`. Expected findings are still printed, prefixed `EXPECTED-PRE-BUMP` instead of `ERROR`. Omitting the flag leaves output and exit status exactly as they were.
- **`--json`** — Emit classification and stable findings as JSON. With `--staged`, the object additionally carries `"staged": true` and `"expected_pre_bump"`, the sorted codes of the findings that were labelled expected; `"ok"` then reports whether any other finding remains. `"classification"` keeps its unstaged meaning — the ADR 0024 verdict on the tree **as it stands** — so a staged pass legitimately reads `"ok": true` with `"classification": "forbidden"`: the tree may not be released yet, and nothing but the pending bump stands in the way. Read `"ok"` for the gate result and `"classification"` for the release verdict; a code in `expected_pre_bump` is never grounds to treat the same code as benign in an unstaged run.

The command reads the baseline through argument-vector Git calls and only loads catalog-declared family and payload paths. It never changes versions, catalogs, tags, or payloads.

Exit status: `0` allowed `patch`, `minor`, or `major` classification, or a `--staged` run whose only findings are expected pre-bump · `1` forbidden transition or current package findings · `2` invalid invocation, unsafe ref/root, or unavailable baseline evidence.

### `spec`

Command group: `validate | lint | extract | next | new | upgrade | import` over project specifications (the Project Specification Standard's document format). Running `project-standards spec` with no verb prints usage to standard error and exits 2; `project-standards spec --help` prints usage and exits 0.

```text
project-standards spec {validate | lint | extract | next | new | upgrade | import} [<args>...]
```

The seven verbs are documented individually below. There are no group-level options other than `-h` / `--help`; each verb defines its own flags. An unrecognized verb exits 2.

Exit status: `0` group help displayed · `2` missing or unrecognized verb.

### `spec validate`

Validate spec documents against the standard; every finding is an error.

```text
project-standards spec validate [<file>...] [--config <config>] [--json] [--strict]
```

Options:

- **`<file>...`** — Spec files to validate. Under unified authority, omit to use the selected package's `include_patterns`; the legacy fallback uses the config's `spec.include` globs.
- **`--config <config>`** — Explicit legacy/debug config. Under unified authority, omit this option: the command resolves the selected `project-spec` package and effective options through `.standards/` and rejects a legacy override. In a legacy-only repository, the fallback default is `.project-standards.yml`.
- **`--json`** — Emit a JSON findings payload instead of the text `OK`/`FAIL` listing. Default: off.
- **`--strict`** — Accepted for symmetry with `spec lint`; `validate` already fails on any finding, so this flag does not change its exit code.

Exit status: `0` all specs clean · `1` any validation finding (a parse failure is reported as an `SV-PARSE` finding) · `2` config error.

### `spec lint`

Run the advisory lint checks over spec documents. Findings are warnings by default and do not fail the build.

```text
project-standards spec lint [<file>...] [--config <config>] [--json] [--strict]
```

Options:

- **`<file>...`** — Spec files to lint. Under unified authority, omit to use the selected package's `include_patterns`; the legacy fallback uses the config's `spec.include` globs.
- **`--config <config>`** — Explicit legacy/debug config. Under unified authority, omit this option: the command resolves the selected `project-spec` package and effective options through `.standards/` and rejects a legacy override. In a legacy-only repository, the fallback default is `.project-standards.yml`.
- **`--json`** — Emit a JSON findings payload. Default: off.
- **`--strict`** — Treat any lint finding as a failure. Default: off (warnings never fail). This flag is what turns a finding into a non-zero exit.

Exit status: `0` clean, or findings without `--strict` · `1` findings present and `--strict` set · `2` config error.

Large corpora: under unified authority both `spec validate` and `spec lint` send the whole corpus to the provider in one call. A provider result is capped at 262,144 bytes (ADR 0025). If a successful result goes over the cap, the command splits the file set in half and retries each half, merging the results back into provider order. The output and exit status are the same as one uncapped run. Only an over-cap successful result is split: a provider failure keeps its own error, however long its message, and an over-cap result that did not come from the provider worker's own check is never retried. Either one exits `2`. If any part fails, the command exits `2` with nothing on stdout. A single file whose own result is over the cap also exits `2`, and the error names the file, its result size and the limit; `spec upgrade --json` reports that case in its JSON failure envelope. Findings are never truncated. Each provider result stays under the cap, but a recovered run holds every finding in memory.

### `spec extract`

Print a single slice (a section or a tracked item) of one spec document, selected by a selector expression.

```text
project-standards spec extract <file> <selector> [--json]
```

Options:

- **`<file>`** — The spec document to read. Required positional.
- **`<selector>`** — The slice selector (for example a section heading or a requirement id). Required positional.
- **`--json`** — Emit the slice as a JSON object (`file`, `selector`, `kind`, `found`, `markdown`) instead of raw Markdown. Default: off.

Exit status: `0` slice found · `1` no match for the selector (or a spec parse error) · `2` invalid invocation.

### `spec next`

Print the next free tracked-item id for a given prefix within one spec document.

```text
project-standards spec next <file> <prefix> [--json]
```

Options:

- **`<file>`** — The spec document to scan. Required positional.
- **`<prefix>`** — The id prefix to allocate against (for example `REQ` or `NFR`). Required positional; matched case-insensitively and normalized to upper case in the output.
- **`--json`** — Emit `{file, prefix, next_id}` as JSON instead of the bare id. Default: off.

Exit status: `0` id computed · `1` spec parse error · `2` invalid prefix or invocation.

### `spec new`

Scaffold a new spec document at the chosen tier profile. Self-validates its own output before writing, so it never emits a spec that `spec validate` would reject.

```text
project-standards spec new [<path>] --profile {light | standard | full} [--id <spec-id>] [--title <title>] [--owner <owner>] [--implementer <implementer>] [--stdout] [--force] [--json] [--config <config>]
```

Options:

- **`<path>`** — Destination file to write. Required unless `--stdout` is given; mutually exclusive with `--stdout`. Writes are atomic and refuse to follow a symlinked target or symlinked parent.
- **`--profile {light | standard | full}`** — Spec tier to scaffold. Required. Allowed values: `light`, `standard`, `full`.
- **`--id <spec-id>`** — Use this spec id instead of minting one. Must match the spec-id pattern and must not already exist in the repo. Default: a fresh id is minted.
- **`--title <title>`** — Spec title to substitute into the scaffold. Default: the template placeholder.
- **`--owner <owner>`** — Owner field value. Default: template placeholder.
- **`--implementer <implementer>`** — Implementer field value. Default: template placeholder.
- **`--stdout`** — Write the scaffold to standard output instead of a file. Mutually exclusive with `<path>` and with `--force`.
- **`--force`** — Overwrite an existing destination file. No meaning with `--stdout`. Safety: destructive on `<path>`.
- **`--json`** — Emit a JSON result envelope (including on failure). Default: off.
- **`--config <config>`** — Explicit legacy/debug config used by the fallback to resolve reference prefixes and existing IDs. Under unified authority, omit this option: the selected `project-spec` package supplies those values through `.standards/` and rejects a legacy override. In a legacy-only repository, the fallback default is `.project-standards.yml`.

Exit status: `0` scaffold written or streamed · `2` any refusal — usage error, bad field value, bad or colliding `--id`, config error, id space exhausted, target-type conflict, or self-validation failure.

### `spec upgrade`

Upgrade a spec to a higher tier (additive only: `light` to `standard`/`full`, `standard` to `full`). Gates on the source being validation-clean and structurally upgradeable, and self-validates the result.

```text
project-standards spec upgrade <src> --to {standard | full} [--stdout] [--output <file>] [--in-place] [--force] [--json] [--config <config>]
```

Options:

- **`<src>`** — Source spec file to upgrade. Required positional; must be an existing regular file.
- **`--to {standard | full}`** — Target tier. Required. Allowed values: `standard`, `full`. The target must be strictly higher than the source tier.
- **`--stdout`** — Preview the upgraded spec on standard output. Mutually exclusive with `--in-place` and `--output`.
- **`-o`, `--output <file>`** — Write the upgraded spec to `<file>`. Refuses an existing target unless `--force`; refuses a target equal to the source (use `--in-place`). Mutually exclusive with `--in-place` and `--stdout`.
- **`-i`, `--in-place`** — Overwrite the source in place. Mutually exclusive with `--output` and `--stdout`.
- **`--force`** — Allow overwriting an existing `--output` target. Applies only with `--output`. Safety: destructive.
- **`--json`** — Emit a JSON result envelope (including on failure). Default: off.
- **`--config <config>`** — Explicit legacy/debug config for reference prefixes. Under unified authority, omit this option: the selected `project-spec` package supplies effective options through `.standards/` and rejects a legacy override. In the legacy fallback the default is none, so omitting `--config` never reads `.project-standards.yml`.

Exit status: `0` upgraded (written or previewed) · `2` any refusal — usage error, flag conflict, source not found or unreadable, source invalid or not upgradeable, or self-validation failure.

### `spec import`

Preview or apply a preservation-first conversion through the selected Project Specification 1.11 `FIX` provider. The source is never changed, and no target is inferred.

```text
project-standards spec import <source> --output <target> --id <spec-id> [--json] [--apply --expected-plan-digest <digest>]
```

Options:

- **`<source>`** — Existing UTF-8 house-format specification. Required; must be a contained regular file with no symlink alias.
- **`-o`, `--output <target>`** — Explicit distinct target. Required for preview and apply; may be missing or a regular file, but cannot alias the source.
- **`--id <spec-id>`** — Explicit target identity matching `SPEC-XXXX`. Required; import never mints an ID.
- **`--json`** — Emit the stable `project-standards-spec-import-v1` object with `ok`, `written`, `source`, `target`, `provider`, `spec_id`, `plan_digest`, `mappings`, `review`, `diagnostics`, and `error`.
- **`--apply`** — Publish the current regenerated plan through the existing staged whole-file executor. Without this flag, the command is a read-only preview and reports `written: false`.
- **`--expected-plan-digest <digest>`** — Digest from the reviewed current preview. Required with `--apply` and invalid without it. A missing, malformed, wrong, or stale digest refuses before executor invocation.

The importer removes only an approved leading ASCII decimal section number and maps the remaining heading only when it exactly equals a selected canonical title. Preamble, duplicate destinations, near matches, and unmapped headings remain byte-exact in adaptive-fenced review content with content-safe owner-decision diagnostics. Apply generates one current typed plan, compares its digest, and passes that same plan once to the executor only on a match. It stores no plan handle. Traversal, symlink, alias, structural, digest, precondition, and staging failures preserve the source and prior target.

Exit status: `0` preview produced or matching plan applied · `2` invalid invocation, unavailable selected 1.11 provider, unsafe path, structural refusal, digest refusal, stale precondition, or executor failure.

## EXIT STATUS

The table gives the repository-wide convention; per-command deviations are noted in each command's entry above.

| Code | Meaning |
| --- | --- |
| `0` | Success |
| `1` | Findings — validation errors, remaining fix errors, or a not-found extract |
| `2` | Operator error — bad invocation, missing/broken config, registry drift |
| `3` | Package/provider prerequisite, malformed non-configuration authority, or internal failure |

`spec lint` returns `1` only with `--strict`. Agent Handoff and `adopt` can reach `3` as described in their command-specific entries. The top-level dispatcher returns the selected subcommand's code and falls back to argparse's exit `2` for an unknown command.

## ENVIRONMENT

- `NO_COLOR` — When set to a non-empty value, disables ANSI color in `--help` output.
- `FORCE_COLOR` — Forces colored `--help` output where a terminal is not detected.
- `PYTHON_COLORS` — Python-specific override: `1` enables and `0` disables help color; it takes precedence over `NO_COLOR` and `FORCE_COLOR`.
- `TERM=dumb` — Disables help color unless overridden by `FORCE_COLOR` or `PYTHON_COLORS=1`.
- `COLUMNS` — Sets the width `argparse` wraps `--help` to. Setting `NO_COLOR=1 COLUMNS=100` produces stable, comparable help text (the normalization the CI help-snapshot checks rely on).

Color precedence is `PYTHON_COLORS` > `NO_COLOR` > `FORCE_COLOR` > `TERM`. These variables are interpreted by Python 3.14 `argparse`; Project Standards adds no separate color configuration.

No command reads an application-specific environment variable for configuration: all behavior is driven by arguments and the config file. `sync-vscode-colors` and `sync-standards-include` (below) shell out to `git` and therefore observe the ambient `git` environment.

## FILES

- `.standards/` — Desired, catalog, and lock state created by `init` and read by `reconcile`, `render`, and V5 catalog commands. `reconcile --apply` may replace managed state. `render` exposes no state-write path; if a provider violates its write prohibition, detection refuses the invocation but does not roll back the mutation.
- `.project-standards.yml` — V5 legacy-only/debug configuration read only when unified authority is absent. `validate`, `fix`, provider-backed `spec` verbs, and standalone validators resolve `.standards/config.toml` under unified authority and reject a legacy override or dual authority.
- `.vscode/settings.json` — Read and written by `sync-vscode-colors` / `sync-standards-include` (the `folder-color.pathColors` block).
- Bundled schemas and spec templates ship inside the installed package (`project_standards/schemas/`, `project_standards/specs/templates/`) and are resolved automatically; they are not user-edited files.

## EXAMPLES

### Validate the whole configured file set

```bash
uv run project-standards validate
```

### Validate specific files without a config

```bash
uv run project-standards validate README.md docs/adr.md --no-require-frontmatter
```

### Fix frontmatter formatting and ids, then re-check

```bash
uv run project-standards fix
uv run project-standards reconcile --check
uv run project-standards reconcile --apply
uv run project-standards validate
```

### Preview a V4 migration without writing anything

```bash
uv run project-standards init --catalog 5 --migrate
```

### Enable two packages and preview reconciliation

```bash
project-standards standards enable markdown-frontmatter --version 1.3
project-standards standards enable python-tooling --version 1.1
project-standards reconcile
```

### List standards with packaged adopt artifacts as JSON

```bash
uv run project-standards list --json
```

### Scaffold a new standard-tier spec

```bash
uv run project-standards spec new docs/specs/my-feature.md --profile standard --title "My Feature"
```

### Validate the project specs

```bash
uv run project-standards spec validate
```

### Preview a spec upgrade without writing

```bash
uv run project-standards spec upgrade docs/specs/my-feature.md --to full --stdout
```

### Preview and apply a preservation-first spec import

```bash
uv run project-standards spec import docs/legacy/design.md --output docs/specs/design.md --id SPEC-7F3Q
uv run project-standards spec import docs/legacy/design.md --output docs/specs/design.md --id SPEC-7F3Q --apply --expected-plan-digest sha256:<64-hex-digits>
```

## Standalone commands

Six console scripts are installed alongside `project-standards`. Each is a separate `[project.scripts]` entry point and therefore a public command. The `validate` and `fix` subcommands are the unified front ends over these; the standalone forms remain for scripting and back-compatibility.

### `validate-frontmatter`

The schema half of the Markdown Frontmatter Standard: detects a leading YAML frontmatter block, parses it safely, and validates it against the project's JSON Schema. This is also the hub the other validators import their primitives from. Unified equivalent: `project-standards validate` runs this first.

```text
validate-frontmatter [<file>...] [--version] [--schema <path>] [--glob <pattern>] [--config <path>] [--no-require-frontmatter] [--quiet]
```

Options:

- **`<file>...`** — Markdown files to validate. With no files, globs, or config includes, defaults to all `**/*.md` under the current directory.
- **`--version`** — Print the version and exit 0.
- **`--schema <path>`** — JSON Schema file to validate against; overrides the config schema.
- **`--glob <pattern>`** — Validate files matching the pattern (relative to the current directory) instead of the config include list; combines with explicit files.
- **`--config <path>`** — Explicit legacy/debug configuration. Under unified `.standards/` authority, the selected package configuration is used and this override is rejected. Otherwise, the supplied path is read, or `.project-standards.yml` is used when omitted. A supplied non-existent path exits 2.
- **`--no-require-frontmatter`** — Do not fail files with no frontmatter block.
- **`-q`, `--quiet`** — Suppress success output.

Exit status: `0` all matched files valid (or none matched) · `1` validation errors · `2` operator error (config, schema, registry, or invocation).

### `validate-id`

Validate that frontmatter `id` fields follow `[doc_type]-[base36-6]-[readable-slug]`, and optionally repair them. Unified equivalents: `project-standards validate` (check) and `project-standards fix` (the `--fix` path).

```text
validate-id [<file>...] [--version] [--config <path>] [--quiet] [--glob <pattern>] [--schema <path>] [--fix]
```

Options:

- **`<file>...`** — Markdown files to validate. Omit to use the config include list.
- **`--version`** — Print the version and exit 0.
- **`--config <path>`** — Explicit legacy/debug configuration. Under unified `.standards/` authority, the selected package configuration is used and this override is rejected. Otherwise, the supplied path is read, or `.project-standards.yml` is used when omitted. A supplied non-existent path exits 2.
- **`--quiet`** — Suppress per-file output; exit code only.
- **`--glob <pattern>`** — Validate files matching the pattern instead of the include list; combines with explicit files.
- **`--schema <path>`** — Custom schema override; when provided, id-format validation is skipped entirely (custom schemas may define different id conventions), and the command exits 0 with a note.
- **`--fix`** — Repair non-compliant ids in place, deriving the new id as `{doc_type}-{base36-token}-{slugify(title)}`. Safety: writes to disk. ADR ids (which require a repo-name segment) cannot be auto-derived and are skipped with a warning, which forces a non-zero exit.

Exit status: `0` all ids valid, or all fixable ids fixed · `1` violations remain (or ADR ids were skipped under `--fix`) · `2` operator error.

### `sync-vscode-colors`

Sync `folder-color.pathColors` in `.vscode/settings.json` from the `markdown.frontmatter.include` list in `.project-standards.yml`. Patterns containing `**` become `folderPath` entries; the rest become `filePath` entries. This is the inverse round-trip of `sync-standards-include`.

```text
sync-vscode-colors [<standards-file>] [<settings-file>]
sync-vscode-colors --version
sync-vscode-colors --help
```

This command uses raw positional arguments (no option parser); `--help`/`-h` and `--version` are intercepted before any positional is read. Any other leading token is treated as `<standards-file>`.

- **`<standards-file>`** — Project config to read include patterns from. Default: `<repo-root>/.project-standards.yml`. Positional 1.
- **`<settings-file>`** — VS Code settings file to rewrite. Default: `<repo-root>/.vscode/settings.json`. Positional 2. Safety: this file is rewritten in place.
- **`-h`, `--help`** — Print a one-paragraph usage summary and exit 0.
- **`--version`** — Print `sync-vscode-colors <version>` and exit 0.

Must run inside a git repository (defaults resolve against the repository root).

Exit status: `0` synced (or `--version`) · non-zero via `sys.exit(message)` when not in a git repo, when a required file is missing, or when the include block cannot be found (these print a message and exit `1`).

### `sync-standards-include`

Sync `markdown.frontmatter.include` in `.project-standards.yml` from the `folder-color.pathColors` entries in `.vscode/settings.json` that carry the project color. The inverse of `sync-vscode-colors`; `folderPath` entries are reconstructed with a `/**/*.md` suffix.

```text
sync-standards-include [<standards-file>] [<settings-file>]
sync-standards-include --version
sync-standards-include --help
```

Raw positional arguments, same contract as `sync-vscode-colors`: `--help`/`-h` and `--version` are intercepted before any positional is read; any other leading token is read as `<standards-file>`.

- **`<standards-file>`** — Project config whose include list is rewritten. Default: `<repo-root>/.project-standards.yml`. Positional 1. Safety: rewritten in place.
- **`<settings-file>`** — VS Code settings file to read colors from. Default: `<repo-root>/.vscode/settings.json`. Positional 2.
- **`-h`, `--help`** — Print a one-paragraph usage summary and exit 0.
- **`--version`** — Print `sync-standards-include <version>` and exit 0.

If no project-colored entries are found, the include list is emptied and a warning is printed to standard error. Must run inside a git repository.

Exit status: `0` synced (or `--version`) · non-zero via `sys.exit(message)` when not in a git repo, a required file is missing, or the `include:` block cannot be located (message printed, exit `1`).

### `format-frontmatter`

Autoformatter for managed Markdown frontmatter — the write-side companion to `validate-frontmatter`. Tokenizes the leading YAML block, applies deterministic transforms, and re-emits it preserving comments and line endings. Never changes the `id` value and never touches the document body. Unified equivalent: the format stage of `project-standards fix` (`format-frontmatter --write`).

```text
format-frontmatter [<file>...] [--version] [--config <config>] [--schema <schema>] [--glob <pattern>] [--check | --write] [--bump-updated] [--stdin] [--quiet]
```

Options:

- **`<file>...`** — Markdown files to format. Omit to use the config include list.
- **`--version`** — Print the version and exit 0.
- **`--config <config>`** — Explicit legacy/debug configuration. Under unified `.standards/` authority, the selected package configuration is used and this override is rejected. Otherwise, the supplied path is read, or `.project-standards.yml` is used when omitted. A supplied non-existent path exits 2.
- **`--schema <schema>`** — Custom schema override; when set (or configured as a path) formatting is skipped with a note and exit 0.
- **`--glob <pattern>`** — Format files matching the pattern instead of the include list.
- **`--check`** — Report files that would change without writing. Mutually exclusive with `--write`. This is the default mode.
- **`--write`** — Rewrite files in place (atomic, mode-preserving). Mutually exclusive with `--check`. Safety: writes to disk.
- **`--bump-updated`** — When a file changes, also set its `updated` field to today's date.
- **`--stdin`** — Read one document from standard input and write the formatted result to standard output. Mutually exclusive with `<file>`, `--glob`, and `--write`.
- **`-q`, `--quiet`** — Suppress per-file output.

Check mode is the default, as `--check`'s entry states and as `--help` reports; running `format-frontmatter FILE` with no mode flag reports what would change without writing.

Named-file skip diagnostics: when a file is passed explicitly but skipped, the reason is printed to standard error rather than the file vanishing silently. In check mode, a file dropped by a config `exclude` pattern prints `skipped (excluded by config): PATH`, and a frontmatter-denylisted file (for example `CLAUDE.md`) prints `skipped (never-frontmatter file): PATH`. In write mode, the exclude diagnostic is identical, while a denylisted file is refused through the formatter's denylist guard and surfaces as `refused (denylisted): never add frontmatter to this file`. Exit codes are unchanged in every case.

Exit status: `0` nothing to do, or all writes succeeded · `1` in check mode a file would change, or any mode encountered a refused (duplicate-key) block · `2` operator error, or an incompatible `--stdin` combination.

### `validate-references`

Opt-in cross-file frontmatter checks the JSON Schema cannot express: id uniqueness, referential integrity, supersede reciprocity, date ordering, and ADR sequence. Always a whole-repo pass — `<file>` and `--glob` are accepted (so `project-standards validate` can forward them) but do not scope the checks. Unified equivalent: the third stage of `project-standards validate`. Must run from the repository root.

```text
validate-references [<file>...] [--version] [--config <config>] [--schema <schema>] [--glob <pattern>] [--quiet]
```

Options:

- **`<file>...`** — Accepted and ignored for scoping (forwarded compatibility); the pass always indexes the full configured set.
- **`--version`** — Print the version and exit 0.
- **`--config <config>`** — Explicit legacy/debug configuration. Under unified `.standards/` authority, the selected package configuration is used and this override is rejected. Otherwise, the supplied path is read, or `.project-standards.yml` is used when omitted. A supplied non-existent path exits 2.
- **`--schema <schema>`** — Custom schema override; when set (or configured as a path) reference validation is skipped with a note to standard error (even under `--quiet`) and exit 0.
- **`--glob <pattern>`** — Accepted and ignored for scoping (see `<file>`).
- **`-q`, `--quiet`** — Suppress the clean-run success line. Warnings and the custom-schema skip note still print.

Behavior notes: reference validation is opt-in — when the config does not enable it, the command exits 0 without checking anything. Warnings never fail the build; errors do. An empty index prints a note to standard error rather than a silent green summary (usually the sign of a wrong working directory).

Exit status: `0` references valid, disabled, or skipped under a custom schema · `1` one or more reference errors · `2` operator error (missing/broken config).

## NOTES

- **`--version` placement.** `--version` is a top-level flag only in first position (`project-standards --version`). `init`, `reconcile`, `render`, `agent-handoff`, `validate`, `fix`, `spec`, `standards`, and `packages` are early-dispatched before the top-level parser is built; specialized Agent Handoff adoption is also dispatched early. A trailing `--version` is therefore handled or rejected by the selected command rather than treated as the top-level version flag. For example, `validate --version` and `fix --version` are usage errors and exit 2; the standalone validator and formatter scripts accept their own `--version` flags. `render --version`, generic `adopt --version`, `spec --version`, and `standards --version` are also usage errors and exit 2. Put `--version` first.
- **`validate-references` scope.** The cross-file pass is repo-wide by design; scoping it to a subset would let a duplicate id or broken reference in an unselected document slip through. `<file>` / `--glob` are therefore forwarded but ignored by this stage even though `validate-frontmatter` and `validate-id` honor them.
- **Custom schemas disable id and format work.** When a custom (non-bundled) schema is selected, `validate-id`, `format-frontmatter`, `fix`, and `validate-references` skip their bundled-convention checks and exit 0 with a note — a custom-schema repository owns those conventions itself.
- **Remote execution workers.** A worker that receives repository content but not the workstation's uv tool state has no `project-standards` on its `PATH`. Run the CLI there from the same immutable tag the repository adopted, which requires only `uv` on the worker and network reach to GitHub:

  ```bash
  uvx --from "git+https://github.com/L3DigitalNet/project-standards@vX.Y.Z" project-standards <command>
  ```

  Replace `vX.Y.Z` with the exact release tag recorded for the repository (the `<release-tag>` of [`docs/adoption-prompt-full.md`](adoption-prompt-full.md)); a bare `uvx project-standards` resolves to a cached or latest build and silently decouples the check from that release, and `@main` is never a supported selector. `validate`, `reconcile --check --json`, `agent-handoff validate`, and `agent-handoff drift-check` are read-only and may run on such a worker. Everything that mutates the checkout — `init`, `fix`, `reconcile --apply`, `reconcile --repair-state --apply`, and `reconcile --restore-managed <path> --apply` — stays local: apply authority belongs to the authoritative working tree, and a worker's tree is disposable. Distinguish the failure shapes: exit `127` with `exec: project-standards: not found` means the CLI was absent and nothing was checked, while exit `1` or `2` from the CLI itself is a standards result to read. Without network reach to GitHub the `uvx` form cannot resolve, and the checks stay local.

- **`sync-*` argv contract.** The two sync commands parse positionals directly with no option library, so they accept only `--help`/`-h` and `--version` as flags (intercepted before any positional is read); every other leading token is read as the first positional (a file path).

## SEE ALSO

- [`standards/cli-documentation/versions/1.7/README.md`](../standards/cli-documentation/versions/1.7/README.md) — the standard this document conforms to.
- [`docs/reference/control-plane-diagnostics.md`](reference/control-plane-diagnostics.md) — every `CP-` diagnostic code the control plane emits, with meaning, cause, and remediation.
- [`src/project_standards/README.md`](../src/project_standards/README.md) — the package's implementation and developer reference.
