"""Pin the GitHub Workflow 1.12 instruction-file and routing-block cut.

1.12 changes two things consumers see. Its validator accepts the managed block in
AGENTS.md for every harness when the repository keeps AGENTS.md as its only instruction
file (ADR 0032; proven end to end in `tests/test_agents_md_only_consumer.py`). Its block
names `land` and carries no subcommand count, because the count went stale while every
gate stayed green (issue #299).
"""

from __future__ import annotations

import hashlib
import importlib.util
import platform
import re
import stat
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import load_payload_manifest
from project_standards.package_contract.repository import build_package_repository
from tests.package_contract.helpers import assert_schema_payload_references
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = _ROOT / "standards/github-workflow"
_V111 = _FAMILY / "versions/1.11"
_V112 = _FAMILY / "versions/1.12"
_PROJECTION_112 = _ROOT / "src/project_standards/payloads/github-workflow/1.12"
_V111_AGGREGATE = "sha256:b613f6c9280b79fee9e996934c45dcf24ce7afe3ed83a318a79b8eee9da1e3d3"

_BINARY = "skills/github-workflow/bin/gh-workflow"
_SKILL = "skills/github-workflow/SKILL.md"
_PROVIDER = "providers/gh_workflow.py"

# NFR-006 and NFR-003, both unchanged. `land` was paid for by trimming the block's prose.
_SKILL_MAX_LINES = 70
_SKILL_MAX_BYTES = 12000
_BLOCK_MAX_BYTES = 2400
_MAX_LOGIN = "a" * 39

_requires_binary = pytest.mark.skipif(
    not (platform.system() == "Linux" and platform.machine() in {"x86_64", "amd64"}),
    reason="the payload ships a linux/amd64 build of gh-workflow only",
)


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def _catalog_rows() -> dict[str, dict[str, str]]:
    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    return {
        item["version"]: item
        for item in cast("list[dict[str, str]]", catalog["packages"])
        if item["id"] == "github-workflow"
    }


def _default_payload() -> Path:
    default = next(version for version, row in _catalog_rows().items() if row["role"] == "default")
    return _FAMILY / "versions" / default


def _block_body(payload: Path, organization: str = "ExampleOrg") -> str:
    spec = importlib.util.spec_from_file_location("gh_workflow_provider", payload / _PROVIDER)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("str", module._block_body(organization))  # pyright: ignore[reportPrivateUsage]


