from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from project_standards.package_contract import (
    PackageContractError,
    Sha256Digest,
    finding_sort_key,
)
from project_standards.package_contract.catalog import (
    CatalogPackageEntry,
    CatalogRole,
    CatalogSource,
    render_shipping_catalog,
)
from project_standards.package_contract.release import (
    ReleaseClassification,
    ReleasedPayload,
    ReleaseSnapshot,
    ToolVersions,
    classify_catalog_diff,
    load_git_release_snapshot,
)
from tests.payload_tree import payload_tree

_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/package_contract/valid/minimal"
_DIGEST_A = Sha256Digest("sha256:1ec8d07e07de0defe61804181b75e9139a7d6e9ed8540f677138efa8d2335dcb")
_DIGEST_B = Sha256Digest("sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")


def _entry(
    version: str,
    role: CatalogRole,
    digest: Sha256Digest = _DIGEST_A,
    *,
    standard_id: str = "demo",
) -> CatalogPackageEntry:
    return CatalogPackageEntry.model_validate(
        {"id": standard_id, "version": version, "digest": digest, "role": role}
    )


def _snapshot(
    major: int,
    *entries: CatalogPackageEntry,
    payloads: tuple[ReleasedPayload, ...] | None = None,
) -> ReleaseSnapshot:
    source = CatalogSource(schema_version="1.0", catalog_major=major, packages=list(entries))
    if payloads is None:
        payloads = tuple(
            ReleasedPayload(
                standard_id=entry.id,
                version=entry.version,
                aggregate_digest=entry.digest,
                files=(),
            )
            for entry in entries
        )
    return ReleaseSnapshot(catalog=source, payloads=payloads)


def _classify(
    previous: ReleaseSnapshot,
    current: ReleaseSnapshot,
    previous_tool: str = "5.2.0",
    current_tool: str = "5.3.0",
):
    return classify_catalog_diff(
        previous,
        current,
        ToolVersions(previous=previous_tool, current=current_tool),
    )


def test_identical_catalog_is_patch_level() -> None:
    snapshot = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))

    result = _classify(snapshot, snapshot, current_tool="5.2.1")

    assert result.classification is ReleaseClassification.PATCH
    assert result.findings == ()


def test_new_unadvertised_payload_is_allowed_without_changing_the_catalog() -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    extra = ReleasedPayload(
        standard_id="demo",
        version=_entry("2.0", CatalogRole.CANDIDATE).version,
        aggregate_digest=_DIGEST_B,
        files=(),
    )
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        payloads=(*previous.payloads, extra),
    )

    result = _classify(previous, current, current_tool="5.2.1")

    assert result.classification is ReleaseClassification.PATCH


def test_same_major_default_advancement_with_retained_history_is_minor() -> None:
    previous = _snapshot(5, _entry("1.1", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("1.1", CatalogRole.RETAINED),
        _entry("1.2", CatalogRole.DEFAULT),
    )

    result = _classify(previous, current)

    assert result.classification is ReleaseClassification.MINOR


def test_new_non_default_candidate_major_is_minor() -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("2.0", CatalogRole.CANDIDATE, _DIGEST_B),
    )

    result = _classify(previous, current)

    assert result.classification is ReleaseClassification.MINOR


def test_release_level__internal_maximum_advances__is_minor() -> None:
    previous = _snapshot(5, _entry("2.0", CatalogRole.INTERNAL))
    current = _snapshot(
        5,
        _entry("2.0", CatalogRole.INTERNAL),
        _entry("2.1", CatalogRole.INTERNAL, _DIGEST_B),
    )

    result = _classify(previous, current, previous_tool="5.0.1", current_tool="5.1.0")

    assert result.classification is ReleaseClassification.MINOR
    assert result.findings == ()


