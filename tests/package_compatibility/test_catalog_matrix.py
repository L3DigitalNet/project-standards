from __future__ import annotations

import shutil
import subprocess
from itertools import combinations
from pathlib import Path
from typing import Any, cast

import pytest

from project_standards.control_plane.bootstrap import initialize_control_plane
from project_standards.control_plane.cli import build_planner_request
from project_standards.control_plane.codec import parse_lock
from project_standards.control_plane.command_resolution import (
    CommandResolutionError,
    resolve_selected_package,
)
from project_standards.control_plane.config_edit import set_standard_version
from project_standards.control_plane.diagnostics import ActionKind, ControlPlaneError
from project_standards.control_plane.distribution import InstalledDistribution
from project_standards.control_plane.executor import ApplyRequest, apply_reconciliation
from project_standards.control_plane.migration import plan_legacy_migration
from project_standards.control_plane.planner import plan_reconciliation
from project_standards.control_plane.provider_subprocess import python_worker_argv
from project_standards.package_contract.catalog import (
    CatalogRole,
    load_catalog_source,
    render_shipping_catalog,
)
from project_standards.package_contract.family import load_family_manifest
from project_standards.package_contract.payload import (
    PayloadAvailability,
    load_payload_manifest,
)
from tests.package_compatibility.matrix import (
    LifecycleResult,
    catalog_default_ids,
    enable_standard,
    exercise_fresh_lifecycle,
    exercise_migrated_lifecycle,
    exercise_partial_migrated_lifecycle,
    legacy_migratable_ids,
    partial_legacy_config,
    seed_consumer_pyproject,
)
from tests.payload_tree import payload_tree

pytestmark = pytest.mark.compatibility

_DEFAULTS = catalog_default_ids()
_PAIRS = tuple(combinations(_DEFAULTS, 2))
# Every legacy row is a reduction of what a V4 configuration actually enrolled,
# so it is drawn from the migratable defaults rather than from every default.
# A catalog-5-only package has no V4 namespace to select, and adopting one after
# a migration is a second adoption pass: the migration has already materialized
# the other packages' shared-surface blocks, so the newcomer's block appends
# after them, while the lifecycle's disable-and-re-enable recreates all blocks in
# one pass and therefore sorts them. Both orders are correct — managed blocks
# keep their position and new ones append — but only a single-pass adoption can
# satisfy the byte-identical re-enable assertion. The fresh rows carry the
# catalog-5-only packages' full pair and full-set coverage.
_LEGACY_DEFAULTS = legacy_migratable_ids()
_PARTIAL_MIGRATION_ROWS = tuple((standard_id,) for standard_id in _LEGACY_DEFAULTS) + tuple(
    tuple(candidate for candidate in _LEGACY_DEFAULTS if candidate != omitted)
    for omitted in _LEGACY_DEFAULTS
)
_MANDATORY_GROUPS = (
    ("python-tooling", "agent-handoff", "markdown-tooling"),
    ("adr", "markdown-frontmatter"),
    ("project-spec", "markdown-frontmatter"),
)
_ROOT = Path(__file__).resolve().parents[2]
_ARTIFACT_STATES = _ROOT / "tests/fixtures/package_compatibility/legacy/artifact-states"
_ALL_NAMESPACES = (
    _ROOT / "tests/fixtures/package_compatibility/legacy/all-namespaces/.project-standards.yml"
)
# These exact predecessors are historical correction authorities, not aliases for
# the immediately previous release. The moving successor is always the active
# Catalog 5 default so a catalog promotion cannot leave this matrix stale.
_CORRECTION_PREDECESSORS = (
    ("agent-handoff", "1.3"),
    ("cli-documentation", "1.2"),
    ("markdown-frontmatter", "1.4"),
    ("markdown-tooling", "1.7"),
    ("project-spec", "1.3"),
    ("python-tooling", "1.7"),
)
_AUTHORING_CATALOG = load_catalog_source(_ROOT / "catalogs/5.toml")
_CATALOG_DEFAULT_VERSIONS = {
    entry.id: entry.version.value
    for entry in _AUTHORING_CATALOG.packages
    if entry.role is CatalogRole.DEFAULT
}
_CORRECTION_TRANSITIONS = tuple(
    (standard_id, predecessor, _CATALOG_DEFAULT_VERSIONS[standard_id])
    for standard_id, predecessor in _CORRECTION_PREDECESSORS
)
_SHIPPING_TRANSITIONS = tuple(
    (
        standard_id,
        max(
            (
                entry.version
                for entry in _AUTHORING_CATALOG.packages
                if entry.id == standard_id and entry.role is CatalogRole.RETAINED
            ),
            key=lambda version: version.sort_key,
        ).value,
        successor,
    )
    for standard_id, _, successor in _CORRECTION_TRANSITIONS
)