def _help(payload: Path) -> str:
    result = subprocess.run(
        [str(payload / _BINARY), "help"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    return result.stdout + result.stderr


def _routed_subcommands(markdown: str) -> set[str]:
    """Return the `gh-workflow` subcommands a routing table's second column names.

    A code span names one when it starts with a bare word; `gh …` spans are raw GitHub
    CLI routes and `--flag` spans continue the command before them.
    """
    names: set[str] = set()
    for line in markdown.splitlines():
        cells = re.split(r"(?<!\\)\|", line)
        if not line.startswith("|") or len(cells) < 4:
            continue
        for span in re.findall(r"`([^`]+)`", cells[2]):
            word = span.split()[0]
            if re.fullmatch(r"[a-z][a-z-]*", word) and word != "gh":
                names.add(word)
    return names


def test_github_workflow_1_12__delivered_units__move_only_the_declared_surfaces() -> None:
    changed = {
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "payload.toml",
        "schemas/provider-input.schema.json",
        _PROVIDER,
        _SKILL,
        _BINARY,
    }
    predecessor, successor = _files(_V111), _files(_V112)

    assert successor.keys() == predecessor.keys()
    assert {
        relative
        for relative in predecessor
        if successor[relative].read_bytes() != predecessor[relative].read_bytes()
    } == changed


@_requires_binary
def test_github_workflow__default_block_skill_and_binary__name_the_same_subcommands() -> None:
    """#299: a delegated worker reads only the block, so it must not miss a subcommand.

    This follows the catalog default rather than pinning 1.12, so the next cut that adds a
    subcommand to one surface and forgets another fails here.
    """
    payload = _default_payload()
    shipped = set(
        re.findall(r"^  ([a-z][a-z-]*)  ", _help(payload).split("Subcommands:", 1)[1], re.M)
    )

    assert "land" in shipped
    assert _routed_subcommands((payload / _SKILL).read_text(encoding="utf-8")) == shipped
    assert _routed_subcommands(_block_body(payload)) == shipped


def test_github_workflow_1_12__block_and_skill__state_no_subcommand_count() -> None:
    number = r"\b(?:all|every|the) (?:ten|eleven|twelve|thirteen|\d+)\b"

    assert re.search(number, _block_body(_V112), re.I) is None
    assert re.search(number, (_V112 / _SKILL).read_text(encoding="utf-8"), re.I) is None


def test_github_workflow_1_12__block_and_skill__stay_within_their_budgets() -> None:
    skill = (_V112 / _SKILL).read_bytes()

    assert len(_block_body(_V112, _MAX_LOGIN).encode("utf-8")) <= _BLOCK_MAX_BYTES
    assert len(skill.decode("utf-8").splitlines()) <= _SKILL_MAX_LINES
    assert len(skill) <= _SKILL_MAX_BYTES


def test_github_workflow_1_12__build_script__targets_this_version() -> None:
    """A script left on a released payload would rebuild over immutable bytes."""
    build_script = (_ROOT / "scripts/build-gh-workflow.sh").read_text(encoding="utf-8")

    assert f'ARTIFACT_OUTPUT_PATH="standards/github-workflow/versions/1.12/{_BINARY}"' in (
        build_script
    )
    assert 'ARTIFACT_LDFLAGS="-s -w -buildid= -X main.version=1.12"' in build_script


def test_github_workflow_1_12__binary__is_declared_by_the_payload_it_ships_in() -> None:
    committed = _V112 / _BINARY
    digest = f"sha256:{hashlib.sha256(committed.read_bytes()).hexdigest()}"
    manifest = tomllib.loads((_V112 / "payload.toml").read_text(encoding="utf-8"))
    artifacts = {
        entry["id"]: entry for entry in cast("list[dict[str, str]]", manifest["artifacts"])
    }

    for artifact_id in ("tool-binary", "tool-binary-claude"):
        assert artifacts[artifact_id]["source"] == _BINARY
        assert artifacts[artifact_id]["digest"] == digest
        assert artifacts[artifact_id]["mode"] == "0755"
    assert stat.S_IMODE(committed.stat().st_mode) == 0o755


@_requires_binary
def test_github_workflow_1_12__binary__reports_the_version_it_ships_with() -> None:
    assert "gh-workflow 1.12" in _help(_V112)


def test_github_workflow_1_12__predecessor_bytes_and_catalog_roles__stay_exact() -> None:
    manifest = load_payload_manifest(_V111 / "payload.toml")

    assert validate_payload_integrity(_V111, manifest).aggregate_digest.value == _V111_AGGREGATE
    assert {version: row["role"] for version, row in _catalog_rows().items()} == {
        **{f"1.{minor}": "retained" for minor in range(12)},
        "1.12": "default",
    }


def test_github_workflow_1_12__machine_readable_payload__carries_no_stale_reference() -> None:
    """Guard the copied-payload failure mode: constants left pointing at 1.11."""
    assert assert_schema_payload_references(build_package_repository(_ROOT)) == []

    stale = {
        relative
        for relative, path in _files(_V112).items()
        if path.suffix in {".json", ".toml", ".yml", ".yaml"}
        and re.search(
            r"(?<![\d.])1\.11(?!\d)", re.sub(r"#.*", "", path.read_text(encoding="utf-8"))
        )
    }
    assert stale == set()
    assert load_payload_manifest(_V112 / "payload.toml").payload.version.value == "1.12"
    assert "version: '1.12'" in (_V112 / _SKILL).read_text(encoding="utf-8")


def test_github_workflow_1_12__projection_and_index__are_complete() -> None:
    source_files = set(_files(_V112))
    projected = {
        path.relative_to(_PROJECTION_112).as_posix(): path
        for path in payload_tree(_PROJECTION_112)
        if path.is_symlink()
    }
    assert projected.keys() == source_files
    assert all(link.resolve() == (_V112 / name).resolve() for name, link in projected.items())

    standard = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    versions = {
        item["version"]: item for item in cast("list[dict[str, str]]", standard["versions"])
    }
    aggregate = validate_payload_integrity(
        _V112, load_payload_manifest(_V112 / "payload.toml")
    ).aggregate_digest.value
    assert versions["1.12"]["payload"] == "versions/1.12/payload.toml"
    assert versions["1.12"]["digest"] == aggregate == _catalog_rows()["1.12"]["digest"]
    assert "github-workflow@1.12" in (_ROOT / "standards/catalog.md").read_text(encoding="utf-8")
