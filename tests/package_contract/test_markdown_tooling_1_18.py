"""Contract tests for markdown-tooling@1.18.

Scaffolded by `project-standards standards cut-successor` from
test_markdown_tooling_1_17.py. The assertions below are the mechanical half of a cut — the
registration, role, and digest facts that hold for every successor. The behavior
assertions that make the cut worth shipping are still to be written; see the
TODO block at the end of this module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "markdown-tooling"
_VERSION = "1.18"
_PREDECESSOR = "1.17"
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


def test_markdown_tooling_1_18_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _payload_dir().joinpath("payload.toml").is_file()


def test_markdown_tooling_1_18_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_payload_dir().joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_markdown_tooling_1_18_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_markdown_tooling_1_18_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


# TODO(before this cut is admitted): port the behavior assertions from
# test_markdown_tooling_1_17.py, which pins these cases:
#   - test_markdown_tooling_1_17__successor__preserves_1_16_and_indexes_complete_payload
#   - test_markdown_tooling_1_17__no_selection__renders_the_1_16_callers
#   - test_markdown_tooling_1_17__no_selection__changes_the_block_only_by_the_staging_note
#   - test_markdown_tooling_1_17__both_checks_disabled__renders_the_1_16_block
#   - test_markdown_tooling_1_17__selected_version__reaches_the_caller_input
#   - test_markdown_tooling_1_17__format_disabled__never_emits_the_selected_version
#   - test_markdown_tooling_1_17__selected_version__reaches_both_local_commands
#   - test_markdown_tooling_1_17__malformed_selection__is_refused_by_the_option_schema
#   - test_markdown_tooling_1_17__malformed_selection__is_refused_by_the_provider
#   - test_markdown_tooling_1_17__unreachable_selection__warns
#   - test_markdown_tooling_1_17__reachable_or_inert_selection__stays_silent
#   - test_markdown_tooling_1_17__reconcile_then_check__is_drift_free
#   - test_markdown_tooling_1_17__workflow_resources__bound_jobs_and_keep_the_default
#   - test_markdown_tooling_1_17__root_workflows__come_from_successor_resources
#   - test_markdown_tooling_1_17__workflow_script__passes_one_exact_spec_to_npx
#   - test_markdown_tooling_1_17__workflow_script__refuses_malformed_input_before_npx
#   - test_markdown_tooling_1_17__workflow_script__runs_the_selected_release_over_a_different_local_install
#   - test_markdown_tooling_1_17__projection_and_catalog__stay_complete_and_default
#   - test_markdown_tooling_1_17__mutable_navigation__names_the_new_authority
