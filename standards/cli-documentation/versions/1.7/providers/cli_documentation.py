"""Version-selected workflow rendering, verification, and legacy migration."""

from __future__ import annotations

import base64
import json
import posixpath
import re
from collections.abc import Mapping, Sequence
from typing import cast
from urllib.parse import quote


def _table(value: object, *, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return cast("Mapping[str, object]", value)


def _sequence(value: object, *, name: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError(f"{name} must be an array")
    return cast("Sequence[object]", value)


# CROSS-FILE CONTRACT: this alphabet is the one `config.schema.json` spells as the
# `ci.runner_labels` items `pattern` (the same alphabet Python Tooling and Markdown
# Tooling use for their `runner_labels`), and both must move together. The schema
# validates the consumer's configuration; this check keeps the provider honest when
# it is invoked with options that never passed through that schema.
_RUNNER_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _runner_labels(ci: Mapping[str, object]) -> list[str]:
    """Return the validated `ci.runner_labels` selection; empty means unset.

    The schema's default is the empty list. Absent (and null) are tolerated as the
    same unset selection so options resolved against the 1.6 schema, which has no
    such key, still render here; the schema itself never admits null.
    """
    raw = ci.get("runner_labels")
    if raw is None:
        return []
    labels: list[str] = []
    for value in _sequence(raw, name="config.ci.runner_labels"):
        if not isinstance(value, str) or _RUNNER_LABEL.fullmatch(value) is None:
            raise ValueError("config.ci.runner_labels entries must be safe runner labels")
        if value in labels:
            raise ValueError("config.ci.runner_labels entries must be unique")
        labels.append(value)
    return labels


def _runs_on_lines(ci: Mapping[str, object]) -> list[str]:
    """Spell the job's runner selection from exactly one of `runner` or `runner_labels`.

    Declaring both is refused rather than resolved by precedence: a consumer whose
    runner policy keys on several labels would otherwise get a workflow that
    silently ignores half of what they configured. The schema rejects the same
    combination first; this is the provider-side half of that contract.

    The single `runner` string keeps its 1.6 spelling byte for byte, so consumers
    who never adopt the label list see only the added `permissions` block.

    The label list renders as a block sequence, not a flow sequence: Prettier owns
    `*.yml` wherever Markdown Tooling is adopted and explodes a flow sequence once
    it exceeds `printWidth`, which would make this consumer-verified workflow drift
    from its own rendering under `prettier --write` (issue #115's defect, which
    Python Tooling's renderer documents too). Each label is double-quoted, unlike
    Python Tooling's plain scalars, because the label alphabet admits YAML 1.1
    keywords and numbers (`true`, `on`, `1`) that a plain scalar would retype; a
    quoted scalar is also what the `runner` spelling already uses, and Prettier
    keeps double quotes as written.
    """
    runner = ci.get("runner")
    labels = _runner_labels(ci)
    if runner is not None and labels:
        raise ValueError(
            "config.ci.runner and config.ci.runner_labels are mutually exclusive; declare one"
        )
    if labels:
        return ["    runs-on:", *(f"      - {json.dumps(label)}" for label in labels)]
    if not isinstance(runner, str) or not runner:
        raise ValueError("enabled CI requires a runner or runner_labels")
    return [f"    runs-on: {json.dumps(runner)}"]


def _workflow(config: Mapping[str, object]) -> str:
    ci = _table(config.get("ci"), name="config.ci")
    if ci.get("enabled") is not True:
        # Validate before returning: an early return here would let a direct
        # caller pass a runner selection with CI disabled and get empty content
        # (and a clean verify) for options the schema rejects outright.
        if ci.get("runner") is not None or _runner_labels(ci):
            raise ValueError("disabled CI must not select a runner or runner_labels")
        return ""
    language = ci.get("language")
    setup = ci.get("setup")
    runs_on = _runs_on_lines(ci)
    if (language, setup) not in {
        ("python", "uv"),
        ("go", "go"),
        ("generic", "none"),
    }:
        raise ValueError("enabled CI has invalid language or setup assumptions")
    lines = [
        "name: cli-docs-check",
        "",
        "on:",
        "  push:",
        "  pull_request:",
        "",
        # Least privilege: every step only reads the checkout, so the job token
        # never needs the repository's (possibly write-all) default scope.
        "permissions:",
        "  contents: read",
        "",
        "env:",
        "  CLI_DOCS_COMMAND: ${{ vars.CLI_DOCS_COMMAND }}",
    ]
    if language == "go":
        lines.append("  CLI_DOCS_GO_PACKAGE: ${{ vars.CLI_DOCS_GO_PACKAGE }}")
    lines.extend(
        [
            "",
            "jobs:",
            "  cli-docs-check:",
            *runs_on,
            "    steps:",
            "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7",
            "      - name: Validate command selection",
            "        shell: bash",
            "        run: |",
            '          if [[ ! "$CLI_DOCS_COMMAND" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then',
            "            printf '%s\\n' 'CLI_DOCS_COMMAND must be a command basename' >&2",
            "            exit 2",
            "          fi",
        ]
    )
    if language == "go":
        lines.extend(
            [
                '          if [[ "$CLI_DOCS_GO_PACKAGE" != "." && ! "$CLI_DOCS_GO_PACKAGE" =~ ^\\./[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$ ]]; then',
                "            printf '%s\\n' 'CLI_DOCS_GO_PACKAGE must be . or one explicit ./relative/package path' >&2",
                "            exit 2",
                "          fi",
            ]
        )
    if language == "python" and setup == "uv":
        lines.extend(
            [
                "      - uses: astral-sh/setup-uv@11f9893b081a58869d3b5fccaea48c9e9e46f990 # v8.3.2",
                "      - name: Build and install wheel",
                "        run: |",
                "          uv build --wheel --out-dir dist/",
                "          uv venv .cli-docs-venv",
                "          uv pip install --python .cli-docs-venv dist/*.whl",
                "      - name: Verify installed wrapper",
                "        run: |",
                '          ".cli-docs-venv/bin/$CLI_DOCS_COMMAND" --help',
                '          ".cli-docs-venv/bin/$CLI_DOCS_COMMAND" --version',
            ]
        )
    elif language == "go" and setup == "go":
        lines.extend(
            [
                "      - uses: actions/setup-go@b7ad1dad31e06c5925ef5d2fc7ad053ef454303e # v7.0.0",
                "        with:",
                "          go-version-file: go.mod",
                "          cache: true",
                "      - name: Build and verify Go executable",
                "        shell: bash",
                "        run: |",
                '          install_dir="$(mktemp -d)"',
                "          trap 'rm -rf -- \"$install_dir\"' EXIT",
                '          go build -trimpath -o "$install_dir/$CLI_DOCS_COMMAND" "$CLI_DOCS_GO_PACKAGE"',
                '          command_path="$(command -v -- "$install_dir/$CLI_DOCS_COMMAND")"',
                '          "$command_path" --help',
                '          "$command_path" --version',
            ]
        )
    else:
        lines.extend(
            [
                "      - name: Verify installed wrapper",
                "        shell: bash",
                "        run: |",
                '          command_path="$(command -v -- "$CLI_DOCS_COMMAND")"',
                '          "$command_path" --help',
                '          "$command_path" --version',
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def run_render(
    request: Mapping[str, object],
    _resources: Mapping[str, bytes],
) -> dict[str, object]:
    """Return workflow bytes derived only from resolved package options."""
    config = _table(request.get("config"), name="config")
    return {"content": _workflow(config)}


def _referenced_usage_index(
    config: Mapping[str, object],
    snapshots: Mapping[str, object],
) -> str | None:
    path = config.get("usage_index_path")
    if path is None:
        return None
    if not isinstance(path, str) or not path:
        raise ValueError("usage_index_path must be a repository-relative path")
    referenced = _sequence(
        snapshots.get("referenced_input_content"),
        name="snapshots.referenced_input_content",
    )
    matches: list[Mapping[str, object]] = []
    for raw in referenced:
        entry = _table(raw, name="referenced usage index")
        if (
            entry.get("standard_id") == "cli-documentation"
            and entry.get("extension_id") == "usage-index"
            and entry.get("path") == path
        ):
            matches.append(entry)
    if len(matches) != 1:
        raise ValueError("usage_index_path requires one locked referenced input")
    return path


def run_render_usage(
    request: Mapping[str, object],
    resources: Mapping[str, bytes],
) -> dict[str, object]:
    """Render the create-only usage scaffold and its optional index link."""
    template = resources.get("usage-template")
    if template is None:
        raise ValueError("usage template resource is unavailable")
    try:
        content = template.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("usage template resource is not UTF-8") from exc
    config = _table(request.get("config"), name="config")
    snapshots = _table(request.get("snapshots"), name="snapshots")
    index_path = _referenced_usage_index(config, snapshots)
    if index_path is None:
        return {"content": content}
    planned = _table(
        snapshots.get("planned_contribution"),
        name="snapshots.planned_contribution",
    )
    target = planned.get("target")
    if not isinstance(target, str) or "/" not in target:
        raise ValueError("planned usage target is unavailable")
    relative = posixpath.relpath(index_path, start=posixpath.dirname(target))
    # Filesystem containment does not make a path safe Markdown syntax; encode
    # delimiters so the consumer-owned path cannot escape the link destination.
    link = quote(relative, safe="/-._~")
    return {
        "content": f"{content.rstrip()}\n\n[Multi-CLI usage index]({link})\n",
    }


def _is_migrated_legacy_config(config: Mapping[str, object]) -> bool:
    expected: dict[str, object] = {
        "contract_version": "1.0",
        "profile": "packaged",
        "command_name": "toolname",
        "workflow_path": ".github/workflows/cli-docs-check.yml",
        "workflow_ownership": "referenced",
        "ci": {
            "enabled": True,
            "runner": "ubuntu-latest",
            "language": "python",
            "setup": "uv",
        },
    }
    # The 1.7 schema defaults `ci.runner_labels` to an empty list, so a resolved
    # migrated configuration carries it; an empty selection is the same migrated
    # state and must not cost that consumer its exact-legacy acceptance. Test for
    # emptiness, not equality with `[]`: the control plane hands providers frozen
    # options, so the empty list arrives as an empty tuple. Only that resolved
    # default is stripped; an explicit null is not a value the schema admits, and
    # 1.6's exact comparison rejected the extra key, so it must still not match.
    observed = dict(config)
    raw_ci = config.get("ci")
    if isinstance(raw_ci, Mapping):
        ci = dict(cast("Mapping[str, object]", raw_ci))
        labels = ci.get("runner_labels")
        if isinstance(labels, Sequence) and not isinstance(labels, str | bytes) and not labels:
            del ci["runner_labels"]
        observed["ci"] = ci
    return all(observed.get(key) == value for key, value in expected.items())


def run_verify(
    request: Mapping[str, object],
    _resources: Mapping[str, bytes],
) -> dict[str, object]:
    """Report drift when an immutable consumer workflow snapshot is supplied."""
    config = _table(request.get("config"), name="config")
    expected = _workflow(config)
    if not expected:
        return {"findings": []}
    workflow_path = config.get("workflow_path")
    if not isinstance(workflow_path, str) or not workflow_path:
        raise ValueError("enabled CI requires a workflow path")
    snapshots = _table(request.get("snapshots"), name="snapshots")
    referenced = _sequence(
        snapshots.get("referenced_input_content"),
        name="snapshots.referenced_input_content",
    )
    matches: list[Mapping[str, object]] = []
    for raw in referenced:
        entry = _table(raw, name="referenced workflow")
        if (
            entry.get("standard_id") == "cli-documentation"
            and entry.get("extension_id") == "workflow"
            and entry.get("path") == workflow_path
        ):
            matches.append(entry)
    content: bytes | None = None
    if len(matches) == 1 and isinstance(matches[0].get("content_base64"), str):
        content = base64.b64decode(cast(str, matches[0]["content_base64"]), validate=True)
    legacy = _resources.get("legacy-workflow")
    exact_render = content is not None and content == expected.encode()
    legacy_compatible = (
        content is not None
        and legacy is not None
        and content == legacy
        and _is_migrated_legacy_config(config)
    )
    if exact_render or legacy_compatible:
        return {"findings": []}
    return {
        "findings": [
            {
                "code": "CLI-DOCS-DRIFT",
                "severity": "error",
                "path": workflow_path,
                "identity": "$file",
                "message": "consumer workflow differs from the selected package rendering",
                "hint": "review and regenerate the workflow from the selected payload",
            }
        ]
    }


def _known_claim(
    snapshots: Mapping[str, object],
    signature_id: str,
    target: str,
    *,
    ownership: str,
) -> dict[str, object] | None:
    raw_signature = snapshots.get(signature_id)
    if not isinstance(raw_signature, Mapping):
        return None
    signature = cast("Mapping[str, object]", raw_signature)
    raw_observed = signature.get(target)
    if not isinstance(raw_observed, Mapping):
        return None
    observed = cast("Mapping[str, object]", raw_observed)
    digest = observed.get("digest")
    if observed.get("known") is not True or not isinstance(digest, str):
        return None
    return {
        "signature_id": signature_id,
        "target": target,
        "observed_digest": digest,
        "ownership": ownership,
        "disposition": "preserve",
    }


def _unknown_workflow_claim(snapshots: Mapping[str, object]) -> dict[str, object] | None:
    """Build the relinquishment claim for an unrecognized consumer workflow."""
    target = ".github/workflows/cli-docs-check.yml"
    raw_signature = snapshots.get("legacy-workflow")
    if not isinstance(raw_signature, Mapping):
        return None
    raw_observed = cast("Mapping[str, object]", raw_signature).get(target)
    if not isinstance(raw_observed, Mapping):
        return None
    observed = cast("Mapping[str, object]", raw_observed)
    digest = observed.get("digest")
    if observed.get("known") is True or not isinstance(digest, str):
        return None
    return {
        "signature_id": "legacy-workflow",
        "target": target,
        "observed_digest": digest,
        "ownership": "consumer-owned",
        "disposition": "preserve",
        "intent_pointer": "/cli_documentation/workflow_ownership",
    }


def _unknown_usage_claim(snapshots: Mapping[str, object]) -> dict[str, object] | None:
    target = "docs/usage.md"
    raw_signature = snapshots.get("legacy-usage")
    if not isinstance(raw_signature, Mapping):
        return None
    raw_observed = cast("Mapping[str, object]", raw_signature).get(target)
    if not isinstance(raw_observed, Mapping):
        return None
    observed = cast("Mapping[str, object]", raw_observed)
    digest = observed.get("digest")
    if observed.get("known") is True or not isinstance(digest, str):
        return None
    return {
        "signature_id": "legacy-usage",
        "target": target,
        "observed_digest": digest,
        "ownership": "consumer-owned",
        "disposition": "preserve",
        "intent_pointer": "/cli_documentation/usage_ownership",
    }


def run_migrate(
    request: Mapping[str, object],
    _resources: Mapping[str, bytes],
) -> dict[str, object]:
    """Map the bounded legacy namespace and preserve recognized consumer files."""
    snapshots = _table(request.get("snapshots"), name="snapshots")
    legacy = _table(snapshots.get("legacy_config"), name="snapshots.legacy_config")
    cli_documentation = _table(
        legacy.get("cli_documentation"),
        name="legacy_config.cli_documentation",
    )
    config: dict[str, object] = {}
    recognized: list[str] = []
    if "version" in cli_documentation:
        config["contract_version"] = cli_documentation["version"]
        recognized.append("/cli_documentation/version")
    consumer_owned_workflow = cli_documentation.get("workflow_ownership") == "consumer-owned"
    consumer_owned_usage = cli_documentation.get("usage_ownership") == "consumer-owned"
    if "workflow_ownership" in cli_documentation:
        config["workflow_ownership"] = cli_documentation["workflow_ownership"]
        recognized.append("/cli_documentation/workflow_ownership")
    if "usage_ownership" in cli_documentation:
        config["usage_ownership"] = cli_documentation["usage_ownership"]
        recognized.append("/cli_documentation/usage_ownership")

    raw_signatures = _table(
        snapshots.get("legacy_signatures"),
        name="snapshots.legacy_signatures",
    )
    claims = [
        claim
        for claim in (
            _known_claim(
                raw_signatures,
                "legacy-usage",
                "docs/usage.md",
                ownership="consumer-owned" if consumer_owned_usage else "create-only",
            ),
            _known_claim(
                raw_signatures,
                "legacy-workflow",
                ".github/workflows/cli-docs-check.yml",
                ownership="consumer-owned",
            ),
        )
        if claim is not None
    ]
    workflow_recognized = any(claim["signature_id"] == "legacy-workflow" for claim in claims)
    usage_recognized = any(claim["signature_id"] == "legacy-usage" for claim in claims)
    if consumer_owned_usage and not usage_recognized:
        unknown_usage = _unknown_usage_claim(raw_signatures)
        if unknown_usage is not None:
            claims.append(unknown_usage)
    if consumer_owned_workflow:
        # Relinquished: the consumer keeps the workflow, so migration must not
        # enable CI or lock the file as a referenced input. An unrecognized
        # digest is preserved through the target-bound intent pointer.
        if not workflow_recognized:
            unknown_claim = _unknown_workflow_claim(raw_signatures)
            if unknown_claim is not None:
                claims.append(unknown_claim)
    elif workflow_recognized:
        config.update(
            {
                "profile": "packaged",
                "command_name": "toolname",
                "workflow_path": ".github/workflows/cli-docs-check.yml",
                "ci": {
                    "enabled": True,
                    "runner": "ubuntu-latest",
                    "language": "python",
                    "setup": "uv",
                },
            }
        )
    return {
        "schema_version": "1.0",
        "package": {
            "standard_id": "cli-documentation",
            "version": str(request.get("version")),
            "selector": "latest",
            "config": config,
            "recognized_settings": recognized,
        },
        "claims": claims,
        "findings": [],
    }
