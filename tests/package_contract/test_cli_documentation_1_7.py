"""Contract tests for cli-documentation@1.7.

Scaffolded by `project-standards standards cut-successor` from
test_cli_documentation_1_6.py. The first block holds the mechanical facts of the
cut; the rest pins issue #276: an optional `ci.runner_labels` list rendered as a
multi-label `runs-on`, mutually exclusive with the single `runner` string, and a
top-level `permissions: contents: read` in every rendered workflow.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest
import yaml

from project_standards.control_plane.diagnostics import ControlPlaneError
from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.diagnostics import PackageContractError
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    JsonObject,
    ProviderEffect,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "cli-documentation"
_VERSION = "1.7"
_PREDECESSOR = "1.6"
_CATALOG = _ROOT / "catalogs" / "5.toml"
_FAMILY = _ROOT / "standards" / _STANDARD
_PREDECESSOR_DIR = _FAMILY / "versions" / _PREDECESSOR
_SUCCESSOR_DIR = _FAMILY / "versions" / _VERSION
_PREDECESSOR_DIGEST = "sha256:7c6e609bdccdf526cb1426b817b26efcc5622552138ac5e826d917aad91c09ba"
_CHANGED_RESOURCES = {
    "README.md",
    "adopt.md",
    "agent-summary.md",
    "config.schema.json",
    "payload.toml",
    "providers/cli_documentation.py",
    "schemas/migration-report.schema.json",
    "schemas/provider-input.schema.json",
}
_WORKFLOW_PATH = ".github/workflows/cli-docs-check.yml"
_TOOLCHAINS = (("python", "uv"), ("go", "go"), ("generic", "none"))


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["versions"]}


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}


def _payload_at(root: Path) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _resolve(root: Path, configured: JsonObject) -> JsonObject:
    payload = _payload_at(root)
    return load_option_schema(root, payload.manifest).resolve_options(configured)


def _ci_config(ci: Mapping[str, object], *, profile: str = "packaged") -> JsonObject:
    configured: dict[str, object] = {
        "profile": profile,
        "workflow_path": _WORKFLOW_PATH,
        "ci": {"enabled": True, **ci},
    }
    if profile != "script":
        configured["command_name"] = "toolname"
    return cast("JsonObject", configured)


def _invoke(
    root: Path,
    provider_id: str,
    operation: ProviderOperation,
    config: JsonObject,
    *,
    snapshots: JsonObject | None = None,
):
    payload = _payload_at(root)
    return invoke_provider(
        ProviderInvocation(
            repo=_ROOT,
            payload=payload,
            standard_id=_STANDARD,
            version=payload.manifest.payload.version,
            provider_id=provider_id,
            operation=operation,
            effective_config=config,
            snapshots=snapshots or {},
        )
    )


def _render(root: Path, config: JsonObject) -> bytes:
    result = _invoke(root, "render-workflow", ProviderOperation.RENDER, config)
    assert result.effect is ProviderEffect.CONTENT
    assert result.content is not None
    return result.content


def _workflow_snapshot(workflow: bytes) -> JsonObject:
    return {
        "referenced_input_content": [
            {
                "standard_id": _STANDARD,
                "extension_id": "workflow",
                "path": _WORKFLOW_PATH,
                "content_base64": base64.b64encode(workflow).decode(),
            }
        ]
    }


def _go_steps() -> list[dict[str, object]]:
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config({"runner": "ubuntu-latest", "language": "go", "setup": "go"}),
    )
    document = yaml.safe_load(_render(_SUCCESSOR_DIR, config))
    return document["jobs"]["cli-docs-check"]["steps"]


def test_cli_documentation_1_7_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _SUCCESSOR_DIR.joinpath("payload.toml").is_file()


def test_cli_documentation_1_7_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_SUCCESSOR_DIR.joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION
    # The V4 migration identifier tracks its destination version, as every
    # earlier cut renamed it (legacy-v4-to-1-4, -1-5, -1-6).
    assert manifest["migrations"][0]["id"] == "legacy-v4-to-1-7"
    assert manifest["migrations"][0]["to"] == f"package:{_VERSION}"


def test_cli_documentation_1_7_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_cli_documentation_1_7_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


def test_cli_docs_1_7__predecessor_is_immutable_and_only_declared_resources_changed() -> None:
    predecessor = _payload_at(_PREDECESSOR_DIR)
    successor = _payload_at(_SUCCESSOR_DIR)
    predecessor_files = {
        path.relative_to(_PREDECESSOR_DIR).as_posix()
        for path in payload_tree(_PREDECESSOR_DIR)
        if path.is_file()
    }
    successor_files = {
        path.relative_to(_SUCCESSOR_DIR).as_posix()
        for path in payload_tree(_SUCCESSOR_DIR)
        if path.is_file()
    }

    assert predecessor.integrity.aggregate_digest.value == _PREDECESSOR_DIGEST
    assert _family_versions()[_PREDECESSOR]["digest"] == _PREDECESSOR_DIGEST
    assert successor.integrity.aggregate_digest.value == _family_versions()[_VERSION]["digest"]
    assert predecessor_files == successor_files
    for relative in predecessor_files - _CHANGED_RESOURCES:
        assert (_PREDECESSOR_DIR / relative).read_bytes() == (
            _SUCCESSOR_DIR / relative
        ).read_bytes()


def test_cli_docs_1_7__provider_identity_schemas_match_selected_version() -> None:
    provider_input = json.loads((_SUCCESSOR_DIR / "schemas/provider-input.schema.json").read_text())
    migration_report = json.loads(
        (_SUCCESSOR_DIR / "schemas/migration-report.schema.json").read_text()
    )

    assert provider_input["properties"]["version"]["const"] == _VERSION
    assert migration_report["properties"]["package"]["properties"]["version"]["const"] == (_VERSION)


@pytest.mark.parametrize(("language", "setup"), _TOOLCHAINS)
def test_cli_docs_1_7__runner_labels__render_a_multi_label_runs_on(
    language: str, setup: str
) -> None:
    labels = ["self-hosted", "linux", "x64", "pool-label"]
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config({"runner_labels": labels, "language": language, "setup": setup}),
    )
    rendered = _render(_SUCCESSOR_DIR, config).decode()

    assert yaml.safe_load(rendered)["jobs"]["cli-docs-check"]["runs-on"] == labels
    assert (
        '    runs-on:\n      - "self-hosted"\n      - "linux"\n      - "x64"\n'
        '      - "pool-label"\n'
    ) in rendered


def test_cli_docs_1_7__runner_labels__yaml_keyword_labels_stay_strings() -> None:
    # The label alphabet admits YAML 1.1 keywords and integers; a plain scalar
    # would hand the runner a boolean or a number instead of the configured label.
    labels = ["true", "on", "1", "null"]
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config({"runner_labels": labels, "language": "generic", "setup": "none"}),
    )
    document = yaml.safe_load(_render(_SUCCESSOR_DIR, config))

    assert document["jobs"]["cli-docs-check"]["runs-on"] == labels


@pytest.mark.parametrize(("language", "setup"), _TOOLCHAINS)
def test_cli_docs_1_7__single_runner__renders_1_6_bytes_plus_permissions(
    language: str, setup: str
) -> None:
    ci: JsonObject = {"runner": "ubuntu-latest", "language": language, "setup": setup}
    predecessor = _render(_PREDECESSOR_DIR, _resolve(_PREDECESSOR_DIR, _ci_config(ci))).decode()
    successor = _render(_SUCCESSOR_DIR, _resolve(_SUCCESSOR_DIR, _ci_config(ci))).decode()

    assert successor == predecessor.replace(
        "\n\nenv:\n", "\n\npermissions:\n  contents: read\n\nenv:\n", 1
    )
    assert successor != predecessor


@pytest.mark.parametrize(("language", "setup"), _TOOLCHAINS)
def test_cli_docs_1_7__workflow__declares_read_only_contents_permission(
    language: str, setup: str
) -> None:
    for ci in (
        {"runner": "ubuntu-latest", "language": language, "setup": setup},
        {"runner_labels": ["self-hosted", "linux"], "language": language, "setup": setup},
    ):
        document = yaml.safe_load(_render(_SUCCESSOR_DIR, _resolve(_SUCCESSOR_DIR, _ci_config(ci))))

        assert document["permissions"] == {"contents": "read"}
        assert "permissions" not in document["jobs"]["cli-docs-check"]


def test_cli_docs_1_7__schema__runner_and_runner_labels_are_mutually_exclusive() -> None:
    both = _ci_config(
        {
            "runner": "ubuntu-latest",
            "runner_labels": ["self-hosted"],
            "language": "python",
            "setup": "uv",
        }
    )

    with pytest.raises(PackageContractError, match=r"violate schema at ci\.runner_labels"):
        _resolve(_SUCCESSOR_DIR, both)


@pytest.mark.parametrize(
    "configured",
    [
        pytest.param(
            _ci_config({"language": "python", "setup": "uv"}),
            id="enabled-without-any-runner",
        ),
        pytest.param(
            _ci_config({"runner_labels": [], "language": "python", "setup": "uv"}),
            id="enabled-with-empty-labels",
        ),
        pytest.param(
            _ci_config({"runner_labels": ["self hosted"], "language": "python", "setup": "uv"}),
            id="label-with-whitespace",
        ),
        pytest.param(
            _ci_config({"runner_labels": ["-leading"], "language": "python", "setup": "uv"}),
            id="label-with-leading-punctuation",
        ),
        pytest.param(
            _ci_config({"runner_labels": ["linux", "linux"], "language": "python", "setup": "uv"}),
            id="duplicate-labels",
        ),
        pytest.param({"ci": {"enabled": False, "runner_labels": ["linux"]}}, id="disabled-ci"),
    ],
)
def test_cli_docs_1_7__schema__rejects_invalid_runner_selection(configured: JsonObject) -> None:
    with pytest.raises(PackageContractError, match="package options violate schema"):
        _resolve(_SUCCESSOR_DIR, configured)


def test_cli_docs_1_7__schema__keeps_1_6_toolchain_matching() -> None:
    for language, setup in (("go", "uv"), ("python", "go"), ("generic", "go")):
        configured = _ci_config({"runner_labels": ["linux"], "language": language, "setup": setup})
        with pytest.raises(PackageContractError, match="package options violate schema"):
            _resolve(_SUCCESSOR_DIR, configured)
    assert _resolve(_SUCCESSOR_DIR, {})["ci"] == {
        "enabled": False,
        "runner": None,
        "runner_labels": [],
        "language": None,
        "setup": None,
    }


def test_cli_docs_1_7__provider__refuses_both_runner_options_without_the_schema() -> None:
    # Options that never crossed the schema must still not render a silent
    # precedence; the control plane wraps the provider's ValueError.
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config({"runner": "ubuntu-latest", "language": "python", "setup": "uv"}),
    )
    raw_ci = config["ci"]
    assert isinstance(raw_ci, dict)
    ci = dict(raw_ci)
    ci["runner_labels"] = ["self-hosted"]
    config = cast("JsonObject", {**config, "ci": ci})

    with pytest.raises(ControlPlaneError) as raised:
        _render(_SUCCESSOR_DIR, config)
    cause = raised.value.__cause__
    assert isinstance(cause, ValueError)
    assert "mutually exclusive" in str(cause)


def test_cli_docs_1_7__verify__accepts_exact_render_and_reports_drift() -> None:
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config({"runner_labels": ["self-hosted", "linux"], "language": "go", "setup": "go"}),
    )
    content = _render(_SUCCESSOR_DIR, config)

    exact = _invoke(
        _SUCCESSOR_DIR,
        "verify-workflow",
        ProviderOperation.VERIFY,
        config,
        snapshots=_workflow_snapshot(content),
    )
    drift = _invoke(
        _SUCCESSOR_DIR,
        "verify-workflow",
        ProviderOperation.VERIFY,
        config,
        snapshots=_workflow_snapshot(content + b"# drift\n"),
    )

    assert exact.findings == ()
    assert [finding.code for finding in drift.findings] == ["CLI-DOCS-DRIFT"]


def test_cli_docs_1_7__verify__reports_a_1_6_rendering_as_drift() -> None:
    # The upgrade path the adoption guide documents: a workflow published from a
    # 1.6 rendering lacks the permissions block and must be re-rendered.
    ci: JsonObject = {"runner": "ubuntu-latest", "language": "python", "setup": "uv"}
    old = _render(_PREDECESSOR_DIR, _resolve(_PREDECESSOR_DIR, _ci_config(ci)))
    result = _invoke(
        _SUCCESSOR_DIR,
        "verify-workflow",
        ProviderOperation.VERIFY,
        _resolve(_SUCCESSOR_DIR, _ci_config(ci)),
        snapshots=_workflow_snapshot(old),
    )

    assert [finding.code for finding in result.findings] == ["CLI-DOCS-DRIFT"]


def test_cli_docs_1_7__verify__still_accepts_the_exact_legacy_workflow() -> None:
    # The 1.7 schema adds `ci.runner_labels = []` to every resolved migrated
    # configuration; that default must not cost a migrated V4 consumer the
    # exact-legacy acceptance it had under 1.6.
    config = _resolve(
        _SUCCESSOR_DIR,
        {
            "contract_version": "1.0",
            "profile": "packaged",
            "command_name": "toolname",
            "workflow_path": _WORKFLOW_PATH,
            "workflow_ownership": "referenced",
            "ci": {"enabled": True, "runner": "ubuntu-latest", "language": "python", "setup": "uv"},
        },
    )
    legacy = (_SUCCESSOR_DIR / "resources/legacy-cli-docs-check.yml").read_bytes()
    result = _invoke(
        _SUCCESSOR_DIR,
        "verify-workflow",
        ProviderOperation.VERIFY,
        config,
        snapshots=_workflow_snapshot(legacy),
    )

    assert result.findings == ()


@pytest.mark.parametrize("package", [".", "./cmd/toolname", "./internal/tools/tool-name"])
def test_cli_docs_1_7__go_package_selector_accepts_one_explicit_package(package: str) -> None:
    validate = next(
        step for step in _go_steps() if step.get("name") == "Validate command selection"
    )
    completed = subprocess.run(
        ("bash", "-euo", "pipefail", "-c", str(validate["run"])),
        env={**os.environ, "CLI_DOCS_COMMAND": "toolname", "CLI_DOCS_GO_PACKAGE": package},
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize("package", ["", "../cmd/toolname", "./cmd/...", "$(id)"])
def test_cli_docs_1_7__go_package_selector_rejects_unsafe_input(package: str) -> None:
    validate = next(
        step for step in _go_steps() if step.get("name") == "Validate command selection"
    )
    completed = subprocess.run(
        ("bash", "-euo", "pipefail", "-c", str(validate["run"])),
        env={**os.environ, "CLI_DOCS_COMMAND": "toolname", "CLI_DOCS_GO_PACKAGE": package},
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 2


@pytest.mark.parametrize("profile", ["script", "packaged-deep"])
def test_cli_docs_1_7__runner_labels__render_for_every_documentation_profile(
    profile: str,
) -> None:
    # The documentation profile does not reach the workflow renderer; these two
    # cases witness that for the profiles `_ci_config` does not default to.
    labels = ["self-hosted", "linux"]
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config(
            {"runner_labels": labels, "language": "generic", "setup": "none"}, profile=profile
        ),
    )
    document = yaml.safe_load(_render(_SUCCESSOR_DIR, config))

    assert config["profile"] == profile
    assert document["jobs"]["cli-docs-check"]["runs-on"] == labels
    assert document["permissions"] == {"contents": "read"}


def test_cli_docs_1_7__empty_runner_labels__is_unset_and_selects_the_single_runner() -> None:
    explicit = _resolve(
        _SUCCESSOR_DIR,
        _ci_config(
            {"runner": "ubuntu-latest", "runner_labels": [], "language": "python", "setup": "uv"}
        ),
    )
    defaulted = _resolve(
        _SUCCESSOR_DIR,
        _ci_config({"runner": "ubuntu-latest", "language": "python", "setup": "uv"}),
    )
    rendered = _render(_SUCCESSOR_DIR, explicit)

    assert rendered == _render(_SUCCESSOR_DIR, defaulted)
    assert '    runs-on: "ubuntu-latest"\n' in rendered.decode()


def test_cli_docs_1_7__null_runner__is_unset_and_labels_select_the_runner() -> None:
    # The schema declares `runner` as string-or-null with a null default, so an
    # explicit null is the unset value, not a second declaration.
    config = _resolve(
        _SUCCESSOR_DIR,
        _ci_config(
            {"runner": None, "runner_labels": ["linux"], "language": "python", "setup": "uv"}
        ),
    )
    document = yaml.safe_load(_render(_SUCCESSOR_DIR, config))

    assert document["jobs"]["cli-docs-check"]["runs-on"] == ["linux"]


def test_cli_docs_1_7__schema__rejects_null_runner_labels() -> None:
    configured = _ci_config(
        {"runner": "ubuntu-latest", "runner_labels": None, "language": "python", "setup": "uv"}
    )

    with pytest.raises(PackageContractError, match=r"violate schema at ci\.runner_labels"):
        _resolve(_SUCCESSOR_DIR, configured)


@pytest.mark.parametrize(
    "ci",
    [
        pytest.param({"enabled": False, "runner_labels": ["linux"]}, id="disabled-with-labels"),
        pytest.param({"runner_labels": ["linux"]}, id="enabled-omitted-with-labels"),
        pytest.param({"enabled": False, "runner": "ubuntu-latest"}, id="disabled-with-runner"),
    ],
)
def test_cli_docs_1_7__provider__refuses_runner_selection_with_ci_disabled(
    ci: dict[str, object],
) -> None:
    # Direct provider boundary: these options never crossed the schema, which
    # rejects the same combinations.
    config = cast("JsonObject", {"workflow_path": _WORKFLOW_PATH, "ci": ci})

    for provider_id, operation in (
        ("render-workflow", ProviderOperation.RENDER),
        ("verify-workflow", ProviderOperation.VERIFY),
    ):
        with pytest.raises(ControlPlaneError) as raised:
            _invoke(_SUCCESSOR_DIR, provider_id, operation, config)
        cause = raised.value.__cause__
        assert isinstance(cause, ValueError)
        assert "disabled CI must not select a runner" in str(cause)


def test_cli_docs_1_7__verify__legacy_acceptance_rejects_explicit_null_labels() -> None:
    # Only the resolved empty default is normalized away; a null the schema never
    # admits must not inherit the exact-legacy acceptance 1.6 also denied it.
    config = cast(
        "JsonObject",
        {
            "contract_version": "1.0",
            "profile": "packaged",
            "command_name": "toolname",
            "workflow_path": _WORKFLOW_PATH,
            "workflow_ownership": "referenced",
            "ci": {
                "enabled": True,
                "runner": "ubuntu-latest",
                "runner_labels": None,
                "language": "python",
                "setup": "uv",
            },
        },
    )
    legacy = (_SUCCESSOR_DIR / "resources/legacy-cli-docs-check.yml").read_bytes()
    result = _invoke(
        _SUCCESSOR_DIR,
        "verify-workflow",
        ProviderOperation.VERIFY,
        config,
        snapshots=_workflow_snapshot(legacy),
    )

    assert [finding.code for finding in result.findings] == ["CLI-DOCS-DRIFT"]
