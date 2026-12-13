"""Markdown Tooling 1.17: exact Prettier selection and bounded reusable jobs.

Issue #260: the reusable format job ran a fixed `npx --yes prettier@3.9.6`
with no way to select a version, while the managed instruction blocks told
agents to run a bare `npx prettier` that resolves whatever the checkout has
installed, so local and CI checks could disagree. 1.17 adds an optional
`prettier_version` option that the managed caller passes as a
`prettier-version` input and that versions both local Prettier commands; the
reusable job validates the input itself before running npx.

Issue #279 (markdown-tooling share): both reusable jobs carry
`timeout-minutes: 10`, because a caller job cannot bound a reusable workflow.

The root-workflow byte-parity row is the dual-role contract: this repository's
own `.github/workflows/format.yml` and `lint-markdown.yml` are both the
reusable `@v5` endpoints consumers call and this repository's self-hosted
rendering, so they must equal the successor resources byte for byte.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from project_standards.control_plane.codec import render_lock
from project_standards.control_plane.diagnostics import ActionKind, ControlPlaneError
from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.executor import ApplyRequest, apply_reconciliation
from project_standards.control_plane.planner import PlannerRequest, plan_reconciliation
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.diagnostics import PackageContractError
from project_standards.package_contract.family import load_family_manifest
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    JsonObject,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)
from tests.control_plane.planner_helpers import resolution_request
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = _ROOT / "standards/markdown-tooling"
_PREDECESSOR = _FAMILY / "versions/1.16"
_SUCCESSOR = _FAMILY / "versions/1.17"
_PROJECTION = _ROOT / "src/project_standards/payloads/markdown-tooling/1.17"
_PREDECESSOR_DIGEST = "sha256:78264cc6f3ebcc0f0aafeeb8bbe155ddb41b9c7d1c3ce902086f56893dd5b146"
_SUCCESSOR_CHANGES = frozenset(
    {
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "config.schema.json",
        "payload.toml",
        "providers/markdown_tooling.py",
        "resources/self-host-format.yml",
        "resources/self-host-lint-markdown.yml",
        "schemas/migration-report.schema.json",
        "schemas/provider-input.schema.json",
    }
)
# Distinct from the workflow default so a test can tell the two apart.
_SELECTED = "3.8.3"
# Every rejected form issue #260's amendment names, plus major != 3 and
# shell metacharacters: each must be refused before npx can resolve it.
_MALFORMED = (
    "3.9",
    "3",
    "4.0.0",
    "2.8.8",
    "03.9.6",
    "3.09.6",
    "3.9.06",
    "3.9.6-beta.1",
    "3.9.6+build.5",
    "^3.9.6",
    "~3.9.6",
    ">=3.9.6",
    "3.x",
    "3.9.*",
    "latest",
    "next",
    "npm:prettier@3.9.6",
    "git+https://github.com/prettier/prettier.git",
    "file:../prettier",
    "https://registry.npmjs.org/prettier/-/prettier-3.9.6.tgz",
    " 3.9.6",
    "3.9.6 ",
    "3.9.6\n",
    "3.9.6\nrm -rf .",
    "3.9.6;touch pwned",
    "$(touch pwned)",
    "\uff13.9.6",  # fullwidth digit three
    "3.9.\u0666",  # Arabic-Indic digit six
)


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _payload(root: Path = _SUCCESSOR) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _effective(root: Path, config: JsonObject) -> JsonObject:
    payload = _payload(root)
    return load_option_schema(root, payload.manifest).resolve_options(config)


def _invoke(
    root: Path,
    provider_id: str,
    operation: ProviderOperation,
    effective_config: JsonObject,
    snapshots: JsonObject | None = None,
) -> Any:
    payload = _payload(root)
    return invoke_provider(
        ProviderInvocation(
            repo=root,
            payload=payload,
            standard_id="markdown-tooling",
            version=payload.manifest.payload.version,
            provider_id=provider_id,
            operation=operation,
            effective_config=effective_config,
            snapshots=snapshots or {},
        )
    )


def _render(root: Path, provider_id: str, config: JsonObject) -> str:
    snapshots: JsonObject = (
        {"planned_contribution": {"adapter": "markdown-block", "scope": "block:markdown-tooling"}}
        if provider_id == "render-semantic"
        else {}
    )
    result = _invoke(
        root, provider_id, ProviderOperation.RENDER, _effective(root, config), snapshots
    )
    assert result.content is not None
    return cast("bytes", result.content).decode()


def _workflow(path: Path) -> dict[Any, Any]:
    return cast("dict[Any, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


def _format_script(path: Path) -> str:
    steps = _workflow(path)["jobs"]["prettier"]["steps"]
    step = next(item for item in steps if item["name"] == "Check formatting (Prettier)")
    return str(step["run"])


def _hard_coded_predecessor_version() -> str:
    """Return the Prettier release the 1.16 workflow ran unconditionally."""
    script = _format_script(_PREDECESSOR / "resources/self-host-format.yml")
    match = re.search(r"npx --yes prettier@([0-9.]+) --check", script)
    assert match is not None
    return match.group(1)


def test_markdown_tooling_1_17__successor__preserves_1_16_and_indexes_complete_payload() -> None:
    predecessor_manifest = load_payload_manifest(_PREDECESSOR / "payload.toml")
    predecessor_integrity = validate_payload_integrity(_PREDECESSOR, predecessor_manifest)
    assert predecessor_integrity.aggregate_digest.value == _PREDECESSOR_DIGEST

    predecessor_files = {
        path.relative_to(_PREDECESSOR).as_posix(): path
        for path in payload_tree(_PREDECESSOR)
        if path.is_file()
    }
    successor_files = {
        path.relative_to(_SUCCESSOR).as_posix(): path
        for path in payload_tree(_SUCCESSOR)
        if path.is_file()
    }
    assert successor_files.keys() == predecessor_files.keys()
    for relative in predecessor_files.keys() - _SUCCESSOR_CHANGES:
        assert successor_files[relative].read_bytes() == predecessor_files[relative].read_bytes()
    for relative, predecessor in predecessor_files.items():
        assert (
            successor_files[relative].stat().st_mode & 0o7777 == predecessor.stat().st_mode & 0o7777
        )

    manifest = load_payload_manifest(_SUCCESSOR / "payload.toml")
    integrity = validate_payload_integrity(_SUCCESSOR, manifest)
    indexed = {
        entry.version.value: entry
        for entry in load_family_manifest(_FAMILY / "standard.toml").versions
    }
    assert manifest.payload.version.value == "1.17"
    assert indexed["1.17"].digest == integrity.aggregate_digest
    assert {migration.from_endpoint.value for migration in manifest.migrations} == {
        "package:1.7",
        "package:1.8",
        "package:1.9",
        "package:1.10",
        "package:1.11",
        "package:1.12",
        "package:1.15",
        "package:1.16",
        "legacy:v4-markdown-tooling",
    }
    assert {migration.to_endpoint.value for migration in manifest.migrations} == {"package:1.17"}
    for migration in manifest.migrations:
        # Both self-hosted workflow resources move, and setting the new option in
        # the upgrade reconcile moves the format caller and both blocks, so every
        # inbound route must relock all four.
        assert {
            "contribution:agents-instructions",
            "contribution:claude-instructions",
            "contribution:format-caller",
            "contribution:lint-caller",
        } <= set(migration.affected)


_NO_SELECTION_CONFIGS = [
    pytest.param({}, id="defaults"),
    pytest.param({"prettier_version": ""}, id="explicit-empty"),
    pytest.param(
        {
            "runner_labels": ["self-hosted", "linux"],
            "markdown_globs": ["docs/**/*.md"],
            "exclusions": [
                {"glob": "vendor/**", "applies_to": "both", "reason": "Vendored bytes."}
            ],
        },
        id="customized",
    ),
    pytest.param({"format": False, "ci": {"format_caller": False}}, id="format-disabled"),
]
# Issue #272: the one paragraph 1.17 adds to every instruction block that has a
# check enabled, immediately before the closing completion rule.
_STAGING_NOTE = (
    "\nThese checks read the Git index, so a new or reconciled file is covered only once "
    "staged (`git add`; no commit needed). After a fresh adoption, stage the reconciled "
    "outputs before running them.\n"
)
_COMPLETION_RULE = "\nRun the enabled checks before claiming completion.\n"


def _predecessor_config(config: JsonObject) -> JsonObject:
    return {key: value for key, value in config.items() if key != "prettier_version"}


@pytest.mark.parametrize("config", _NO_SELECTION_CONFIGS)
@pytest.mark.parametrize("provider_id", ["render-format-caller", "render-lint-caller"])
def test_markdown_tooling_1_17__no_selection__renders_the_1_16_callers(
    provider_id: str,
    config: JsonObject,
) -> None:
    """A caller-mode consumer that selects no version sees no caller change."""
    assert _render(_SUCCESSOR, provider_id, config) == _render(
        _PREDECESSOR, provider_id, _predecessor_config(config)
    )


@pytest.mark.parametrize("config", _NO_SELECTION_CONFIGS)
def test_markdown_tooling_1_17__no_selection__changes_the_block_only_by_the_staging_note(
    config: JsonObject,
) -> None:
    """The instruction block is the one unit every enabled consumer sees move (#272)."""
    predecessor = _render(_PREDECESSOR, "render-semantic", _predecessor_config(config))
    assert predecessor.count(_COMPLETION_RULE) == 1
    expected = predecessor.replace(_COMPLETION_RULE, _STAGING_NOTE + _COMPLETION_RULE)
    assert _render(_SUCCESSOR, "render-semantic", config) == expected


def test_markdown_tooling_1_17__both_checks_disabled__renders_the_1_16_block() -> None:
    """With no command rendered there is no corpus to explain, so the block is unchanged."""
    config: JsonObject = {
        "format": False,
        "lint": False,
        "ci": {"format_caller": False, "lint_caller": False},
    }
    assert _render(_SUCCESSOR, "render-semantic", config) == _render(
        _PREDECESSOR, "render-semantic", config
    )


def test_markdown_tooling_1_17__selected_version__reaches_the_caller_input() -> None:
    caller = _render(_SUCCESSOR, "render-format-caller", {"prettier_version": _SELECTED})

    assert f'      prettier-version: "{_SELECTED}"\n' in caller
    inputs = _workflow_from_text(caller)["jobs"]["format"]["with"]
    # A YAML string, so the reusable job's typed `string` input accepts it.
    assert inputs["prettier-version"] == _SELECTED
    # The lint caller has no formatter and must not grow the input.
    lint = _render(_SUCCESSOR, "render-lint-caller", {"prettier_version": _SELECTED})
    assert "prettier-version" not in lint


def test_markdown_tooling_1_17__format_disabled__never_emits_the_selected_version() -> None:
    """With `format = false` the option is inert: the disabled caller stays 1.16 bytes."""
    disabled: JsonObject = {"format": False, "ci": {"format_caller": False}}
    caller = _render(
        _SUCCESSOR, "render-format-caller", {**disabled, "prettier_version": _SELECTED}
    )

    assert "prettier-version" not in caller
    assert "      prettier: false\n" in caller
    assert caller == _render(_PREDECESSOR, "render-format-caller", disabled)
    block = _render(_SUCCESSOR, "render-semantic", {**disabled, "prettier_version": _SELECTED})
    assert "npx prettier" not in block


def test_markdown_tooling_1_17__selected_version__reaches_both_local_commands() -> None:
    block = _render(_SUCCESSOR, "render-semantic", {"prettier_version": _SELECTED})
    prettier_lines = [
        line for line in block.splitlines() if "npx prettier" in line and "--check" in line
    ]

    assert len(prettier_lines) == 2
    assert prettier_lines[0].endswith(f"| xargs -0 -r npx prettier@{_SELECTED} --check --")
    assert prettier_lines[1].startswith(
        f"npx prettier@{_SELECTED} --check --no-error-on-unmatched-pattern -- "
    )
    assert "npx prettier --check" not in block


@pytest.mark.parametrize("value", _MALFORMED)
def test_markdown_tooling_1_17__malformed_selection__is_refused_by_the_option_schema(
    value: str,
) -> None:
    with pytest.raises(PackageContractError):
        _effective(_SUCCESSOR, {"prettier_version": value})


@pytest.mark.parametrize("value", ["4.0.0", "^3.9.6", "3.9.6\n", "npm:prettier@3.9.6"])
@pytest.mark.parametrize("provider_id", ["render-format-caller", "render-semantic"])
def test_markdown_tooling_1_17__malformed_selection__is_refused_by_the_provider(
    provider_id: str,
    value: str,
) -> None:
    """The provider repeats the grammar, so a config that skipped the schema still fails."""
    effective = dict(_effective(_SUCCESSOR, {}))
    effective["prettier_version"] = value
    snapshots: JsonObject = (
        {"planned_contribution": {"adapter": "markdown-block", "scope": "block:markdown-tooling"}}
        if provider_id == "render-semantic"
        else {}
    )
    # The host wraps provider exceptions; the ValueError is the provider's refusal.
    with pytest.raises(ControlPlaneError, match="provider failed with ValueError"):
        _invoke(_SUCCESSOR, provider_id, ProviderOperation.RENDER, effective, snapshots)


def _workflow_from_text(text: str) -> dict[Any, Any]:
    return cast("dict[Any, Any]", yaml.safe_load(text))


def _verify_codes(config: JsonObject) -> list[tuple[str, str]]:
    result = _invoke(
        _SUCCESSOR,
        "verify-format",
        ProviderOperation.VERIFY,
        _effective(_SUCCESSOR, config),
    )
    return [(finding.code, finding.severity) for finding in result.findings]


@pytest.mark.parametrize(
    ("config", "remedy"),
    [
        # The self-hosted remedy must name only open routes: editing the installed
        # workflow would be managed-artifact drift, so it is never suggested.
        pytest.param(
            {"workflow_mode": "self-hosted"},
            'set workflow_mode = "caller" with format_workflow_ownership = "managed" '
            "to pass the selection to CI, or leave prettier_version unset; the "
            "installed workflow is managed and must not be edited",
            id="self-hosted",
        ),
        pytest.param(
            {"format_workflow_ownership": "consumer-owned"},
            "pass prettier-version from the consumer-owned format caller, or set "
            'format_workflow_ownership = "managed"',
            id="consumer-owned",
        ),
    ],
)
def test_markdown_tooling_1_17__unreachable_selection__warns(
    config: JsonObject,
    remedy: str,
) -> None:
    codes = _verify_codes({**config, "prettier_version": _SELECTED})

    assert ("MT-PRETTIER-VERSION-UNREACHABLE", "warning") in codes
    result = _invoke(
        _SUCCESSOR,
        "verify-format",
        ProviderOperation.VERIFY,
        _effective(_SUCCESSOR, {**config, "prettier_version": _SELECTED}),
    )
    hints = [
        finding.hint
        for finding in result.findings
        if finding.code == "MT-PRETTIER-VERSION-UNREACHABLE"
    ]
    assert hints == [remedy]
    assert "align" not in remedy
    # Unset, the same configuration stays silent.
    assert all(code != "MT-PRETTIER-VERSION-UNREACHABLE" for code, _ in _verify_codes(config))


@pytest.mark.parametrize(
    "config",
    [
        pytest.param({"prettier_version": _SELECTED}, id="managed-caller"),
        pytest.param(
            {
                "prettier_version": _SELECTED,
                "workflow_mode": "self-hosted",
                "format": False,
                "ci": {"format_caller": False},
            },
            id="format-disabled",
        ),
    ],
)
def test_markdown_tooling_1_17__reachable_or_inert_selection__stays_silent(
    config: JsonObject,
) -> None:
    assert all(code != "MT-PRETTIER-VERSION-UNREACHABLE" for code, _ in _verify_codes(config))


def test_markdown_tooling_1_17__reconcile_then_check__is_drift_free(tmp_path: Path) -> None:
    """Apply a selection through the real planner, then re-plan: nothing moves."""
    repo = tmp_path / "repo"
    repo.mkdir()
    payloads = (_payload(),)
    configs: dict[str, JsonObject] = {"markdown-tooling": {"prettier_version": _SELECTED}}
    selected = {"markdown-tooling": "1.17"}
    request = PlannerRequest(
        repo,
        resolution_request(payloads, configs=configs, selected_versions=selected),
        payloads,
    )
    control = repo / ".standards"
    control.mkdir()
    (control / "lock.toml").write_bytes(render_lock(request.resolution.previous_lock))
    plan = plan_reconciliation(request)
    assert plan.applicable, plan.findings
    result = apply_reconciliation(ApplyRequest(request, plan))
    assert result.success, result.error_code
    assert result.verification_findings == ()

    caller = (repo / ".github/workflows/format.yml").read_text(encoding="utf-8")
    assert f'prettier-version: "{_SELECTED}"' in caller
    for instructions in ("AGENTS.md", "CLAUDE.md"):
        assert f"npx prettier@{_SELECTED} --check" in (repo / instructions).read_text(
            encoding="utf-8"
        )

    recheck = plan_reconciliation(
        PlannerRequest(
            repo,
            resolution_request(
                payloads,
                configs=configs,
                previous_lock=plan.next_lock,
                selected_versions=selected,
            ),
            payloads,
        )
    )
    assert recheck.applicable, recheck.findings
    assert not [finding for finding in recheck.findings if finding.severity == "error"]
    assert {unit.kind for unit in recheck.units} == {ActionKind.NOOP}


def test_markdown_tooling_1_17__workflow_resources__bound_jobs_and_keep_the_default() -> None:
    """#279's timeout on both jobs; #260's input defaults to the old hard-coded pin."""
    format_resource = _SUCCESSOR / "resources/self-host-format.yml"
    lint_resource = _SUCCESSOR / "resources/self-host-lint-markdown.yml"
    assert _workflow(format_resource)["jobs"]["prettier"]["timeout-minutes"] == 10
    assert _workflow(lint_resource)["jobs"]["lint"]["timeout-minutes"] == 10

    previous = _hard_coded_predecessor_version()
    inputs = _workflow(format_resource)[True]["workflow_call"]["inputs"]
    assert inputs["prettier-version"] == {
        "description": "Exact Prettier 3 release (X.Y.Z) to run; empty selects the default.",
        "required": False,
        "type": "string",
        "default": previous,
    }
    script = _format_script(format_resource)
    assert f'prettier_version="${{PRETTIER_VERSION:-{previous}}}"' in script
    assert "${{ inputs." not in script

    manifest = load_payload_manifest(_SUCCESSOR / "payload.toml")
    digests = {entry.path.normalized.as_posix(): entry.digest.value for entry in manifest.resources}
    assert digests["resources/self-host-format.yml"] == _sha256(format_resource)
    assert digests["resources/self-host-lint-markdown.yml"] == _sha256(lint_resource)


def test_markdown_tooling_1_17__root_workflows__come_from_successor_resources() -> None:
    for resource_path, root_workflow in {
        "resources/self-host-lint-markdown.yml": _ROOT / ".github/workflows/lint-markdown.yml",
        "resources/self-host-format.yml": _ROOT / ".github/workflows/format.yml",
    }.items():
        assert (_SUCCESSOR / resource_path).read_bytes() == root_workflow.read_bytes()


def _stub_npx(tmp_path: Path) -> tuple[Path, Path]:
    """Install an `npx` that records its argv and never formats anything."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "npx.log"
    stub = bin_dir / "npx"
    stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {log}\n', encoding="utf-8")
    stub.chmod(0o755)
    return bin_dir, log


def _run_format_script(
    cwd: Path,
    *,
    prettier_version: str | None,
    path_prefix: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment.pop("PRETTIER_VERSION", None)
    environment.update({"FORMAT_GLOBS": "**/*.json", "FORMAT_EXCLUSIONS": ""})
    if prettier_version is not None:
        environment["PRETTIER_VERSION"] = prettier_version
    if path_prefix is not None:
        environment["PATH"] = f"{path_prefix}{os.pathsep}{environment['PATH']}"
    environment.update(extra_env or {})
    return subprocess.run(
        ["bash", "-c", _format_script(_SUCCESSOR / "resources/self-host-format.yml")],
        cwd=cwd,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize(
    ("prettier_version", "expected"),
    [
        pytest.param(None, "prettier@3.9.6", id="direct-run-no-input"),
        pytest.param("", "prettier@3.9.6", id="explicit-empty"),
        pytest.param(_SELECTED, f"prettier@{_SELECTED}", id="selected"),
        pytest.param("3.10.0", "prettier@3.10.0", id="multi-digit-minor"),
    ],
)
def test_markdown_tooling_1_17__workflow_script__passes_one_exact_spec_to_npx(
    tmp_path: Path,
    prettier_version: str | None,
    expected: str,
) -> None:
    bin_dir, log = _stub_npx(tmp_path)
    work = tmp_path / "work"
    work.mkdir()

    result = _run_format_script(work, prettier_version=prettier_version, path_prefix=bin_dir)

    assert result.returncode == 0, result.stderr
    argv = log.read_text(encoding="utf-8").splitlines()
    assert argv[:3] == ["--yes", expected, "--check"]


@pytest.mark.parametrize("value", _MALFORMED)
def test_markdown_tooling_1_17__workflow_script__refuses_malformed_input_before_npx(
    tmp_path: Path,
    value: str,
) -> None:
    bin_dir, log = _stub_npx(tmp_path)
    work = tmp_path / "work"
    work.mkdir()

    result = _run_format_script(work, prettier_version=value, path_prefix=bin_dir)

    assert result.returncode == 2
    assert "prettier-version must be an exact Prettier 3 release" in result.stderr
    assert not log.exists()
    assert not (work / "pwned").exists()


@pytest.mark.skipif(shutil.which("npx") is None, reason="requires Node's npx")
def test_markdown_tooling_1_17__workflow_script__runs_the_selected_release_over_a_different_local_install(
    tmp_path: Path,
) -> None:
    """The selected release formats the fixture even when the checkout installs another.

    The fixture's own `node_modules/prettier` is a decoy at a different version
    whose binary only drops a marker file. `npx --yes prettier@<v>` must ignore it
    and run the exact release, which then reports the misformatted file and passes
    the clean one. The decoy is what makes it a real selection rather than a reuse
    of the local install, and it is also why the run cannot be fully offline:
    resolving `prettier@<v>` past a non-matching local install needs the registry
    packument, which `npm ci` never caches because a lockfile install fetches
    tarballs by URL. `prefer-offline` serves a warm cache without revalidating and
    reaches the registry only on a miss; plain `offline` passed on a developer
    cache and failed `ENOTCACHED` on a clean hosted runner (v5.30.0).
    """
    pin = _hard_coded_predecessor_version()
    decoy = tmp_path / "node_modules/prettier"
    (decoy / "bin").mkdir(parents=True)
    marker = tmp_path / "decoy-ran"
    (decoy / "package.json").write_text(
        '{"name": "prettier", "version": "3.0.0", "bin": {"prettier": "bin/prettier.cjs"}}\n',
        encoding="utf-8",
    )
    (decoy / "bin/prettier.cjs").write_text(
        f"require('fs').writeFileSync({str(marker)!r}, 'ran'); process.exit(0);\n",
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        '{"name": "fixture", "private": true, "devDependencies": {"prettier": "3.0.0"}}\n',
        encoding="utf-8",
    )
    data = tmp_path / "data"
    data.mkdir()
    (data / "clean.json").write_text('{ "ok": true }\n', encoding="utf-8")
    # Scoped to the fixture data so the decoy's own manifests are never checked.
    environment = {
        "NO_COLOR": "1",
        "npm_config_prefer_offline": "true",
        "FORMAT_GLOBS": "data/**/*.json",
    }

    clean = _run_format_script(tmp_path, prettier_version=pin, extra_env=environment)
    assert clean.returncode == 0, clean.stdout + clean.stderr

    (data / "bad.json").write_text('{"bad":1}', encoding="utf-8")
    failing = _run_format_script(tmp_path, prettier_version=pin, extra_env=environment)
    assert failing.returncode == 1, failing.stdout + failing.stderr
    assert "[warn] data/bad.json" in failing.stdout + failing.stderr
    assert not marker.exists()


def test_markdown_tooling_1_17__projection_and_catalog__stay_complete_and_default() -> None:
    source_files = {
        path.relative_to(_SUCCESSOR).as_posix(): path.read_bytes()
        for path in payload_tree(_SUCCESSOR)
        if path.is_file()
    }
    projected_links = {
        path.relative_to(_PROJECTION).as_posix(): path
        for path in payload_tree(_PROJECTION)
        if path.is_symlink()
    }
    assert projected_links.keys() == source_files.keys()
    for relative, link in projected_links.items():
        assert not link.readlink().is_absolute()
        assert link.resolve(strict=True).read_bytes() == source_files[relative]

    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    advertised = {
        package["version"]: package
        for package in cast("list[dict[str, str]]", catalog["packages"])
        if package["id"] == "markdown-tooling"
    }
    assert advertised["1.16"]["role"] == "retained"
    assert advertised["1.17"]["role"] == "default"
    family = {
        entry.version.value: entry.digest.value
        for entry in load_family_manifest(_FAMILY / "standard.toml").versions
    }
    assert advertised["1.17"]["digest"] == family["1.17"]
    assert (
        "| [`markdown-tooling`](markdown-tooling/README.md) | active | 1.17 | default | consumer |"
    ) in (_ROOT / "standards/catalog.md").read_text(encoding="utf-8")


def test_markdown_tooling_1_17__mutable_navigation__names_the_new_authority() -> None:
    """Family-level readers must resolve the same current payload as the index."""
    for name, expected_link in (
        ("README.md", "versions/1.17/README.md"),
        ("adopt.md", "versions/1.17/adopt.md"),
        ("agent-summary.md", "versions/1.17/agent-summary.md"),
    ):
        content = (_FAMILY / name).read_text(encoding="utf-8")
        assert expected_link in content
        assert "versions/1.16/" not in content