def test_release_level__older_retained_history_is_added__is_patch() -> None:
    previous = _snapshot(5, _entry("2.0", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("1.9", CatalogRole.RETAINED, _DIGEST_B),
        _entry("2.0", CatalogRole.DEFAULT),
    )

    result = _classify(previous, current, current_tool="5.2.1")

    assert result.classification is ReleaseClassification.PATCH
    assert result.findings == ()


def test_release_level__role_only_change_with_unchanged_maximum__is_patch() -> None:
    previous = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("2.0", CatalogRole.RETAINED, _DIGEST_B),
    )
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("2.0", CatalogRole.CANDIDATE, _DIGEST_B),
        payloads=previous.payloads,
    )

    result = _classify(previous, current, current_tool="5.2.1")

    assert result.classification is ReleaseClassification.PATCH
    assert result.findings == ()


def test_release_level__new_reference_only_package__is_minor() -> None:
    previous = _snapshot(5, _entry("2.0", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("2.0", CatalogRole.DEFAULT),
        _entry(
            "0.1",
            CatalogRole.REFERENCE_ONLY,
            _DIGEST_B,
            standard_id="python-coding",
        ),
    )

    result = _classify(previous, current)

    assert result.classification is ReleaseClassification.MINOR
    assert result.findings == ()


def test_release_level__unchanged_catalog_with_proposed_minor__is_forbidden() -> None:
    snapshot = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))

    result = _classify(snapshot, snapshot)

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-RELEASE-LEVEL"}


def test_release_level__maximum_advance_with_proposed_patch__is_forbidden() -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("1.3", CatalogRole.RETAINED, _DIGEST_B),
    )

    result = _classify(previous, current, current_tool="5.2.1")

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-RELEASE-LEVEL"}


def test_release_level__matching_tool_and_catalog_major_advance__is_owner_major() -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    current = _snapshot(
        6,
        _entry("1.2", CatalogRole.DEFAULT),
        payloads=previous.payloads,
    )

    result = _classify(previous, current, current_tool="6.0.0")

    assert result.classification is ReleaseClassification.MAJOR
    assert result.findings == ()


def test_release_level__consumer_and_internal_maxima_advance__is_minor() -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("1.3", CatalogRole.RETAINED, _DIGEST_B),
        _entry("2.1", CatalogRole.INTERNAL, _DIGEST_B),
    )

    result = _classify(previous, current)

    assert result.classification is ReleaseClassification.MINOR


def test_released_payload_mutation_or_deletion_is_forbidden() -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    mutated = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT, _DIGEST_B),
        payloads=(
            ReleasedPayload(
                standard_id="demo",
                version=_entry("1.2", CatalogRole.DEFAULT).version,
                aggregate_digest=_DIGEST_B,
                files=(),
            ),
        ),
    )
    deleted = _snapshot(
        6,
        _entry("2.0", CatalogRole.DEFAULT, _DIGEST_B),
        payloads=(
            ReleasedPayload(
                standard_id="demo",
                version=_entry("2.0", CatalogRole.DEFAULT).version,
                aggregate_digest=_DIGEST_B,
                files=(),
            ),
        ),
    )

    mutation = _classify(previous, mutated)
    deletion = _classify(previous, deleted, previous_tool="5.2.0", current_tool="6.0.0")

    assert mutation.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in mutation.findings} >= {
        "PC-CATALOG-DIGEST-REPLACED",
        "PC-RELEASE-PAYLOAD-MUTATED",
    }
    assert deletion.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in deletion.findings} >= {"PC-RELEASE-PAYLOAD-DELETED"}


def test_catalog_entry_removal__matching_major_advance__is_forbidden() -> None:
    retained_payload = ReleasedPayload(
        standard_id="demo",
        version=_entry("1.1", CatalogRole.RETAINED).version,
        aggregate_digest=_DIGEST_A,
        files=(),
    )
    current_payload = ReleasedPayload(
        standard_id="demo",
        version=_entry("1.2", CatalogRole.DEFAULT).version,
        aggregate_digest=_DIGEST_A,
        files=(),
    )
    previous = _snapshot(
        5,
        _entry("1.1", CatalogRole.RETAINED),
        _entry("1.2", CatalogRole.DEFAULT),
        payloads=(retained_payload, current_payload),
    )
    next_major = _snapshot(
        6,
        _entry("1.2", CatalogRole.DEFAULT),
        payloads=(retained_payload, current_payload),
    )

    result = _classify(previous, next_major, current_tool="6.0.0")

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-CATALOG-VERSION-REMOVED"}


