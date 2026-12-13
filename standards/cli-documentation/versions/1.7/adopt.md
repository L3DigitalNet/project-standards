# Adopt CLI Documentation 1.7

Use this package to create a consumer-owned CLI usage reference and optionally generate and verify a CI drift workflow.

The common V5 control-plane lifecycle—initialization, preview, apply, disable, removal, and catalog updates—is documented by `project-standards`. This guide covers CLI-documentation-specific choices only.

## Select a profile

The neutral default supports a script without selecting a language or CI host:

```toml
[standards.cli-documentation]
enabled = true
version = "1.7"

[standards.cli-documentation.config]
contract_version = "1.0"
profile = "script"
usage_ownership = "managed"
ci = { enabled = false }
```

Optional settings whose value would be absent are omitted because TOML has no `null` value.

For an installed Python command with CI generation, use:

```toml
[standards.cli-documentation.config]
contract_version = "1.0"
profile = "packaged"
usage_ownership = "managed"
command_name = "toolname"
workflow_path = ".github/workflows/cli-docs-check.yml"
ci = { enabled = true, runner = "ubuntu-latest", language = "python", setup = "uv" }
```

For one installed Go command with CI generation, use:

```toml
[standards.cli-documentation]
enabled = true
version = "1.7"

[standards.cli-documentation.config]
contract_version = "1.0"
profile = "packaged"
usage_ownership = "managed"
command_name = "toolname"
workflow_path = ".github/workflows/cli-docs-check.yml"
ci = { enabled = true, runner = "ubuntu-latest", language = "go", setup = "go" }
```

Use `language = "generic"` and `setup = "none"` for a command that the runner already provides.

The rendered workflow declares top-level `permissions: contents: read`, so its job token can read the checkout and nothing else regardless of the repository's default token permissions. It takes its executable name from the reviewed, consumer-owned GitHub repository variable `CLI_DOCS_COMMAND`. It validates that value as a command basename before use. The Python profile builds a wheel, creates a throwaway virtual environment, installs the wheel, and invokes the installed wrapper from that environment. The generic profile resolves an already-installed command from the same repository variable.

The Go profile additionally reads `CLI_DOCS_GO_PACKAGE`. Set it to `.` for a root `main` package or one explicit repository-relative package such as `./cmd/toolname`. Patterns, absolute paths, traversal, whitespace, and multiple packages are rejected. The workflow reads the Go version from `go.mod`, builds the selected package with `go build -trimpath -o` into a temporary directory, invokes the resulting binary with `--help` and `--version`, and removes the temporary directory. Both action references are pinned to reviewed commits.

### Select the runner

Enabled CI selects its runner with exactly one of two options. `runner` is a single label rendered as `runs-on: "<label>"`; use it when one label identifies the pool. `runner_labels` is a nonempty list of unique labels for a runner policy keyed on several labels; each label matches `^[A-Za-z0-9][A-Za-z0-9._-]*$`, the same option name, shape, and validation as Python Tooling and Markdown Tooling:

```toml
[standards.cli-documentation.config]
contract_version = "1.0"
profile = "packaged"
usage_ownership = "managed"
command_name = "toolname"
workflow_path = ".github/workflows/cli-docs-check.yml"
ci = { enabled = true, runner_labels = ["self-hosted", "linux", "x64", "pool-label"], language = "go", setup = "go" }
```

The labels render as a block sequence of quoted labels under `runs-on:`, in the order given. An empty `runner_labels` list is the default and means unset, so `runner` with `runner_labels = []` is a valid single-runner selection; `runner` is likewise unset when omitted. `runner_labels` must be a list, never null. A `runner` together with a nonempty `runner_labels` fails option validation at `ci.runner_labels`; the package never picks one silently.

The `runner` string is emitted verbatim inside a quoted YAML scalar, exactly as in 1.6, so GitHub Actions still evaluates an expression written there. Owner-authored expressions such as `${{ vars.CLI_DOCS_RUNNER }}` are a legitimate use; never reference a pull-request-controlled context such as `github.head_ref` or `github.event.pull_request.*` in it, because that lets a pull request choose the runner the job executes on. Runner, runner labels, language, setup, and `workflow_path` are invalid while CI is disabled. `command_name` is inert documentation text. It cannot select provider code, an executable, a shell command, a path, or workflow run bytes.

## Preserve consumer documentation

With `usage_ownership = "managed"`, reconciliation creates `docs/usage.md` from the package template only when the path is absent. Edit it to match the executable CLI. Subsequent reconciliation preserves those bytes. During V4 migration, select `usage_ownership = "consumer-owned"` to preserve a customized legacy usage reference and leave the path outside reconciliation and lock state.

For a repository with several CLIs, point the fresh usage scaffold at one existing consumer-owned Markdown index:

```toml
[standards.cli-documentation.config]
contract_version = "1.0"
profile = "script"
usage_ownership = "managed"
usage_index_path = "docs/script-docs/README.md"
ci = { enabled = false }
```

The configured path must be one contained repository-relative regular file. It must exist before reconciliation and must not be a directory, symlink, or package-owned output. Reconciliation records its digest as a referenced input, never writes or removes it, and adds a relative navigation link when creating `docs/usage.md`.

