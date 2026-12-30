"""Package-contract proof for the Agent Handoff 1.19 instruction-file cut.

1.19 exists so a repository can keep AGENTS.md as its only instruction file (ADR 0032):
its validator accepts the managed block there for every harness when the control plane
sends `instruction_files = "agents-md"`. This file proves the cut is wired into the
family index, catalog, and projection, and that nothing outside the provider, the
restamped launcher, the version constants, and the documentation moved. The behavior
itself is proven end to end in `tests/test_agents_md_only_consumer.py`.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import cast

from project_standards.package_contract.family import load_family_manifest
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import load_payload_manifest
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "agent-handoff"
_VERSION = "1.19"
_PREDECESSOR_VERSION = "1.18"
_FAMILY = _ROOT / "standards" / _STANDARD
_PREDECESSOR = _FAMILY / "versions" / _PREDECESSOR_VERSION
_SUCCESSOR = _FAMILY / "versions" / _VERSION
_PROJECTION = _ROOT / "src/project_standards/payloads" / _STANDARD / _VERSION
_CATALOG = _ROOT / "catalogs" / "5.toml"
_PREDECESSOR_DIGEST = "sha256:8f2d8c736e4e64baf2ec5901d8fd254cd3fe0e799f29e4aa334e6a090e3135c1"
_HOOK_PATH = "hooks/session-start/session-start"
_SUCCESSOR_CHANGES = frozenset(
    {
        # Version constants every cut advances.
        "payload.toml",
        "schemas/migration-report.schema.json",
        "schemas/provider-input.schema.json",
        # The cut's reason, and its documentation.
        "providers/agent_handoff.py",
        "README.md",
        "adopt.md",
        # Relinked from unchanged source to carry the new version stamp (#229).
        _HOOK_PATH,
    }
)


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["versions"]}


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}


def test_agent_handoff_1_19_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _SUCCESSOR.joinpath("payload.toml").is_file()


def test_agent_handoff_1_19_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_SUCCESSOR.joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_agent_handoff_1_19_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "retained"
    assert entries[_PREDECESSOR_VERSION]["role"] == "retained"


def test_agent_handoff_1_19_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


def test_agent_handoff_1_19__successor__changes_only_the_declared_surfaces() -> None:
    """Preserve every template, policy, and historical byte outside the declared surfaces."""
    predecessor_manifest = load_payload_manifest(_PREDECESSOR / "payload.toml")
    predecessor_integrity = validate_payload_integrity(_PREDECESSOR, predecessor_manifest)
    assert predecessor_integrity.aggregate_digest.value == _PREDECESSOR_DIGEST

    predecessor_files = _files(_PREDECESSOR)
    successor_files = _files(_SUCCESSOR)
    assert successor_files.keys() == predecessor_files.keys()
    changed = {
        relative
        for relative in predecessor_files
        if successor_files[relative].read_bytes() != predecessor_files[relative].read_bytes()
    }
    assert changed == _SUCCESSOR_CHANGES
    for relative, predecessor in predecessor_files.items():
        assert (
            successor_files[relative].stat().st_mode & 0o777 == predecessor.stat().st_mode & 0o777
        )


def test_agent_handoff_1_19__launcher__keeps_the_strip_policy() -> None:
    """Keep `-s -w` (#228): symbol table and DWARF gone, panic table retained."""
    binary = (_SUCCESSOR / _HOOK_PATH).read_bytes()
    assert b".gopclntab" in binary
    assert b".debug_info" not in binary


def test_agent_handoff_1_19__identity__is_complete_and_current() -> None:
    manifest = load_payload_manifest(_SUCCESSOR / "payload.toml")
    integrity = validate_payload_integrity(_SUCCESSOR, manifest)
    family = load_family_manifest(_FAMILY / "standard.toml")
    indexed = {entry.version.value: entry for entry in family.versions}

    assert manifest.payload.version.value == _VERSION
    assert indexed[_VERSION].digest == integrity.aggregate_digest
    assert {migration.to_endpoint.value for migration in manifest.migrations} == {"package:1.19"}

    catalog = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    roles = {
        package["version"]: package["role"]
        for package in cast("list[dict[str, str]]", catalog["packages"])
        if package["id"] == _STANDARD
    }
    assert roles[_PREDECESSOR_VERSION] == "retained"
    assert roles[_VERSION] == "retained"
    assert "| [`agent-handoff`](agent-handoff/README.md) | active | 1.19 | retained |" in (
        _ROOT / "standards/catalog.md"
    ).read_text(encoding="utf-8")


def test_agent_handoff_1_19__schemas__carry_no_predecessor_version_reference() -> None:
    """Guard the copied-payload failure mode: schema constants left pointing at 1.18."""
    successor_text = {
        relative: path.read_text(encoding="utf-8")
        for relative, path in _files(_SUCCESSOR).items()
        if path.suffix in {".json", ".toml", ".md", ".py", ".yaml"}
    }
    stale = {
        relative
        for relative, text in successor_text.items()
        if re.search(r"(?<!\d)1\.18(?!\d)", text) and relative not in {"adopt.md", "README.md"}
    }
    assert stale == set(), "1.19 payload files still reference the 1.18 predecessor"


def test_agent_handoff_1_19__payload_projection__matches_successor() -> None:
    source_files = {relative: path.read_bytes() for relative, path in _files(_SUCCESSOR).items()}
    projected_links = {
        path.relative_to(_PROJECTION).as_posix(): path
        for path in payload_tree(_PROJECTION)
        if path.is_symlink()
    }

    assert source_files, "the successor payload must exist before it can be projected"
    assert projected_links.keys() == source_files.keys()
    for relative, link in projected_links.items():
        assert not link.readlink().is_absolute()
        assert link.resolve(strict=True).read_bytes() == source_files[relative]