@pytest.mark.parametrize(
    ("versions", "release", "expected"),
    [
        pytest.param(("1.9", "1.10", "1.11"), "5.2.1", ReleaseClassification.PATCH, id="cap"),
        pytest.param(("1.10", "1.11", "1.12"), "5.3.0", ReleaseClassification.MINOR, id="rollover"),
        pytest.param(("1.8", "1.10", "1.11"), "5.2.1", ReleaseClassification.FORBIDDEN, id="hole"),
        pytest.param(("1.10", "1.11"), "5.2.1", ReleaseClassification.FORBIDDEN, id="short"),
    ],
)
def test_catalog_entry_retirement__three_newest__preserves_source_inventory(
    versions: tuple[str, ...], release: str, expected: ReleaseClassification
) -> None:
    previous = _snapshot(
        5,
        *(_entry(version, CatalogRole.RETAINED) for version in ("1.8", "1.9", "1.10")),
        _entry("1.11", CatalogRole.DEFAULT),
    )
    next_entries = _snapshot(
        5,
        *(_entry(version, CatalogRole.RETAINED) for version in versions[:-1]),
        _entry(versions[-1], CatalogRole.DEFAULT),
    )
    archive = tuple(
        payload for payload in previous.payloads if payload.version.value not in versions
    )
    current = ReleaseSnapshot(
        catalog=next_entries.catalog, payloads=(*next_entries.payloads, *archive)
    )

    result = _classify(previous, current, current_tool=release)

    assert result.classification is expected
    if expected is ReleaseClassification.FORBIDDEN:
        assert {finding.code for finding in result.findings} == {"PC-CATALOG-VERSION-REMOVED"}
    else:
        assert result.findings == ()
        deleted = _classify(previous, next_entries, current_tool=release)
        assert deleted.classification is ReleaseClassification.FORBIDDEN
        assert {finding.code for finding in deleted.findings} == {"PC-RELEASE-PAYLOAD-DELETED"}


def test_catalog_entry_retirement__source_entry_gone__is_forbidden() -> None:
    baseline = _snapshot(
        5,
        *(_entry(version, CatalogRole.RETAINED) for version in ("1.8", "1.9", "1.10")),
        _entry("1.11", CatalogRole.DEFAULT),
    )
    shipped = CatalogSource(
        schema_version="1.0",
        catalog_major=5,
        packages=baseline.catalog.packages[1:],
    )
    previous = ReleaseSnapshot(
        catalog=baseline.catalog,
        payloads=baseline.payloads,
        source_catalog=baseline.catalog,
    )
    current = ReleaseSnapshot(catalog=shipped, payloads=baseline.payloads, source_catalog=shipped)

    result = _classify(previous, current, current_tool="5.2.1")

    assert result.classification is ReleaseClassification.FORBIDDEN
    (finding,) = result.findings
    assert finding.code == "PC-CATALOG-VERSION-REMOVED"
    assert finding.identity == "source-catalog-entry"
    assert finding.version == "1.8"


def test_default_downgrade__matching_major_advance__is_forbidden() -> None:
    previous = _snapshot(
        5,
        _entry("1.1", CatalogRole.RETAINED),
        _entry("1.2", CatalogRole.DEFAULT),
    )
    current = _snapshot(
        6,
        _entry("1.1", CatalogRole.DEFAULT),
        _entry("1.2", CatalogRole.RETAINED),
        payloads=previous.payloads,
    )

    result = _classify(previous, current, current_tool="6.0.0")

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-CATALOG-PACKAGE-DOWNGRADE"}


