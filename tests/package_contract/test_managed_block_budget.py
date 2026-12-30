"""Every managed instruction block has a byte budget and a length no list can change.

Every agent session loads `AGENTS.md` in full, so a block costs its whole length in every
session, used or not. Two blocks that spelled out configuration reached 5,680 and 14,160
bytes in consumer repositories, and nothing measured them: `size-report` leaves
authenticated managed blocks out of the consumer's own budget (issue #309).

The blocks come from the catalog, so a package that starts contributing one fails here
until it declares a budget. List options come from each option schema, so a new one fails
here until the many-entry configuration below fills it.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

import pytest

from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    AdapterKind,
    ContributionDeclaration,
    JsonObject,
    JsonValue,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)

_ROOT = Path(__file__).resolve().parents[2]


def _markers(standard_id: str) -> tuple[str, str]:
    marker = f"project-standards:{standard_id} -->"
    return f"<!-- BEGIN {marker}\n", f"<!-- END {marker}"


# Bytes from the BEGIN marker through the END marker. The GitHub Workflow routing table is
# loaded on purpose, because most delegated workers change GitHub state without opening the
# skill. Its limit is 2,400 bytes for the lines between the markers.
_BLOCK_BUDGETS = {
    "agent-handoff": 500,
    "github-workflow": 2400 + len("".join(_markers("github-workflow"))),
    "markdown-frontmatter": 500,
    "markdown-tooling": 500,
    "python-tooling": 500,
}

_ENTRIES = 25
_REQUIRED_OPTIONS: dict[str, JsonObject] = {
    # The longest organization login GitHub accepts.
    "github-workflow": {"organization": "a" * 39, "harnesses": ["claude-code", "codex"]},
}


def _many(template: str) -> list[JsonValue]:
    return [template.format(index) for index in range(_ENTRIES)]


# Every list option of a package whose block a provider renders.
_MANY_ENTRY_OPTIONS: dict[str, JsonObject] = {
    "markdown-tooling": {
        "markdown_globs": _many("docs/area-{}/**/*.md"),
        "config_globs": _many("config/area-{}/**/*.json"),
        "exclusions": [
            {"glob": f"vendor/tree-{index}/**", "applies_to": "both", "reason": "Vendored."}
            for index in range(45)
        ],
        "runner_labels": _many("label-{}"),
    },
    "python-tooling": {
        "additional_source_roots": _many("packages/service-{}/src"),
        "additional_dev_dependencies": _many("example-plugin-{}"),
        "ruff": {
            "extend_exclude": _many("generated/{}"),
            "extend_include": _many("tools/{}.pyi"),
            "extend_select": _many("PLR{:04d}"),
            "extend_ignore": _many("PLW{:04d}"),
        },
        "pytest": {
            "markers": _many("lane_{}: a consumer lane"),
            "coverage_exclude_also": _many("pattern_{}"),
            "test_paths": _many("packages/service-{}/tests"),
        },
        "coverage": {"omit": _many("generated/{}/*")},
        "pip_audit": {"ignore_vulnerabilities": _many("PYSEC-2026-{}")},
        "runner_labels": _many("label-{}"),
    },
}
# Options that change which sentences a block holds. None may push it over its budget.
_VARIANTS: dict[str, dict[str, JsonObject]] = {
    "agent-handoff": {"manual": {"startup": "manual", "harnesses": []}},
    "markdown-tooling": {
        "format-only": {"lint": False, "ci": {"lint_caller": False}},
        "lint-only": {"format": False, "ci": {"format_caller": False}},
        "neither": {
            "format": False,
            "lint": False,
            "ci": {"format_caller": False, "lint_caller": False},
        },
    },
    "python-tooling": {
        "consumer-owned-script": {"script_ownership": "consumer-owned"},
        "no-fix-mention": {"agent_instructions": {"include_fix_commands": False}},
        "pyright": {"type_checker": {"name": "pyright", "mode": "strict"}},
    },
}


def _payload(standard_id: str, version: str) -> InstalledPayload:
    root = _ROOT / "standards" / standard_id / "versions" / version
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _blocks() -> dict[tuple[str, str], tuple[InstalledPayload, ContributionDeclaration]]:
    """Return every Markdown block the catalog's default packages contribute."""
    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    found: dict[tuple[str, str], tuple[InstalledPayload, ContributionDeclaration]] = {}
    for package in cast("list[dict[str, str]]", catalog["packages"]):
        if package["role"] != "default":
            continue
        payload = _payload(package["id"], package["version"])
        for contribution in payload.manifest.contributions:
            if contribution.adapter is AdapterKind.MARKDOWN_BLOCK:
                found[package["id"], contribution.target.original] = (payload, contribution)
    return found