The generated usage surface remains one create-only file. After the scaffold exists, changing or removing `usage_index_path` updates referenced-input state but preserves the existing `docs/usage.md` bytes; update its navigation link manually when needed. The package does not generate per-command usage artifacts or a per-command CI matrix.

The workflow renderer returns content but does not claim a GitHub workflow path. After saving the enabled package configuration above, bootstrap the consumer-owned workflow before reconciliation resolves referenced inputs:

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
project-standards reconcile --check
project-standards reconcile --apply
```

`render` has no destination or output-path write path; the no-clobber shell redirection is the explicit consumer-owned publication step. `set -e` stops before publication when rendering or validation fails, and the trap removes the scratch file. If `workflow_path` already exists, `noclobber` fails without truncating or overwriting it. Retain ownership of future edits.

Installed provider resources are integrity-verified and providers are forbidden to write repository files. A detected provider mutation is an integrity incident and refusal, not automatic rollback; inspect and restore affected paths before continuing. Reconciliation locks the published file only as a typed consumer-owned referenced input, then verification compares its immutable bytes with the selected rendering. It also accepts the exact legacy workflow only at `.github/workflows/cli-docs-check.yml` with the exact migrated V4 package configuration. Disabling or removing this package drops the reference and never removes the consumer workflow.

A customized legacy workflow migrates by declaring `workflow_ownership: "consumer-owned"` under `cli_documentation:` in `.project-standards.yml` before previewing. Migration then preserves the file exactly, leaves CI disabled, and records no referenced input, so the consumer keeps full ownership of the workflow; re-enabling managed CI later is an explicit configuration decision. The default `workflow_ownership = "referenced"` keeps the recognized workflow locked as a verified referenced input.

This package declares no companions. CLI Documentation, Python Tooling, Markdown Tooling, and every other package remain independently selectable; enabling this package never enables another standard.

Verify the selected state through the generic lifecycle:

```bash
project-standards reconcile --check
project-standards validate
```

Legacy `cli_documentation.version` maps to `contract_version`. Exact legacy usage and workflow files are recognized and preserved. An edited usage document blocks automatic transfer unless the legacy configuration explicitly selects `usage_ownership: "consumer-owned"`; that choice preserves the file without claiming it. No V2 output prints or installs a `.project-standards.yml` fragment.

## Upgrade from 1.6

1.7 adds the `permissions` block to every rendered workflow; a lone `runner` otherwise renders byte-for-byte as 1.6 did. A referenced workflow published from a 1.6 rendering therefore reports `CLI-DOCS-DRIFT` after the upgrade. Re-render it to scratch with the bootstrap steps above, review the difference, and replace the consumer-owned file deliberately; `noclobber` refuses the existing path, so the replacement is your explicit edit. The exact legacy V4 workflow accepted for a migrated V4 configuration stays accepted unchanged.

## Author and review

Replace every placeholder in the create-only usage scaffold and cover every public leaf command. Review the result against the canonical contract:

- `NAME` and `SYNOPSIS` use the installed command name, not a module path.
- The documented executable inventory comes from the distribution's explicit entry-point or release/build configuration; incidental source directories do not create public commands.
- Synopsis notation is consistent, and parser-owned `--help` stays concise.
- Every option records applicable defaults, constraints, interactions, and configuration or environment precedence.
- Exit status, environment, files, safety effects, and user tasks are complete.
- Examples are copyable and favor dry-run or explicit-output forms for stateful operations.
- CI smoke tests invoke the built wheel wrapper or compiled executable and normalize color and terminal width when the selected runtime supports those controls.
- If the CLI exposes shell completion, document supported shells, generation, temporary activation, persistent or package-managed installation, and shell-specific limitations; regenerate committed scripts in CI.
- README and help surfaces point to the canonical usage reference instead of duplicating its complete option catalog.

The [single-file README template](templates/readme-single-file.md) is a manual reference for the Script profile. The [worked example](examples/usage.example.md) shows the full section and option-entry shape.

## Troubleshooting

| Finding | Resolution |
| --- | --- |
| Referenced workflow is missing | Render to scratch, review it, and publish with the documented no-clobber step before reconciliation. |
| Rendered workflow differs | Reconcile the consumer-owned edit with the selected package options; the provider never overwrites it. |
| Both `runner` and a nonempty `runner_labels` are declared | Keep exactly one: a single `runner` label, or the full label list in `runner_labels` with `runner` omitted. |
| Command name is unsafe or unavailable | Use a command basename and configure the reviewed `CLI_DOCS_COMMAND` repository variable. |
| Go package selection is unsafe or ambiguous | Set `CLI_DOCS_GO_PACKAGE` to `.` or one explicit `./relative/package` that builds exactly one `main` package. |
| Go build succeeds but the smoke test fails | Run the built executable, not `go run`; confirm `--help`, `--version`, and any linker-supplied version metadata are present in the artifact. |
| Provider mutation is detected | Treat it as an integrity incident, restore the repository, and do not retry until the package is verified. |
