"""Contract tests for markdown-frontmatter@1.17.

Scaffolded by `project-standards standards cut-successor` from
test_markdown_frontmatter_1_16.py. The assertions below are the mechanical half of a cut — the
registration, role, and digest facts that hold for every successor. The behavior
assertions that make the cut worth shipping are still to be written; see the
TODO block at the end of this module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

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


# TODO(before this cut is admitted): port the behavior assertions from
# test_markdown_frontmatter_1_16.py, which pins these cases:
#   - test_markdown_frontmatter_1_16__id_callout__drops_the_migration_relative_sentence
#   - test_markdown_frontmatter_1_16__predecessor_callout__still_carries_the_sentence
#   - test_markdown_frontmatter_1_16__skill__differs_only_by_the_sentence_and_stamps
#   - test_markdown_frontmatter_1_16__successor__moves_only_the_reviewed_surface
#   - test_markdown_frontmatter_1_16__option_surface__is_unchanged
#   - test_markdown_frontmatter_1_16__predecessor_tree__stays_exact
#   - test_markdown_frontmatter_1_16__catalog_roles__moved_with_the_cut
#   - test_markdown_frontmatter_1_16__documentation_urls__name_the_release_that_ships_them
#   - test_markdown_frontmatter_1_16__machine_readable_payload__carries_no_1_15_reference
#   - test_markdown_frontmatter_1_16__migration_edges__retarget_without_a_new_edge
#   - test_markdown_frontmatter_1_16__projection_and_index__are_complete