@pytest.fixture(autouse=True)
def deny_provider_child_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit only the one control-plane worker required by direct dispatch."""
    real_popen = subprocess.Popen

    def guarded_popen(args: Any, *pargs: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        command = list(cast("list[object] | tuple[object, ...]", args))
        expected = list(python_worker_argv())
        if command[:-1] != expected or not isinstance(command[-1], str):
            pytest.fail("package compatibility provider attempted an undeclared child process")
        return cast("subprocess.Popen[bytes]", real_popen(args, *pargs, **kwargs))

    monkeypatch.setattr(subprocess, "Popen", guarded_popen)


def _assert_distribution_parity(source: LifecycleResult, wheel: LifecycleResult) -> None:
    assert wheel.actions == source.actions
    assert wheel.snapshot == source.snapshot


def _exercise_both(
    tmp_path: Path,
    source: InstalledDistribution,
    wheel: InstalledDistribution,
    standard_ids: tuple[str, ...],
    *,
    migrated: bool,
) -> None:
    exercise = exercise_migrated_lifecycle if migrated else exercise_fresh_lifecycle
    source_result = exercise(tmp_path / "source", source, standard_ids)
    wheel_result = exercise(tmp_path / "wheel", wheel, standard_ids)
    _assert_distribution_parity(source_result, wheel_result)


def _shared_surface_contributors(
    distribution: InstalledDistribution,
) -> tuple[str, ...]:
    catalog = distribution.load_catalog("5")
    return tuple(
        sorted(
            {
                payload.manifest.payload.standard
                for payload in catalog.payloads
                for contribution in payload.manifest.contributions
                if contribution.target.original == ".editorconfig"
                or contribution.target.original in {"AGENTS.md", "CLAUDE.md"}
                or contribution.target.original.startswith((".vscode/", ".github/workflows/"))
            }
        )
    )


def _consumer_family_ids() -> set[str]:
    result: set[str] = set()
    for family_path in sorted((_ROOT / "standards").glob("*/standard.toml")):
        family = load_family_manifest(family_path)
        latest = max(family.versions, key=lambda item: item.version.sort_key)
        payload = load_payload_manifest(family_path.parent / latest.payload.normalized)
        if payload.payload.availability is PayloadAvailability.CONSUMER:
            result.add(family.standard.id)
    return result


def test_consumer_default_matrix_is_derived_from_catalog_5() -> None:
    assert _DEFAULTS
    assert tuple(sorted(_DEFAULTS)) == _DEFAULTS
    assert {item for pair in _PAIRS for item in pair} == set(_DEFAULTS)
    assert set(_DEFAULTS) == _consumer_family_ids()


def _apply_exact_selection(
    repo: Path,
    distribution: InstalledDistribution,
) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    request = build_planner_request(repo, distribution, frozenset())
    plan = plan_reconciliation(request)
    assert plan.applicable, plan.findings
    result = apply_reconciliation(ApplyRequest(request, plan))
    assert result.success, result
    lock = parse_lock((repo / ".standards/lock.toml").read_bytes())
    (standard_id,) = lock.standards
    mutations = tuple(
        (action.target, action.scope, action.kind.value)
        for action in plan.actions
        if action.kind in {ActionKind.CREATE, ActionKind.UPDATE, ActionKind.REMOVE}
    )
    return lock.standards[standard_id].resolved.value, mutations


def _exercise_correction_transition(
    repo: Path,
    distribution: InstalledDistribution,
    standard_id: str,
    predecessor: str,
    successor: str,
) -> tuple[tuple[str, str, str], ...]:
    repo.mkdir()
    seed_consumer_pyproject(repo)
    initialize_control_plane(repo, "5", distribution=distribution)
    enable_standard(repo, distribution, standard_id)
    set_standard_version(repo, standard_id, predecessor)
    exact, _initial_mutations = _apply_exact_selection(repo, distribution)

    set_standard_version(repo, standard_id, "latest")
    promoted, mutations = _apply_exact_selection(repo, distribution)
    request = build_planner_request(repo, distribution, frozenset())
    fixed = plan_reconciliation(request)

    assert exact == predecessor
    assert promoted == successor
    assert fixed.applicable, fixed.findings
    assert not any(
        action.kind in {ActionKind.CREATE, ActionKind.UPDATE, ActionKind.REMOVE}
        for action in fixed.actions
    )
    return mutations


@pytest.mark.parametrize(("standard_id", "predecessor", "successor"), _CORRECTION_TRANSITIONS)
def test_archived_correction_predecessors_converge_but_are_refused_by_shipped_wheel(
    tmp_path: Path,
    archived_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    standard_id: str,
    predecessor: str,
    successor: str,
) -> None:
    _exercise_correction_transition(
        tmp_path / "archive", archived_payload_distribution, standard_id, predecessor, successor
    )

    repo = tmp_path / "wheel"
    repo.mkdir()
    distribution = wheel_payload_distribution
    initialize_control_plane(repo, "5", distribution=distribution)
    enable_standard(repo, distribution, standard_id)
    set_standard_version(repo, standard_id, predecessor)
    lock_path = repo / ".standards/lock.toml"
    lock_before = lock_path.read_bytes()
    # uv 0.11.6 still writes an empty directory entry for an excluded version;
    # newer uv omits it. Only files would mean the retired payload shipped.
    retired = distribution.package_root / "payloads" / standard_id / predecessor
    assert not [path for path in retired.rglob("*") if path.is_file()]
    with pytest.raises(ControlPlaneError, match="exact package version is not consumer-advertised"):
        build_planner_request(repo, distribution, frozenset())
    assert lock_path.read_bytes() == lock_before


@pytest.mark.parametrize(
    ("standard_id", "previous"),
    [("python-tooling", "1.11"), ("project-spec", "1.9")],
)
def test_latest_with_retired_lock_requires_an_intermediate_release(
    tmp_path: Path,
    archived_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    standard_id: str,
    previous: str,
) -> None:
    # A real "latest" lock predates the promotion. Reconstruct its former
    # default so the config and lock digests authenticate without test edits.
    old = tmp_path / "previous" / "project_standards"
    archive = archived_payload_distribution.package_root
    for relative in (Path("families") / standard_id, Path("payloads") / standard_id / previous):
        shutil.copytree(archive / relative, old / relative)
    entry = next(
        item
        for item in _AUTHORING_CATALOG.packages
        if item.id == standard_id and item.version.value == previous
    )
    source = _AUTHORING_CATALOG.model_copy(
        update={"packages": [entry.model_copy(update={"role": CatalogRole.DEFAULT})]}
    )
    (old / "catalogs").mkdir()
    (old / "catalogs/5.toml").write_bytes(render_shipping_catalog(source))
    original = InstalledDistribution(old, tool_release="5.0.0")
    bridge = InstalledDistribution(archive, tool_release="5.31.0")
    wheel = InstalledDistribution(wheel_payload_distribution.package_root, tool_release="5.31.1")
    repo = tmp_path / "consumer"
    repo.mkdir()
    seed_consumer_pyproject(repo)
    initialize_control_plane(repo, "5", distribution=original)
    enable_standard(repo, original, standard_id)
    assert _apply_exact_selection(repo, original)[0] == previous

    def snapshot() -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in repo.rglob("*") if path.is_file()}

    before = snapshot()
    if standard_id == "python-tooling":
        request = build_planner_request(repo, wheel, frozenset())
        with pytest.raises(ControlPlaneError, match=r"python-tooling@1\.11.*reconcile"):
            plan_reconciliation(request)
    else:
        with pytest.raises(CommandResolutionError, match=r"project-spec@1\.9.*reconcile"):
            resolve_selected_package(repo, standard_id, wheel)
    assert snapshot() == before

    newest = _CATALOG_DEFAULT_VERSIONS[standard_id]
    assert _apply_exact_selection(repo, bridge)[0] == newest
    assert _apply_exact_selection(repo, wheel)[0] == newest
    assert resolve_selected_package(repo, standard_id, wheel) is not None


@pytest.mark.parametrize(("standard_id", "predecessor", "successor"), _SHIPPING_TRANSITIONS)
def test_shipped_retained_versions_converge_from_source_and_wheel(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    standard_id: str,
    predecessor: str,
    successor: str,
) -> None:
    selection = (standard_id, predecessor, successor)
    assert _exercise_correction_transition(
        tmp_path / "source", source_payload_distribution, *selection
    ) == _exercise_correction_transition(tmp_path / "wheel", wheel_payload_distribution, *selection)


@pytest.mark.parametrize(
    "standard_ids",
    _PARTIAL_MIGRATION_ROWS,
    ids=lambda row: "+".join(row),
)
def test_legacy_migration__partial_namespaces__enables_only_selected_packages(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    standard_ids: tuple[str, ...],
) -> None:
    source = exercise_partial_migrated_lifecycle(
        tmp_path / "source",
        source_payload_distribution,
        standard_ids,
    )
    wheel = exercise_partial_migrated_lifecycle(
        tmp_path / "wheel",
        wheel_payload_distribution,
        standard_ids,
    )

    _assert_distribution_parity(source, wheel)


def test_legacy_migration__present_non_mapping_namespace__fails_closed(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
) -> None:
    repo = tmp_path / "malformed-legacy"
    repo.mkdir()
    (repo / ".project-standards.yml").write_text(
        "standards_version: v4\nmarkdown:\n  adr: []\n",
        encoding="utf-8",
    )

    with pytest.raises(ControlPlaneError, match="provider failed with ValueError"):
        plan_legacy_migration(repo, source_payload_distribution, "5")


def test_legacy_migration__unadopted_known_artifact__does_not_enroll_package(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
) -> None:
    repo = tmp_path / "unadopted-artifact"
    repo.mkdir()
    (repo / ".project-standards.yml").write_text(
        partial_legacy_config(("python-tooling",)),
        encoding="utf-8",
    )
    template = repo / "docs/adr/adr.template.md"
    template.parent.mkdir(parents=True)
    shutil.copyfile(_ROOT / "standards/adr/versions/1.2/templates/adr.md", template)

    plan = plan_legacy_migration(repo, source_payload_distribution, "5")

    assert tuple(report.package.standard_id for report in plan.reports) == ("python-tooling",)
    assert "adr" not in plan.desired_config.standards


@pytest.mark.parametrize("standard_id", _LEGACY_DEFAULTS)
def test_partial_legacy_migration__present_empty_namespace__adopts_defaults(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    standard_id: str,
) -> None:
    source = exercise_partial_migrated_lifecycle(
        tmp_path / f"source-empty-{standard_id}",
        source_payload_distribution,
        (standard_id,),
        empty_namespaces=True,
    )
    wheel = exercise_partial_migrated_lifecycle(
        tmp_path / f"wheel-empty-{standard_id}",
        wheel_payload_distribution,
        (standard_id,),
        empty_namespaces=True,
    )

    _assert_distribution_parity(source, wheel)


def test_partial_legacy_migration__unknown_only_namespace__remains_unclaimed(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
) -> None:
    repo = tmp_path / "unknown-only-legacy"
    repo.mkdir()
    (repo / ".project-standards.yml").write_text(
        "standards_version: v4\npython_tooling:\n  typo: true\n",
        encoding="utf-8",
    )

    plan = plan_legacy_migration(repo, source_payload_distribution, "5")

    assert not plan.applicable
    assert any(
        finding.code == "CP-MIGRATION-UNCLAIMED-SETTING"
        and finding.identity == "/python_tooling/typo"
        for finding in plan.findings
    )


@pytest.mark.parametrize("standard_id", _DEFAULTS)
def test_each_package_converges_alone_from_source_and_wheel(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    standard_id: str,
) -> None:
    _exercise_both(
        tmp_path,
        source_payload_distribution,
        wheel_payload_distribution,
        (standard_id,),
        migrated=False,
    )


def _pair_row_id(value: object) -> str:
    return "+".join(cast("tuple[str, ...]", value))


@pytest.mark.parametrize("standard_ids", _PAIRS, ids=_pair_row_id)
def test_every_unordered_pair_preserves_ownership_and_converges(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    standard_ids: tuple[str, str],
) -> None:
    """Prove the pairwise ownership and convergence claim, source distribution only.

    What each pair row is for is the interaction between two packages' managed
    blocks, which is distribution-independent: both distributions serve the same
    payload bytes. Dual-distribution parity is a separate claim, and it is still
    proven for every package by the single-package rows, the two full-set rows
    and the partial-migration rows (owner decision 2026-09-01, #227 E2#1; the
    battery record carries no red that only the wheel arm ever produced).

    The 21 migrated pair rows are gone with it (#227 E2#2): a legacy pair adds
    nothing over the partial-migration rows, which exercise the same migration
    against every one-package and every one-omitted subset, plus the
    all-namespace-legacy full-set row.
    """
    exercise_fresh_lifecycle(tmp_path / "source", source_payload_distribution, standard_ids)


@pytest.mark.parametrize("migrated", [False, True], ids=["fresh", "all-namespace-legacy"])
def test_full_supported_set_converges_from_source_and_wheel(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
    *,
    migrated: bool,
) -> None:
    _exercise_both(
        tmp_path,
        source_payload_distribution,
        wheel_payload_distribution,
        _LEGACY_DEFAULTS if migrated else _DEFAULTS,
        migrated=migrated,
    )


def test_mandatory_interaction_groups_are_explicitly_covered(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
    wheel_payload_distribution: InstalledDistribution,
) -> None:
    for index, standard_ids in enumerate(_MANDATORY_GROUPS):
        assert set(standard_ids) <= set(_DEFAULTS)
        _exercise_both(
            tmp_path / str(index),
            source_payload_distribution,
            wheel_payload_distribution,
            standard_ids,
            migrated=False,
        )
    contributors = _shared_surface_contributors(source_payload_distribution)
    assert contributors
    _exercise_both(
        tmp_path / "catalog-shared-surfaces",
        source_payload_distribution,
        wheel_payload_distribution,
        contributors,
        migrated=False,
    )


def test_every_shared_surface_contributor_is_in_the_full_matrix(
    source_payload_distribution: InstalledDistribution,
) -> None:
    contributors = set(_shared_surface_contributors(source_payload_distribution))

    assert contributors
    assert contributors <= set(_DEFAULTS)


def test_real_catalog_remains_inside_planning_scale_boundary(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
) -> None:
    repo = tmp_path / "real-catalog"
    repo.mkdir()
    seed_consumer_pyproject(repo)
    initialize_control_plane(repo, "5", distribution=source_payload_distribution)
    for standard_id in _DEFAULTS:
        enable_standard(repo, source_payload_distribution, standard_id)
    plan = plan_reconciliation(
        build_planner_request(repo, source_payload_distribution, frozenset())
    )

    assert plan.applicable, plan.findings
    assert len(plan.resolution.packages) == len(_DEFAULTS) <= 100
    assert len(plan.units) <= 1_000


def test_modified_artifact_state_fixture_is_fail_closed_without_writes(
    tmp_path: Path,
    source_payload_distribution: InstalledDistribution,
) -> None:
    repo = tmp_path / "artifact-states"
    shutil.copytree(_ARTIFACT_STATES, repo)
    shutil.copyfile(_ALL_NAMESPACES, repo / ".project-standards.yml")
    before = {
        path.relative_to(repo).as_posix(): path.read_bytes()
        for path in payload_tree(repo)
        if path.is_file()
    }

    plan = plan_legacy_migration(repo, source_payload_distribution, "5")

    assert not plan.applicable
    assert {finding.code for finding in plan.findings} >= {
        "AH-LEGACY-MODIFIED",
        "CP-MIGRATION-LEGACY-DIGEST",
    }
    assert not (repo / ".standards").exists()
    assert {
        path.relative_to(repo).as_posix(): path.read_bytes()
        for path in payload_tree(repo)
        if path.is_file()
    } == before
