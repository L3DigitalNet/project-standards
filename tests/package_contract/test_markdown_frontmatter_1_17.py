"""Markdown Frontmatter 1.17: the instruction block points at the skill and stops there.

Issue #309: the block repeated rules the packaged skill already holds, in every agent
session. 1.17 keeps the two things an agent needs before the skill is open: when to use it
and what checks the result. The rows below prove each removed rule is still in the skill.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import load_payload_manifest
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "markdown-frontmatter"
_VERSION = "1.17"
_PREDECESSOR = "1.16"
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


def test_markdown_frontmatter_1_17_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _payload_dir().joinpath("payload.toml").is_file()


def test_markdown_frontmatter_1_17_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_payload_dir().joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_markdown_frontmatter_1_17_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_markdown_frontmatter_1_17_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


_PREDECESSOR_DIR = _ROOT / "standards" / _STANDARD / "versions" / _PREDECESSOR
_PREDECESSOR_DIGEST = "sha256:1666b465031627312bd3e0e28bffb736621f6403b9dd44ee4596c3c5728f1eff"
_BLOCKS = ("agents-instructions.md", "claude-instructions.md")
_SKILL = "skills/markdown-frontmatter/SKILL.md"
_SUCCESSOR_CHANGES = frozenset(
    {
        *_BLOCKS,
        _SKILL,
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "artifacts/agent-summary.md",
        "payload.toml",
        "schemas/provider-input.schema.json",
    }
)


def _read(relative: str, root: Path | None = None) -> str:
    return ((root or _payload_dir()) / relative).read_text(encoding="utf-8")


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


@pytest.mark.parametrize("name", _BLOCKS)
def test_markdown_frontmatter_1_17__block__says_when_to_act_and_what_to_run(name: str) -> None:
    block = _read(name)

    assert "Use the repo-local `markdown-frontmatter` skill before" in block
    assert "`project-standards validate`" in block


@pytest.mark.parametrize(
    "rule",
    [
        "## Required fields (the eleven)",
        "**Quote every string, including dates.**",
        "{doc_type}-{base36-6}-{document-name}",
        "scripts/new-doc-id --scaffold --doc-type",
        "`CLAUDE.md`, `AGENTS.md`, and anything under `.claude/`, `.agents/`, `.codex/`",
    ],
)
def test_markdown_frontmatter_1_17__rule_removed_from_the_block__is_in_the_skill(
    rule: str,
) -> None:
    assert rule in _read(_SKILL)


def test_markdown_frontmatter_1_17__skill__moves_only_its_version_stamps() -> None:
    before = _read(_SKILL, _PREDECESSOR_DIR)

    assert _read(_SKILL) == before.replace("1.16", "1.17").replace("v5.30.0", "v5.32.0")


def test_markdown_frontmatter_1_17__successor__changes_only_the_declared_surfaces() -> None:
    before, after = _files(_PREDECESSOR_DIR), _files(_payload_dir())
    manifest = load_payload_manifest(_PREDECESSOR_DIR / "payload.toml")
    integrity = validate_payload_integrity(_PREDECESSOR_DIR, manifest)

    assert integrity.aggregate_digest.value == _PREDECESSOR_DIGEST
    assert after.keys() == before.keys()
    assert {
        relative
        for relative in before
        if after[relative].read_bytes() != before[relative].read_bytes()
    } == _SUCCESSOR_CHANGES
    stale = re.compile(r"(?<![\d.])1\.16(?!\d)")
    assert {
        relative
        for relative in after
        if relative.endswith((".json", ".md")) and stale.search(_read(relative))
    } <= {"README.md"}