def test_breaking_default_promotion_requires_matching_new_catalog_major() -> None:
    previous = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("2.0", CatalogRole.CANDIDATE, _DIGEST_B),
    )
    same_catalog = _snapshot(
        5,
        _entry("1.2", CatalogRole.RETAINED),
        _entry("2.0", CatalogRole.DEFAULT, _DIGEST_B),
    )
    new_catalog = _snapshot(
        6,
        _entry("1.2", CatalogRole.RETAINED),
        _entry("2.0", CatalogRole.DEFAULT, _DIGEST_B),
    )

    assert _classify(previous, same_catalog).classification is ReleaseClassification.FORBIDDEN
    assert (
        _classify(previous, new_catalog, previous_tool="5.3.0", current_tool="6.0.0").classification
        is ReleaseClassification.MAJOR
    )


@pytest.mark.parametrize(
    ("previous_major", "current_major", "previous_tool", "current_tool"),
    [
        pytest.param(5, 5, "5.2.0", "5.2.0", id="tool-does-not-advance"),
        pytest.param(5, 5, "5.2.0", "6.0.0", id="proposed-major-mismatch"),
        pytest.param(5, 6, "5.2.0", "5.3.0", id="catalog-major-mismatch"),
    ],
)
def test_release_boundary__invalid_tool_or_catalog_transition__is_forbidden(
    previous_major: int,
    current_major: int,
    previous_tool: str,
    current_tool: str,
) -> None:
    previous = _snapshot(previous_major, _entry("1.2", CatalogRole.DEFAULT))
    current = _snapshot(
        current_major,
        _entry("1.2", CatalogRole.DEFAULT),
        payloads=previous.payloads,
    )

    result = _classify(previous, current, previous_tool, current_tool)

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-RELEASE-LEVEL"}


@pytest.mark.parametrize(
    ("previous_tool", "current_tool"),
    [
        pytest.param("v5.2.0", "5.2.1", id="malformed-previous"),
        pytest.param("5.2.0", "5.2", id="malformed-current"),
    ],
)
def test_release_boundary__malformed_tool_version__is_forbidden(
    previous_tool: str,
    current_tool: str,
) -> None:
    snapshot = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))

    result = _classify(snapshot, snapshot, previous_tool, current_tool)

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-RELEASE-VERSION"}


def test_release_findings_are_stably_sorted() -> None:
    previous = _snapshot(
        5,
        _entry("1.1", CatalogRole.RETAINED),
        _entry("1.2", CatalogRole.DEFAULT),
    )
    current = _snapshot(5, _entry("2.0", CatalogRole.DEFAULT, _DIGEST_B))

    result = _classify(previous, current)

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert result.findings == tuple(sorted(result.findings, key=finding_sort_key))


