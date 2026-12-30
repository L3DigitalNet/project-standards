"""Contract tests for agent-handoff@1.20.

Scaffolded by `project-standards standards cut-successor` from
test_agent_handoff_1_19.py. The assertions below are the mechanical half of a cut — the
registration, role, and digest facts that hold for every successor. The behavior
assertions that make the cut worth shipping are still to be written; see the
TODO block at the end of this module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "agent-handoff"
_VERSION = "1.20"
_PREDECESSOR = "1.19"
_CATALOG = _ROOT / "catalogs" / "5.toml"


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(
        (_ROOT / "standards" / _STANDARD / "standard.toml").read_text(encoding="utf-8")
    )
    return {entry["version"]: entry for entry in raw["versions"]}


def _payload_dir() -> Path:
    return _ROOT / "standards" / _STANDARD / "versions" / _VERSION


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}


def test_agent_handoff_1_20_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _payload_dir().joinpath("payload.toml").is_file()


def test_agent_handoff_1_20_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_payload_dir().joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_agent_handoff_1_20_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_agent_handoff_1_20_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


# TODO(before this cut is admitted): port the behavior assertions from
# test_agent_handoff_1_19.py, which pins these cases:
#   - test_agent_handoff_1_19_is_indexed_by_its_family
#   - test_agent_handoff_1_19_payload_declares_its_own_version
#   - test_agent_handoff_1_19_catalog_roles_moved_with_the_cut
#   - test_agent_handoff_1_19_catalog_and_family_agree_on_the_digest
#   - test_agent_handoff_1_19__successor__changes_only_the_declared_surfaces
#   - test_agent_handoff_1_19__launcher__keeps_the_strip_policy
#   - test_agent_handoff_1_19__identity__is_complete_and_current
#   - test_agent_handoff_1_19__schemas__carry_no_predecessor_version_reference
#   - test_agent_handoff_1_19__payload_projection__matches_successor
