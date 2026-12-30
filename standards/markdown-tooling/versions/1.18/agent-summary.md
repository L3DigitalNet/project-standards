# Markdown Tooling 1.18: Agent Summary

The canonical [standard](README.md) is authoritative. Use the [adoption guide](adopt.md) for package-specific options, outputs, migration, and ownership; use `docs/usage.md` from the project-standards distribution for generic lifecycle commands.

Prettier is the sole physical-formatting authority for Markdown and supported JSON, JSONC, and YAML. markdownlint owns Markdown structure and diagnostics. Never add an overlapping formatter or structural linter.

The package manages `.prettierrc.json`, `.markdownlint.json`, the local check script `.standards/packages/markdown-tooling/check.mjs`, and distinct lint/format caller workflows. Each caller can be relinquished with its `lint_workflow_ownership` or `format_workflow_ownership` option; a customized legacy `.markdownlint.json` can be preserved with `markdownlint_config_ownership = "consumer-owned"`, which also removes that path from package verification and lock state. It contributes only bounded EditorConfig properties, VS Code settings and extension entries, and managed Markdown instruction blocks. Preserve all unrelated consumer content. The self-hosted workflow resources use full-SHA GitHub Action references, with major tags retained only as review comments.

`lint` and `format` select checks independently. CI caller options select automatic triggers; a disabled caller remains present as a manual `workflow_dispatch` workflow and passes a false enforcement flag so the reusable job skips. Typed exclusions name their tool scope and rationale. The format caller passes selected Markdown/config globs and exclusions to the reusable workflow, which keeps `.gitignore`, `.prettierignore`, and configured exclusions as separate ignore sources without treating config as shell source.

`runner_labels` selects the runner both managed callers request. It renders a `runner-labels` JSON-array string into the caller's `with:` block and is omitted entirely when empty, which is the default and the byte-identical render. The input is reachable only over `workflow_call`; a direct `push` or `pull_request` run leaves `inputs` empty and falls through to the GitHub-hosted runner.

`prettier_version` selects one exact Prettier 3 release (`X.Y.Z`) for the managed format caller's `prettier-version` input and for the local check script, which then runs `npx prettier@<version>`. It is empty by default, which omits the input, keeps the reusable workflow's `3.9.6` default and the bare `npx prettier` command, and leaves a `caller`-mode repository's callers byte-identical to 1.16; `self-hosted` workflows move once for the timeouts and input. With `format = false` the input is never emitted. The reusable format job validates the value itself and exits `2` on a range, tag, suffix, package specifier, or other major. Self-hosted mode and a consumer-owned format caller cannot carry the selection to CI; reconciliation warns with `MT-PRETTIER-VERSION-UNREACHABLE`. Both reusable jobs stop after `timeout-minutes: 10`.

Reconciliation emits one non-fatal warning per enabled caller when non-empty labels are inert. A consumer-owned caller must pass `runner-labels` itself or return to managed ownership. Direct `self-hosted` mode must move to a managed caller path or keep the workflow consumer-owned and pin `runs-on` directly. Empty labels, managed caller mode, and disabled tools stay silent; managed-byte drift remains an error.

The lint caller passes bare globs instead, and `markdownlint-cli2` traverses dot directories and `node_modules`. `lint_generated_exclusions` (default `true`) therefore appends `!.pytest_cache/**`, `!.ruff_cache/**`, `!.venv/**`, and `!node_modules/**` after the positive globs, so lint and format select the same repository content in CI. Set the option to `false` only when a generated tree must be linted.

Run the enabled checks before completion:

```bash
node .standards/packages/markdown-tooling/check.mjs
```

`--fix` applies Prettier over the same files; review its diff, then run the check again. The script never runs `markdownlint --fix`. It checks only files in the Git index and lists the matching files it skipped, so stage new and freshly reconciled files with `git add` (no commit needed). It exits `1` on findings and `2` when a tool or Git fails.

Do not run Prettier or markdownlint directly, and never with a bare `.` or a bare recursive glob: `prettier --check .` reaches undeclared languages and Git-excluded scratch, where an invalid fixture makes the check exit `2`, and `markdownlint-cli2 "**/*.md"` descends into any independent Git repository checked out below this one. The script selects files through Git, which honors nested `.gitignore` files, `.git/info/exclude`, and the child-repository boundary; neither tool reads those by itself. It also drops symbolic links for Prettier, which refuses one that is named explicitly. The standard's tool contract records why each part is needed.

The instruction blocks name the script and nothing that depends on configuration, so their length does not grow with the globs or exclusions. The globs, the exclusions, and the reason for each exclusion are in `.standards/config.toml`.

The default `config_globs` put every tracked JSON and YAML file, data included, under the tab-indented managed `.prettierrc.json`; declare format exclusions for bytes that must not change before the first `prettier --write`. Typed exclusions do not reach editor or manual `prettier --write <file>` runs; a consumer-owned `.prettierignore` repeating the typed format globs is the supported protection, kept in step by hand, while the typed option stays the source of truth for the managed gate.

Markdown Frontmatter is a companion, not a dependency. This package never validates frontmatter semantics or document IDs.