_BLOCKS = _blocks()
_each_block = pytest.mark.parametrize(
    ("standard_id", "target"), sorted(_BLOCKS), ids=lambda value: str(value)
)


def _measure(standard_id: str, target: str, options: JsonObject) -> int:
    """Return the block's byte length from its BEGIN marker through its END marker."""
    payload, contribution = _BLOCKS[standard_id, target]
    if contribution.source is not None:
        content = (payload.root / contribution.source.original).read_bytes()
    else:
        assert contribution.provider is not None
        schema = load_option_schema(payload.root, payload.manifest)
        result = invoke_provider(
            ProviderInvocation(
                repo=payload.root,
                payload=payload,
                standard_id=standard_id,
                version=payload.manifest.payload.version,
                provider_id=contribution.provider,
                operation=ProviderOperation.RENDER,
                effective_config=schema.resolve_options(
                    {**_REQUIRED_OPTIONS.get(standard_id, {}), **options}
                ),
                snapshots={
                    "planned_contribution": {
                        "id": contribution.id,
                        "target": target,
                        "adapter": contribution.adapter.value,
                        "scope": contribution.scope,
                    }
                },
            )
        )
        assert result.content is not None
        content = result.content
    begin, end = (marker.encode() for marker in _markers(standard_id))
    return content.index(end) + len(end) - content.index(begin)


def _list_options(schema: Mapping[str, object], prefix: tuple[str, ...] = ()) -> Iterator[str]:
    """Yield every option that takes a list whose length the consumer chooses.

    A list of enumerated values is bounded by its own vocabulary, so it is not one.
    """
    properties = cast("Mapping[str, Mapping[str, object]]", schema.get("properties", {}))
    for name, option in properties.items():
        items = cast("Mapping[str, object]", option.get("items", {}))
        if option.get("type") == "array" and "enum" not in items and "const" not in items:
            yield "/".join((*prefix, name))
        yield from _list_options(option, (*prefix, name))


def _entry_count(options: JsonObject, pointer: str) -> int:
    value: object = options
    for part in pointer.split("/"):
        value = cast("Mapping[str, object]", value).get(part, {})
    return len(cast("list[object]", value))


def test_managed_blocks__every_catalog_block__declares_a_budget() -> None:
    assert {standard_id for standard_id, _target in _BLOCKS} == set(_BLOCK_BUDGETS)


@_each_block
def test_managed_blocks__default_options__fit_the_budget(standard_id: str, target: str) -> None:
    assert _measure(standard_id, target, {}) <= _BLOCK_BUDGETS[standard_id]


@pytest.mark.parametrize(
    ("standard_id", "variant"),
    [(standard_id, name) for standard_id, names in _VARIANTS.items() for name in names],
)
def test_managed_blocks__every_variant__fits_the_budget(standard_id: str, variant: str) -> None:
    options = _VARIANTS[standard_id][variant]
    assert _measure(standard_id, "AGENTS.md", options) <= _BLOCK_BUDGETS[standard_id]


@_each_block
def test_managed_blocks__many_list_entries__do_not_change_the_length(
    standard_id: str, target: str
) -> None:
    options = _MANY_ENTRY_OPTIONS.get(standard_id, {})
    assert _measure(standard_id, target, options) == _measure(standard_id, target, {})


@pytest.mark.parametrize(
    "standard_id",
    sorted(
        {
            standard_id
            for (standard_id, _target), (_payload_, contribution) in _BLOCKS.items()
            if contribution.provider is not None
        }
    ),
)
def test_managed_blocks__every_list_option__is_in_the_many_entry_options(standard_id: str) -> None:
    """Keep the previous test honest when a package gains a list option."""
    payload, _contribution = _BLOCKS[standard_id, "AGENTS.md"]
    schema = json.loads((payload.root / "config.schema.json").read_text(encoding="utf-8"))
    options = _MANY_ENTRY_OPTIONS.get(standard_id, {})

    short = {
        pointer: count
        for pointer in _list_options(schema)
        if (count := _entry_count(options, pointer)) < _ENTRIES
    }
    assert short == {}
