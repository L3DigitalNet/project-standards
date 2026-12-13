"""`standards cut-successor` failure paths: exit codes, rollback, demotion, `--json`.

These cases run against a miniature repository — one family copied from this
checkout plus a synthetic catalog major — rather than the whole-repository copy
`test_cut_successor.py` pays for. Nothing here reaches the repository-wide
validators: the follow-on generators are replaced with fakes wherever the CLI
would run them, because what is under test is how their status is reported,
not what they generate (the end-to-end test owns that).
"""

from __future__ import annotations

import json
import os
import shutil
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

import project_standards.package_contract.cli as package_cli
import project_standards.standards_graph.cli as graph_cli
from project_standards.cli import main
from project_standards.package_contract import cut_successor
from project_standards.package_contract.cut_successor import apply_cut, plan_cut
from project_standards.package_contract.diagnostics import PackageContractError

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = "python-coding"
_PREDECESSOR = "0.6"
_SUCCESSOR = "0.7"


def _catalog(*, indent: str = "", role: str = "'default'", comment: str = "") -> str:
    """Return a catalog major advertising the family's two indexed versions.

    The predecessor is marked `default` (python-coding is reference-only in the
    real catalog) so every cut here exercises the demotion path; the loader only
    model-validates, so the role/availability mismatch does not matter. The
    single-quoted role is the default on purpose: a double-quote-only matcher
    skipped it and left two defaults.
    """
    family = (_ROOT / "standards" / _FAMILY / "standard.toml").read_text(encoding="utf-8")
    digests = {
        version: family.split(f'version = "{version}"', 1)[1].split('digest = "', 1)[1][:71]
        for version in ("0.5", _PREDECESSOR)
    }
    return (
        'schema_version = "1.0"\ncatalog_major = 5\n\n'
        f"{indent}[[packages]]\n"
        f'{indent}  id = "{_FAMILY}"\n'
        f'{indent}  version = "0.5"\n'
        f'{indent}  digest = "{digests["0.5"]}"\n'
        f'{indent}  role = "retained"\n\n'
        f"{indent}[[packages]]\n"
        f'{indent}  id = "{_FAMILY}"\n'
        f'{indent}  version = "{_PREDECESSOR}"\n'
        f'{indent}  digest = "{digests[_PREDECESSOR]}"\n'
        f"{indent}  role = {role}{comment}\n"
    )


def _mini_repository(tmp_path: Path, catalog: str | None = None) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(_ROOT / "standards" / _FAMILY, root / "standards" / _FAMILY, symlinks=True)
    (root / "catalogs").mkdir()
    (root / "catalogs" / "5.toml").write_text(catalog or _catalog(), encoding="utf-8")
    tests_dir = root / "tests" / "package_contract"
    tests_dir.mkdir(parents=True)
    (tests_dir / "test_python_coding_0_6.py").write_text(
        "def test_alpha() -> None:\n    pass\n", encoding="utf-8"
    )
    return root


def _snapshot(root: Path) -> dict[str, bytes | str]:
    """Every path under `root`, mapped to file bytes or a symlink's raw target."""
    state: dict[str, bytes | str] = {}
    for path in sorted(root.rglob("*")):
        key = path.relative_to(root).as_posix()
        if path.is_symlink():
            state[key] = f"-> {path.readlink()}"
        elif path.is_file():
            state[key] = path.read_bytes()
        else:
            state[key] = "<dir>"
    return state


# ── apply_cut rollback ──────────────────────────────────────────────────────


class _Injected(RuntimeError):
    pass


def _fail_after_write(path_suffix: str) -> Callable[[pytest.MonkeyPatch, Path], None]:
    """Let `atomic_write` complete the matching write, then raise.

    Failing *after* the bytes land is the hard case: the rollback has to undo a
    write that succeeded, not merely skip one that never happened.
    """

    def install(monkeypatch: pytest.MonkeyPatch, _root: Path) -> None:
        real = cut_successor.atomic_write

        def wrapped(path: Path, content: bytes) -> None:
            real(path, content)
            if path.as_posix().endswith(path_suffix):
                raise _Injected(f"after writing {path_suffix}")

        monkeypatch.setattr(cut_successor, "atomic_write", wrapped)

    return install


