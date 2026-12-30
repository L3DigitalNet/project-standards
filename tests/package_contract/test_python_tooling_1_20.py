"""Contract tests for python-tooling@1.20.

Scaffolded by `project-standards standards cut-successor` from
test_python_tooling_1_19.py. The assertions below are the mechanical half of a cut — the
registration, role, and digest facts that hold for every successor. The behavior
assertions that make the cut worth shipping are still to be written; see the
TODO block at the end of this module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "python-tooling"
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


def test_python_tooling_1_20_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _payload_dir().joinpath("payload.toml").is_file()


def test_python_tooling_1_20_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_payload_dir().joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_python_tooling_1_20_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_python_tooling_1_20_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


# TODO(before this cut is admitted): port the behavior assertions from
# test_python_tooling_1_19.py, which pins these cases:
#   - test_ordinary
#   - test_ordinary
#   - test_slow_path
#   - test_slow_path
#   - test_python_tooling_1_19__default_adoption__passes_the_rendered_gate
#   - test_python_tooling_1_19__performance_only_suite__exits_5
#   - test_python_tooling_1_19__reported_consumer_shape__fails_on_1_18_and_passes_on_1_19
#   - test_python_tooling_1_19__every_selected_marker__is_registered
#   - test_python_tooling_1_19__consumer_performance_marker__is_kept_and_not_duplicated
#   - test_python_tooling_1_19__other_consumer_markers__gain_the_package_marker_last
#   - test_python_tooling_1_19__every_gate_form__runs_the_ci_selection
#   - test_python_tooling_1_19__performance_lane__stays_ci_only
#   - test_python_tooling_1_19__static_resources__match_the_default_render
#   - test_python_tooling_1_19__option_surface__is_unchanged
#   - test_python_tooling_1_19__non_bmp_marker_text__renders_parseable_toml
#   - test_python_tooling_1_19__missing_root_hint__does_not_promise_a_passing_gate
#   - test_python_tooling_1_19__adoption_guide__states_the_collected_test_requirement
#   - test_python_tooling_1_19__versioned_guidance__records_the_selection_change
#   - test_python_tooling_1_19__predecessor_tree_and_activation_stay_exact
#   - test_python_tooling_1_19__machine_readable_payload__carries_no_1_18_reference
#   - test_python_tooling_1_19__migration_edges__retarget_without_a_new_edge
#   - test_python_tooling_1_19__projection_and_index__are_complete
#   - test_python_tooling_1_19__mutable_navigation__names_the_new_authority
