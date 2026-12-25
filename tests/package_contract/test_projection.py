from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

import pytest

from project_standards.package_contract import PackageContractError
from project_standards.package_contract.catalog import load_catalog_source, newest_package_keys
from project_standards.package_contract.projection import (
    plan_payload_projection,
    projection_findings,
    sync_payload_projection,
)
from tests.package_contract.helpers import clone_demo_family, copy_minimal_repository
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]


def _prepare_repository(tmp_path: Path) -> Path:
    root = copy_minimal_repository(tmp_path)
    package = root / "src/project_standards"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    return root


def _snapshot(root: Path) -> dict[str, tuple[str, bytes | str]]:
    result: dict[str, tuple[str, bytes | str]] = {}
    for path in payload_tree(root):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[relative] = ("symlink", path.readlink().as_posix())
        elif path.is_file():
            result[relative] = ("file", path.read_bytes())
    return result


def test_projection_plan_and_apply_create_only_relative_file_symlinks(
    tmp_path: Path,
) -> None:
    root = _prepare_repository(tmp_path)
    canonical = _snapshot(root / "standards")

    plan = plan_payload_projection(root)
    assert [link.relative_path for link in plan.links] == [
        "catalogs/5.toml",
        "demo/1.2/README.md",
        "demo/1.2/adopt.md",
        "demo/1.2/agent-summary.md",
        "demo/1.2/config.schema.json",
        "demo/1.2/payload.toml",
        "families/demo/README.md",
        "families/demo/standard.toml",
    ]
    assert sync_payload_projection(root, check=False) == ()
    assert projection_findings(root) == ()
    assert sync_payload_projection(root, check=True) == ()
    assert _snapshot(root / "standards") == canonical

    catalog_link = root / "src/project_standards/catalogs/5.toml"
    assert catalog_link.is_symlink()
    assert not catalog_link.readlink().is_absolute()
    assert catalog_link.resolve(strict=True).read_bytes() == (root / "catalogs/5.toml").read_bytes()

    family_link = root / "src/project_standards/families/demo/standard.toml"
    assert family_link.is_symlink()
    assert (
        family_link.resolve(strict=True).read_bytes()
        == (root / "standards/demo/standard.toml").read_bytes()
    )
    assert (root / "src/project_standards/families/demo/README.md").is_symlink()

    projection = root / "src/project_standards/payloads"
    links = sorted(path for path in payload_tree(projection) if path.is_symlink())
    assert len(links) == 5
    for link in links:
        assert not link.readlink().is_absolute()
        assert (
            link.resolve(strict=True).read_bytes()
            == (
                root / "standards/demo/versions/1.2" / link.relative_to(projection / "demo/1.2")
            ).read_bytes()
        )


def test_cli_documentation_1_2_projection__canonical_sources__match_symlinks() -> None:
    source = _ROOT / "standards/cli-documentation/versions/1.2"
    projection = _ROOT / "src/project_standards/payloads/cli-documentation/1.2"

    assert source.is_dir()
    assert projection.is_dir()
    source_files = {
        path.relative_to(source).as_posix(): path.read_bytes()
        for path in payload_tree(source)
        if path.is_file()
    }
    projected_links = {
        path.relative_to(projection).as_posix(): path
        for path in payload_tree(projection)
        if path.is_symlink()
    }
    assert source_files
    assert projected_links.keys() == source_files.keys()
    for relative, link in projected_links.items():
        assert not link.readlink().is_absolute()
        assert link.resolve(strict=True).read_bytes() == source_files[relative]


def test_projection__unadvertised_payload__retains_source_link_and_excludes_distribution(
    tmp_path: Path,
) -> None:
    root = _prepare_repository(tmp_path)
    clone_demo_family(root, "second")
    config = root / "pyproject.toml"
    config.write_text(
        '[project]\nname = "fixture"\n\n'
        "[tool.uv.build-backend]\n"
        "# BEGIN project-standards:source-exclude\n"
        "source-exclude = []\n"
        "# END project-standards:source-exclude\n",
        encoding="utf-8",
    )
    canonical = _snapshot(root / "standards")
    projection = root / "src/project_standards/payloads"
    original_config = config.read_bytes()
    assert "PC-PROJECTION-METADATA-STALE" in {
        finding.code for finding in sync_payload_projection(root, check=True)
    }
    assert config.read_bytes() == original_config

    assert sync_payload_projection(root, check=False) == ()
    assert config.read_text(encoding="utf-8") == (
        '[project]\nname = "fixture"\n\n'
        "[tool.uv.build-backend]\n"
        "# BEGIN project-standards:source-exclude\n"
        "source-exclude = [\n"
        '  "/src/project_standards/payloads/second/1.2/**",\n'
        "]\n"
        "# END project-standards:source-exclude\n"
    )
    assert (projection / "demo/1.2/README.md").is_symlink()
    assert (projection / "second/1.2/README.md").is_symlink()
    assert _snapshot(root / "standards") == canonical
    assert sync_payload_projection(root, check=True) == ()