def _fail_in(name: str) -> Callable[[pytest.MonkeyPatch, Path], None]:
    def install(monkeypatch: pytest.MonkeyPatch, _root: Path) -> None:
        def boom(*_args: object, **_kwargs: object) -> object:
            raise _Injected(name)

        monkeypatch.setattr(cut_successor, name, boom)

    return install


def _fail_after_copy(monkeypatch: pytest.MonkeyPatch, _root: Path) -> None:
    real = shutil.copytree

    def wrapped(source: Path, target: Path, **_kwargs: object) -> object:
        # apply_cut copies into the directory it created exclusively.
        real(source, target, symlinks=True, dirs_exist_ok=True)
        raise _Injected("after copytree")

    monkeypatch.setattr(cut_successor.shutil, "copytree", wrapped)


def _fail_scan_read(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Make one file in the copied tree unreadable to the occurrence scan."""
    target = root / "standards" / _FAMILY / "versions" / _SUCCESSOR / "README.md"
    real = Path.read_text

    def wrapped(self: Path, *args: object, **kwargs: object) -> str:
        if self == target:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(Path, "read_text", wrapped)


@pytest.mark.parametrize(
    ("label", "inject", "expected"),
    [
        ("after the tree copy", _fail_after_copy, _Injected),
        ("after the manifest rewrite", _fail_after_write("/payload.toml"), _Injected),
        ("in integrity validation", _fail_in("validate_payload_integrity"), _Injected),
        ("in occurrence scanning", _fail_in("_predecessor_occurrences"), _Injected),
        ("on an unreadable scanned file", _fail_scan_read, PackageContractError),
        ("after the family index write", _fail_after_write("/standard.toml"), _Injected),
        ("after the catalog write", _fail_after_write("/5.toml"), _Injected),
        ("in the scaffold-source read", _fail_in("_scaffold_source"), _Injected),
        ("after the scaffold write", _fail_after_write("/test_python_coding_0_7.py"), _Injected),
    ],
)
def test_apply_cut__failure__leaves_the_tree_byte_identical_and_retry_succeeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    inject: Callable[[pytest.MonkeyPatch, Path], None],
    expected: type[BaseException],
) -> None:
    root = _mini_repository(tmp_path)
    before = _snapshot(root)
    plan = plan_cut(root, _FAMILY, _SUCCESSOR, scaffold_test=True)

    with monkeypatch.context() as patch:
        inject(patch, root)
        with pytest.raises(expected):
            apply_cut(plan)

    assert _snapshot(root) == before, label
    result = apply_cut(plan_cut(root, _FAMILY, _SUCCESSOR, scaffold_test=True))
    assert result.scaffold_written is not None
    assert result.scaffold_written.is_file()


def test_apply_cut__rollback_step_fails__keeps_original_error_and_notes_the_leftover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _mini_repository(tmp_path)
    catalog_before = (root / "catalogs" / "5.toml").read_bytes()
    plan = plan_cut(root, _FAMILY, _SUCCESSOR)
    real = cut_successor.atomic_write
    calls: list[Path] = []

    def wrapped(path: Path, content: bytes) -> None:
        calls.append(path)
        if path.name == "5.toml":
            raise _Injected("catalog write")
        # The restore of the family index is the second write to that file.
        if path.name == "standard.toml" and calls.count(path) == 2:
            raise OSError("index restore failed")
        real(path, content)

    monkeypatch.setattr(cut_successor, "atomic_write", wrapped)
    with pytest.raises(_Injected) as caught:
        apply_cut(plan)

    notes = getattr(caught.value, "__notes__", [])
    assert any("standard.toml" in note and "index restore failed" in note for note in notes)
    # The steps after the failed one still ran: the tree is gone and the
    # catalog untouched even though the index restore failed.
    assert not plan.target_dir.exists()
    assert (root / "catalogs" / "5.toml").read_bytes() == catalog_before


# ── plan_cut scaffold guard ─────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["file", "dangling-symlink"])
def test_plan_cut__scaffold_path_occupied__is_refused(tmp_path: Path, kind: str) -> None:
    root = _mini_repository(tmp_path)
    target = root / "tests" / "package_contract" / "test_python_coding_0_7.py"
    if kind == "file":
        target.write_text("", encoding="utf-8")
    else:
        target.symlink_to(tmp_path / "nowhere.py")

    with pytest.raises(PackageContractError, match="scaffold target already exists"):
        plan_cut(root, _FAMILY, _SUCCESSOR, scaffold_test=True)


# ── catalog demotion layout ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("indent", "role", "comment", "demoted"),
    [
        ("", "'default'", "", "  role = 'retained'"),
        (
            "",
            '"default"',
            "  # moved at the next cut",
            '  role = "retained"  # moved at the next cut',
        ),
        ("    ", '"default"', "", '  role = "retained"'),
    ],
)
def test_insert_catalog_entry__demotion__preserves_indent_quotes_and_comments(
    tmp_path: Path, indent: str, role: str, comment: str, demoted: str
) -> None:
    root = _mini_repository(tmp_path, _catalog(indent=indent, role=role, comment=comment))
    catalog_path = root / "catalogs" / "5.toml"
    before = catalog_path.read_text(encoding="utf-8").splitlines()

    apply_cut(plan_cut(root, _FAMILY, _SUCCESSOR))

    after = catalog_path.read_text(encoding="utf-8").splitlines()
    assert after[: len(before) - 1] == before[:-1], "lines before the role must not move"
    assert after[len(before) - 1] == f"{indent}{demoted}"
    inserted = after[len(before) :]
    assert inserted[0] == ""
    assert inserted[1] == f"{indent}[[packages]]"
    assert all(line.startswith(f"{indent}  ") for line in inserted[2:])
    assert inserted[-1] == f'{indent}  role = "default"'
    roles = [line.split("=", 1)[1].strip() for line in after if line.strip().startswith("role")]
    assert sum("default" in value for value in roles) == 1


# ── CLI exit status and `--json` stdout ─────────────────────────────────────


def _install_writers(
    monkeypatch: pytest.MonkeyPatch,
    projection: int | type[BaseException],
    render: int,
) -> list[str]:
    """Replace both follow-on writers; return the log of which ones ran.

    Each fake prints a status line to stdout, as the real writers do, so the
    `--json` cases prove that line is kept out of the JSON document.
    """
    ran: list[str] = []

    def fake_projection(argv: list[str]) -> int:
        ran.append(argv[0])
        print("Wrote payload projection")
        if isinstance(projection, int):
            return projection
        raise projection("symlink rewrite failed")

    def fake_render(_argv: list[str]) -> int:
        ran.append("render-catalog")
        print("Wrote generated catalog: standards/catalog.md")
        return render

    monkeypatch.setattr(package_cli, "run_standards", fake_projection)
    monkeypatch.setattr(graph_cli, "_run_render_catalog", fake_render)
    return ran


@pytest.mark.parametrize(
    ("projection", "render", "status", "ran"),
    [
        (0, 0, 0, ["sync-payload-projection", "render-catalog"]),
        (1, 0, 1, ["sync-payload-projection"]),
        (2, 0, 2, ["sync-payload-projection"]),
        (0, 1, 1, ["sync-payload-projection", "render-catalog"]),
        (0, 2, 2, ["sync-payload-projection", "render-catalog"]),
        (OSError, 0, 2, ["sync-payload-projection"]),
    ],
)
@pytest.mark.parametrize("json_mode", [False, True])
def test_cut_successor__follow_on_status__is_propagated_and_json_stdout_is_one_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    projection: int | type[BaseException],
    render: int,
    status: int,
    ran: list[str],
    json_mode: bool,
) -> None:
    root = _mini_repository(tmp_path)
    log = _install_writers(monkeypatch, projection, render)
    argv = ["standards", "cut-successor", _FAMILY, _SUCCESSOR, "--root", str(root)]

    assert main([*argv, "--json"] if json_mode else argv) == status
    # The short circuit: a projection that did not write leaves the catalog
    # render unattempted.
    assert log == ran

    captured = capsys.readouterr()
    if json_mode:
        document = json.loads(captured.out)
        assert document["ok"] is (status == 0)
        assert document["follow_on"]["status"] == status
        assert document["plan"]["successor"] == _SUCCESSOR
        # The writers' own status text stays visible, on stderr.
        assert "Wrote payload projection" in captured.err
        error = document["follow_on"]["error"]
        if projection is OSError:
            assert "symlink rewrite failed" in error
        else:
            assert error is None
    else:
        assert "Wrote payload projection" in captured.out
    if projection is OSError:
        assert "symlink rewrite failed" in captured.err


def test_cut_successor__json_cut_failure__stdout_is_one_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _mini_repository(tmp_path)
    log = _install_writers(monkeypatch, 0, 0)

    def boom(*_args: object, **_kwargs: object) -> object:
        raise PackageContractError("injected integrity failure")

    monkeypatch.setattr(cut_successor, "validate_payload_integrity", boom)
    argv = ["standards", "cut-successor", _FAMILY, _SUCCESSOR, "--root", str(root), "--json"]

    assert main(argv) == 2
    document = json.loads(capsys.readouterr().out)
    assert document == {"ok": False, "code": "cut_error", "error": "injected integrity failure"}
    assert log == []
    assert not (root / "standards" / _FAMILY / "versions" / _SUCCESSOR).exists()


# ── ownership and cleanup robustness ────────────────────────────────────────


def test_apply_cut__target_appears_before_create__competitor_work_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another actor creates the successor directory, with work in it, in the
    # window after the existence checks. Patching `os.mkdir` covers both an
    # explicit `mkdir` and the `os.makedirs` inside `copytree`, so the race is
    # injected wherever the cut first creates the directory.
    root = _mini_repository(tmp_path)
    plan = plan_cut(root, _FAMILY, _SUCCESSOR, scaffold_test=True)
    before = _snapshot(root)
    real_mkdir = os.mkdir

    def racing_mkdir(path: str | os.PathLike[str], mode: int = 0o777, **kwargs: object) -> None:
        if Path(path) == plan.target_dir and not plan.target_dir.exists():
            real_mkdir(path, mode)
            (plan.target_dir / "work.txt").write_text("competitor\n", encoding="utf-8")
        real_mkdir(path, mode, **kwargs)  # pyright: ignore[reportArgumentType]

    with monkeypatch.context() as patch:
        patch.setattr(os, "mkdir", racing_mkdir)
        with pytest.raises((PackageContractError, FileExistsError)):
            apply_cut(plan)

    assert (plan.target_dir / "work.txt").read_text(encoding="utf-8") == "competitor\n"
    # The only difference from the pre-cut tree is the competitor's own work.
    competitor = plan.target_dir.relative_to(root).as_posix()
    assert _snapshot(root) == {
        **before,
        competitor: "<dir>",
        f"{competitor}/work.txt": b"competitor\n",
    }


def test_apply_cut__rmtree_raises__original_error_survives_with_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _mini_repository(tmp_path)
    catalog_before = (root / "catalogs" / "5.toml").read_bytes()
    plan = plan_cut(root, _FAMILY, _SUCCESSOR)

    def broken_rmtree(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("rmtree exploded")

    with monkeypatch.context() as patch:
        _fail_after_write("/5.toml")(patch, root)
        patch.setattr(cut_successor.shutil, "rmtree", broken_rmtree)
        with pytest.raises(_Injected) as caught:
            apply_cut(plan)

    notes = getattr(caught.value, "__notes__", [])
    assert any("rmtree exploded" in note for note in notes)
    assert (root / "catalogs" / "5.toml").read_bytes() == catalog_before


# ── catalog edit semantic check ─────────────────────────────────────────────


def _two_family_catalog(*, role_key: str = "role", header_comment: str = "") -> str:
    """The family under cut followed directly by another consumer family's default."""
    base = _catalog(role='"default"')
    other_digest = base.split('digest = "', 1)[1][:71]
    return (
        base
        + f"\n[[packages]]{header_comment}\n"
        + '  id = "zz-other"\n'
        + '  version = "1.0"\n'
        + f'  digest = "{other_digest}"\n'
        + '  role = "default"\n'
    ).replace('  role = "default"\n', f'  {role_key} = "default"\n', 1)


def _parsed_roles(catalog_path: Path) -> dict[tuple[str, str], str]:
    raw = tomllib.loads(catalog_path.read_text(encoding="utf-8"))
    return {(entry["id"], entry["version"]): entry["role"] for entry in raw["packages"]}


def test_insert_catalog_entry__commented_neighbour_header__leaves_other_family_alone(
    tmp_path: Path,
) -> None:
    root = _mini_repository(tmp_path, _two_family_catalog(header_comment="  # next family"))
    catalog_path = root / "catalogs" / "5.toml"

    apply_cut(plan_cut(root, _FAMILY, _SUCCESSOR))

    assert _parsed_roles(catalog_path) == {
        (_FAMILY, "0.5"): "retained",
        (_FAMILY, _PREDECESSOR): "retained",
        (_FAMILY, _SUCCESSOR): "default",
        ("zz-other", "1.0"): "default",
    }
    assert "[[packages]]  # next family" in catalog_path.read_text(encoding="utf-8")


def test_insert_catalog_entry__quoted_role_key__is_refused_and_nothing_changes(
    tmp_path: Path,
) -> None:
    # A quoted key is valid TOML the line matcher cannot see; without the parse
    # check the predecessor kept `default` beside the successor's.
    root = _mini_repository(tmp_path, _two_family_catalog(role_key='"role"'))
    before = _snapshot(root)
    plan = plan_cut(root, _FAMILY, _SUCCESSOR, scaffold_test=True)

    with pytest.raises(PackageContractError, match="refusing a textual edit"):
        apply_cut(plan)

    assert _snapshot(root) == before


# ── standalone sync-payload-projection I/O failure ──────────────────────────


@pytest.mark.parametrize("json_mode", [False, True])
def test_sync_payload_projection__real_filesystem_error__exits_2_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], json_mode: bool
) -> None:
    # A real writer run, no fakes: a regular file sits where the catalog
    # projection directory must be created, so the writer's own `mkdir` raises
    # FileExistsError — an error even root cannot bypass, unlike a chmod.
    root = tmp_path / "repo"
    shutil.copytree(_ROOT / "standards" / _FAMILY, root / "standards" / _FAMILY, symlinks=True)
    (root / "catalogs").mkdir()
    real_catalog = (_ROOT / "catalogs" / "5.toml").read_text(encoding="utf-8")
    head, *blocks = real_catalog.split("[[packages]]")
    (root / "catalogs" / "5.toml").write_text(
        head + "".join(f"[[packages]]{block}" for block in blocks if f'id = "{_FAMILY}"' in block),
        encoding="utf-8",
    )
    blocker = root / "src" / "project_standards" / "catalogs"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("not a directory\n", encoding="utf-8")
    argv = ["standards", "sync-payload-projection", "--root", str(root)]

    assert main([*argv, "--json"] if json_mode else argv) == 2

    captured = capsys.readouterr()
    if json_mode:
        document = json.loads(captured.out)
        assert document["ok"] is False
        assert document["code"] == "projection_error"
        assert "File exists" in document["error"]
    else:
        assert captured.out == ""
        assert captured.err.startswith("error: ")
        assert "Traceback" not in captured.err