def test_git_baseline_loader_resolves_a_tag_and_ignores_worktree_drift(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    shutil.copytree(_FIXTURE, repository)
    git_environment = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run(["git", "init", "-q", repository], check=True, env=git_environment)
    subprocess.run(["git", "-C", repository, "add", "."], check=True, env=git_environment)
    subprocess.run(
        [
            "git",
            "-C",
            repository,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=168346341+chrisdpurcell@users.noreply.github.com",
            "commit",
            "-qm",
            "baseline",
        ],
        check=True,
        env=git_environment,
    )
    subprocess.run(
        ["git", "-C", repository, "-c", "tag.gpgSign=false", "tag", "v5.0.0"],
        check=True,
        env=git_environment,
    )
    (repository / "standards/demo/versions/1.2/README.md").write_text("drifted\n", encoding="utf-8")

    snapshot = load_git_release_snapshot(repository, "v5.0.0", 5)

    assert snapshot.catalog.catalog_major == 5
    assert snapshot.payloads[0].aggregate_digest == _DIGEST_A


def test_git_baseline_loader_rejects_option_like_or_missing_refs(tmp_path: Path) -> None:
    with pytest.raises(PackageContractError, match="ref"):
        load_git_release_snapshot(tmp_path, "--upload-pack=evil", 5)
    with pytest.raises(PackageContractError, match="ref"):
        load_git_release_snapshot(tmp_path, "missing", 5)


def _commit_and_tag(repository: Path, tag: str) -> None:
    git_environment = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run(["git", "init", "-q", repository], check=True, env=git_environment)
    subprocess.run(["git", "-C", repository, "add", "."], check=True, env=git_environment)
    subprocess.run(
        [
            "git",
            "-C",
            repository,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=168346341+chrisdpurcell@users.noreply.github.com",
            "commit",
            "-qm",
            "baseline",
        ],
        check=True,
        env=git_environment,
    )
    subprocess.run(
        ["git", "-C", repository, "-c", "tag.gpgSign=false", "tag", tag],
        check=True,
        env=git_environment,
    )


def _sha256(raw: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _fixture_payload_digest(payload_dir: Path) -> str:
    entries = sorted(
        (path.relative_to(payload_dir).as_posix(), _sha256(path.read_bytes()))
        for path in payload_tree(payload_dir)
        if path.is_file()
    )
    canonical = b"".join(
        path.encode("utf-8") + b"\0" + digest.encode("ascii") + b"\n" for path, digest in entries
    )
    return _sha256(canonical)


def _rewrite_declared_digests(repository: Path, payload_dir: Path) -> None:
    """Repoint the catalog and family index at the payload's recomputed aggregate.

    Appending any declaration rewrites `payload.toml`, which hashes itself into
    the inventory, so the published aggregate moves even when the set of files
    does not. The aggregate is recomputed here from the payload directory rather
    than through the engine, so the test still fails if the loader's inventory
    gains or loses an entry.
    """
    aggregate = _fixture_payload_digest(payload_dir)
    for relative in ("catalogs/5.toml", "standards/demo/standard.toml"):
        target = repository / relative
        target.write_text(
            target.read_text(encoding="utf-8").replace(_DIGEST_A.value, aggregate),
            encoding="utf-8",
        )


@pytest.mark.parametrize("valid_shipping_catalog", [True, False])
def test_git_baseline_loader__shipping_catalog__preserves_source_inventory(
    tmp_path: Path, valid_shipping_catalog: bool
) -> None:
    repository = tmp_path / "repository"
    shutil.copytree(_FIXTURE, repository)
    family = repository / "standards/demo"
    family_path = family / "standard.toml"
    source_path = repository / "catalogs/5.toml"
    for version in ("1.0", "1.1", "1.3"):
        payload = family / "versions" / version
        shutil.copytree(family / "versions/1.2", payload)
        manifest = payload / "payload.toml"
        manifest.write_text(
            manifest.read_text(encoding="utf-8").replace(
                'version = "1.2"', f'version = "{version}"'
            ),
            encoding="utf-8",
        )
        digest = _fixture_payload_digest(payload)
        with family_path.open("a", encoding="utf-8") as file:
            file.write(
                f'\n[[versions]]\nversion = "{version}"\n'
                f'payload = "versions/{version}/payload.toml"\ndigest = "{digest}"\n'
            )
        with source_path.open("a", encoding="utf-8") as file:
            file.write(
                f'\n[[packages]]\nid = "demo"\nversion = "{version}"\n'
                f'digest = "{digest}"\nrole = "retained"\n'
            )
    catalog = CatalogSource.model_validate(tomllib.loads(source_path.read_text(encoding="utf-8")))
    shipping_path = repository / "catalogs/shipping/5.toml"
    shipping_path.parent.mkdir()
    shipping_path.write_bytes(
        render_shipping_catalog(catalog) if valid_shipping_catalog else source_path.read_bytes()
    )
    _commit_and_tag(repository, "v5.0.0")

    if not valid_shipping_catalog:
        with pytest.raises(PackageContractError, match="shipping catalog does not match"):
            load_git_release_snapshot(repository, "v5.0.0", 5)
        return

    snapshot = load_git_release_snapshot(repository, "v5.0.0", 5)

    assert [entry.version.value for entry in snapshot.catalog.packages] == ["1.1", "1.2", "1.3"]
    assert [entry.version.value for entry in snapshot.payloads] == ["1.0", "1.1", "1.2", "1.3"]
    assert snapshot.source_catalog == catalog


def test_git_baseline_loader_accepts_one_source_backing_several_targets(tmp_path: Path) -> None:
    """Pins issue #176: a v5.20.0-era dual-target install must stay releasable.

    The baseline loader shares the current-payload inventory rule, so the second
    declaration of `README.md` contributes no second inventory entry and the
    published aggregate still verifies.
    """
    repository = tmp_path / "repository"
    shutil.copytree(_FIXTURE, repository)
    payload_dir = repository / "standards/demo/versions/1.2"
    manifest = payload_dir / "payload.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + f'''
[[artifacts]]
id = "readme-second-target"
target = "copy.md"
source = "README.md"
digest = "{_sha256((payload_dir / "README.md").read_bytes())}"
policy = "managed"
''',
        encoding="utf-8",
    )
    _rewrite_declared_digests(repository, payload_dir)
    _commit_and_tag(repository, "v5.0.0")

    snapshot = load_git_release_snapshot(repository, "v5.0.0", 5)

    paths = [entry.path.normalized.as_posix() for entry in snapshot.payloads[0].files]
    assert paths.count("README.md") == 1
    assert sorted(paths) == [
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "config.schema.json",
        "payload.toml",
    ]


def test_git_baseline_loader_rejects_conflicting_digests_for_one_path(tmp_path: Path) -> None:
    """A released path has one byte sequence, so two declarations cannot disagree."""
    repository = tmp_path / "repository"
    shutil.copytree(_FIXTURE, repository)
    payload_dir = repository / "standards/demo/versions/1.2"
    manifest = payload_dir / "payload.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + f'''
[[artifacts]]
id = "readme-second-target"
target = "copy.md"
source = "README.md"
digest = "{_DIGEST_B.value}"
policy = "managed"
''',
        encoding="utf-8",
    )
    _rewrite_declared_digests(repository, payload_dir)
    _commit_and_tag(repository, "v5.0.0")

    with pytest.raises(PackageContractError, match="conflicting digests"):
        load_git_release_snapshot(repository, "v5.0.0", 5)


def test_pre_bump_lag__unbumped_tool_version__is_named_as_lag() -> None:
    """The one boundary refusal a correct mid-train tree reaches is reported as lag."""
    snapshot = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))

    result = _classify(snapshot, snapshot, current_tool="5.2.0")

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert [finding.code for finding in result.pre_bump_lag] == ["PC-RELEASE-LEVEL"]
    assert result.pre_bump_lag[0] in result.findings


def test_pre_bump_lag__breaking_default_promotion__is_not_lag() -> None:
    """A forbidden breaking promotion shares PC-RELEASE-LEVEL but is never lag.

    This is what stops `check-release --staged` from excusing it: the CLI keys on
    the findings named here, never on the code string the two producers share.
    """
    previous = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("2.0", CatalogRole.CANDIDATE, _DIGEST_B),
    )
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.RETAINED),
        _entry("2.0", CatalogRole.DEFAULT, _DIGEST_B),
    )

    result = _classify(previous, current)

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert {finding.code for finding in result.findings} == {"PC-RELEASE-LEVEL"}
    assert result.pre_bump_lag == ()


@pytest.mark.parametrize(
    ("previous_tool", "current_tool"),
    [
        pytest.param("5.2.0", "6.0.0", id="proposed-major-mismatch"),
        pytest.param("5.2.0", "5.2.1", id="wrong-bump-level"),
    ],
)
def test_pre_bump_lag__other_boundary_refusals__are_not_lag(
    previous_tool: str,
    current_tool: str,
) -> None:
    previous = _snapshot(5, _entry("1.2", CatalogRole.DEFAULT))
    current = _snapshot(
        5,
        _entry("1.2", CatalogRole.DEFAULT),
        _entry("1.3", CatalogRole.RETAINED, _DIGEST_B),
    )

    result = _classify(previous, current, previous_tool, current_tool)

    assert result.classification is ReleaseClassification.FORBIDDEN
    assert result.pre_bump_lag == ()