def test_projection_plan__noncanonical_05_catalog__does_not_project(
    tmp_path: Path,
) -> None:
    root = _prepare_repository(tmp_path)
    (root / "catalogs/5.toml").rename(root / "catalogs/05.toml")

    plan = plan_payload_projection(root)

    assert all(link.kind != "catalog" for link in plan.links)


def test_projection_plan__dangling_catalogs_symlink__is_rejected(
    tmp_path: Path,
) -> None:
    root = _prepare_repository(tmp_path)
    shutil.rmtree(root / "catalogs")
    (root / "catalogs").symlink_to(root / "missing-catalogs", target_is_directory=True)

    with pytest.raises(
        PackageContractError, match="catalog source path must be a regular directory"
    ):
        plan_payload_projection(root)


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        ("missing", "PC-PROJECTION-MISSING"),
        ("extra", "PC-PROJECTION-EXTRA"),
        ("regular", "PC-PROJECTION-NONLINK"),
        ("absolute", "PC-PROJECTION-ABSOLUTE"),
        ("broken", "PC-PROJECTION-BROKEN"),
        ("outside", "PC-PROJECTION-OUTSIDE"),
        ("directory-link", "PC-PROJECTION-DIRECTORY-LINK"),
    ],
)
def test_projection_check_rejects_every_noncanonical_shape(
    tmp_path: Path, mutation: str, expected_code: str
) -> None:
    root = _prepare_repository(tmp_path)
    sync_payload_projection(root, check=False)
    projection = root / "src/project_standards/payloads"
    target = projection / "demo/1.2/README.md"
    outside = tmp_path / "outside.md"
    outside.write_text("outside\n", encoding="utf-8")

    if mutation == "missing":
        target.unlink()
    elif mutation == "extra":
        (projection / "extra").symlink_to("demo/1.2/README.md")
    elif mutation == "regular":
        target.unlink()
        target.write_text("transformed\n", encoding="utf-8")
    elif mutation == "absolute":
        target.unlink()
        target.symlink_to(root / "standards/demo/versions/1.2/README.md")
    elif mutation == "broken":
        target.unlink()
        target.symlink_to("missing.md")
    elif mutation == "outside":
        target.unlink()
        target.symlink_to(os.path.relpath(outside, start=target.parent))
    else:
        linked_directory = projection / "linked-directory"
        linked_directory.symlink_to(root / "standards/demo/versions/1.2", target_is_directory=True)

    before = _snapshot(projection)
    findings = projection_findings(root)

    assert expected_code in {finding.code for finding in findings}
    assert sync_payload_projection(root, check=True) == findings
    assert _snapshot(projection) == before


def test_projection_apply_removes_stale_symlinks_but_refuses_regular_files(
    tmp_path: Path,
) -> None:
    root = _prepare_repository(tmp_path)
    sync_payload_projection(root, check=False)
    projection = root / "src/project_standards/payloads"
    stale = projection / "stale/nested/old.md"
    stale.parent.mkdir(parents=True)
    stale.symlink_to("../../../demo/1.2/README.md")

    assert sync_payload_projection(root, check=False) == ()
    assert not stale.exists() and not stale.is_symlink()
    assert not stale.parent.exists()

    managed = projection / "demo/1.2/README.md"
    managed.unlink()
    managed.write_text("consumer bytes\n", encoding="utf-8")
    before = managed.read_bytes()
    with pytest.raises(PackageContractError, match="regular file"):
        sync_payload_projection(root, check=False)
    assert managed.read_bytes() == before


def test_uv_build_dereferences_relative_payload_links_from_source_and_sdist(
    tmp_path: Path,
) -> None:
    project = tmp_path / "projection-build"
    canonical = project / "standards/demo/versions/1.0/README.md"
    canonical.parent.mkdir(parents=True)
    canonical.write_text("# Packaged payload\n", encoding="utf-8")
    package = project / "src/demo_projection/payloads/demo/1.0"
    package.mkdir(parents=True)
    (project / "src/demo_projection/__init__.py").write_text("", encoding="utf-8")
    link = package / "README.md"
    link.symlink_to(os.path.relpath(canonical, start=link.parent))
    (project / "pyproject.toml").write_text(
        """[project]
name = "demo-projection"
version = "1.0.0"
requires-python = ">=3.14"

[build-system]
requires = ["uv_build>=0.11,<0.12"]
build-backend = "uv_build"
""",
        encoding="utf-8",
    )
    direct = project / "dist/direct"
    subprocess.run(
        ["uv", "build", "--sdist", "--wheel", "--out-dir", str(direct)],
        cwd=project,
        check=True,
        capture_output=True,
    )
    (sdist,) = direct.glob("*.tar.gz")
    from_sdist = project / "dist/from-sdist"
    subprocess.run(
        ["uv", "build", "--wheel", str(sdist), "--out-dir", str(from_sdist)],
        cwd=project,
        check=True,
        capture_output=True,
    )

    member = "demo_projection/payloads/demo/1.0/README.md"
    wheels = [*direct.glob("*.whl"), *from_sdist.glob("*.whl")]
    assert len(wheels) == 2
    member_sets: list[set[str]] = []
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            payload_members = {
                name
                for name in archive.namelist()
                if "/payloads/" in name and not name.endswith("/")
            }
            member_sets.append(payload_members)
            assert archive.read(member) == canonical.read_bytes()
    assert member_sets == [{member}, {member}]

    with tarfile.open(sdist) as archive:
        [projected] = [
            entry for entry in archive.getmembers() if entry.name.endswith(f"/src/{member}")
        ]
        assert projected.isfile()
        assert not any("/standards/" in name for name in archive.getnames())


def test_current_root_build__direct_and_sdist_wheels__match_projected_assets(
    tmp_path: Path,
) -> None:
    root = Path(__file__).resolve().parents[2]
    direct = tmp_path / "direct"
    subprocess.run(
        [
            "uv",
            "build",
            "--offline",
            "--sdist",
            "--wheel",
            "--out-dir",
            str(direct),
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )
    (sdist,) = direct.glob("*.tar.gz")
    (direct_wheel,) = direct.glob("*.whl")

    from_sdist = tmp_path / "from-sdist"
    subprocess.run(
        [
            "uv",
            "build",
            "--offline",
            "--wheel",
            str(sdist),
            "--out-dir",
            str(from_sdist),
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )
    (sdist_wheel,) = from_sdist.glob("*.whl")

    package = root / "src/project_standards"
    projected_directories = ("catalogs", "families", "payloads")
    prefixes = tuple(f"project_standards/{directory}/" for directory in projected_directories)
    advertised = {
        key
        for path in (root / "catalogs").glob("*.toml")
        for key in newest_package_keys(load_catalog_source(path).packages)
    }
    expected_assets = {
        path.relative_to(root / "src").as_posix(): path.resolve(strict=True).read_bytes()
        for directory in projected_directories
        for path in payload_tree(package / directory)
        if path.is_file()
        and (directory != "payloads" or path.relative_to(package).parts[1:3] in advertised)
    }
    assert all(any(name.startswith(prefix) for name in expected_assets) for prefix in prefixes)
    assert {
        PurePosixPath(name).parts[2:4] for name in expected_assets if name.startswith(prefixes[2])
    } == advertised
    assert {
        (entry.id, entry.version.value)
        for path in (package / "catalogs").glob("*.toml")
        for entry in load_catalog_source(path).packages
    } == advertised

    with tarfile.open(sdist) as archive:
        assert not any("/standards/" in name for name in archive.getnames())
        sdist_assets = {
            asset
            for entry in archive.getmembers()
            if entry.isfile() and (asset := entry.name.partition("/src/")[2]).startswith(prefixes)
        }
        assert sdist_assets == expected_assets.keys()

    for wheel in (direct_wheel, sdist_wheel):
        with zipfile.ZipFile(wheel) as archive:
            actual_assets = {
                name: archive.read(name)
                for name in archive.namelist()
                if name.startswith(prefixes) and not name.endswith("/")
            }
        assert actual_assets.keys() == expected_assets.keys()
        for name, expected in expected_assets.items():
            assert actual_assets[name] == expected, name
