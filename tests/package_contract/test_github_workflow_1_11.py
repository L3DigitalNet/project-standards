"""Pin the GitHub Workflow 1.11 correction cut.

1.11 ships six source fixes that only reach consumers as new bytes: admission through a
pull request's merge commit (#275) and the exclusive floor (#273), order-independent
required-check selection that fails closed on evidence it cannot classify or prove
complete (#261), one disposition-record grammar (#264), bounded relayed text with
decisions taken on GitHub's original values (#265), and the documented accepted residuals
(#254). It is also the first build on Go 1.26.12, which clears the standard-library
advisories the 1.10 binary's toolchain carried.

The behavior is proven by the Go suite against a fake transport and real git
repositories. What this file pins is what the Go suite cannot see: that the shipped bytes
are the ones built from that source, that the payload is wired as the family default,
that 1.10 is untouched, and that the delivered documentation names every finding code
the corrections introduce, since an agent reading a refusal has only the skill and its
references to look the code up in.

1.11 is a retained predecessor from the 1.12 cut: 1.12 took the default and
`scripts/build-gh-workflow.sh` moved with it. The 1.11 payload's own bytes are unchanged
and still proven here.
"""

from __future__ import annotations

import hashlib
import platform
import re
import stat
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

from project_standards.control_plane.distribution import InstalledPayload
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import load_payload_manifest
from project_standards.package_contract.repository import build_package_repository
from tests.package_contract.helpers import assert_schema_payload_references
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = _ROOT / "standards/github-workflow"
_V110 = _FAMILY / "versions/1.10"
_V111 = _FAMILY / "versions/1.11"
_PROJECTION_111 = _ROOT / "src/project_standards/payloads/github-workflow/1.11"

_BINARY = "skills/github-workflow/bin/gh-workflow"
_SKILL = "skills/github-workflow/SKILL.md"
_PR_STANDARD = "skills/github-workflow/references/pr-standard.md"
_SUMMARY_FORMAT = "skills/github-workflow/references/summary-format.md"

# NFR-006: SKILL.md is read on every GitHub action, so the 1.11 admission and exit-class
# text was paid for by compressing prose elsewhere in the file, not by raising the ceiling.
_SKILL_MAX_LINES = 70
_SKILL_MAX_BYTES = 12000

# The toolchain go.mod pins. The binary records it in its build information, so a stale
# toolchain on a builder shows up here as well as in `go-verify-binary`.
_TOOLCHAIN = b"go1.26.12"

_LINUX_AMD64 = platform.system() == "Linux" and platform.machine() in {"x86_64", "amd64"}
_requires_binary = pytest.mark.skipif(
    not _LINUX_AMD64, reason="the payload ships a linux/amd64 build of gh-workflow only"
)


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def _payload(root: Path) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _text(relative: str) -> str:
    return (_V111 / relative).read_text(encoding="utf-8")


def test_github_workflow_1_11__delivered_units__move_only_the_declared_surfaces() -> None:
    """Everything outside this set survives byte-for-byte from 1.10.

    No provider, configuration option, or envelope schema changes, so an adopter's
    rendered `policy.toml` is 1.10's apart from `package_version`. What moves is the
    binary and the prose that describes its corrected behavior.
    """
    changed = frozenset(
        {
            "README.md",
            "adopt.md",
            "agent-summary.md",
            "payload.toml",
            "schemas/provider-input.schema.json",
            _PR_STANDARD,
            _SUMMARY_FORMAT,
            _SKILL,
            _BINARY,
        }
    )
    predecessor_files = _files(_V110)
    successor_files = _files(_V111)

    assert successor_files.keys() == predecessor_files.keys()
    for relative in predecessor_files.keys() - changed:
        assert successor_files[relative].read_bytes() == predecessor_files[relative].read_bytes()


def test_github_workflow_1_11__skill__stays_within_its_budget() -> None:
    skill = (_V111 / _SKILL).read_bytes()

    assert len(skill.decode("utf-8").splitlines()) <= _SKILL_MAX_LINES
    assert len(skill) <= _SKILL_MAX_BYTES


def test_github_workflow_1_11__build_script__no_longer_targets_this_version() -> None:
    """The build script must not point back at a released payload.

    `scripts/build-gh-workflow.sh` targets the successor from the moment it is cut. A
    script pointed back here would rebuild over immutable bytes and stamp them with the
    wrong version. The positive pin lives in the test file of the cut under development.
    """
    build_script = (_ROOT / "scripts/build-gh-workflow.sh").read_text(encoding="utf-8")

    assert f'ARTIFACT_OUTPUT_PATH="standards/github-workflow/versions/1.11/{_BINARY}"' not in (
        build_script
    )
    assert '-X main.version=1.11"' not in build_script


def test_github_workflow_1_11__binary__is_declared_by_the_payload_it_ships_in() -> None:
    """Both artifact rows pin the rebuilt bytes, not 1.10's.

    Reconcile installs the tool under `.agents/` and `.claude/`; a digest that agrees with
    only one row, or with the 1.10 bytes, ships a tool integrity refuses to write.
    """
    committed = _V111 / _BINARY
    digest = f"sha256:{hashlib.sha256(committed.read_bytes()).hexdigest()}"
    manifest = tomllib.loads((_V111 / "payload.toml").read_text(encoding="utf-8"))
    artifacts = {
        entry["id"]: entry for entry in cast("list[dict[str, str]]", manifest["artifacts"])
    }

    assert committed.read_bytes() != (_V110 / _BINARY).read_bytes()
    for artifact_id in ("tool-binary", "tool-binary-claude"):
        assert artifacts[artifact_id]["source"] == _BINARY
        assert artifacts[artifact_id]["digest"] == digest
        assert artifacts[artifact_id]["mode"] == "0755"
    assert stat.S_IMODE(committed.stat().st_mode) == 0o755


def test_github_workflow_1_11__binary__is_built_with_the_pinned_toolchain() -> None:
    """The fixed Go toolchain is what clears the 1.10 binary's standard-library advisories."""
    assert _TOOLCHAIN in (_V111 / _BINARY).read_bytes()
    assert _TOOLCHAIN not in (_V110 / _BINARY).read_bytes()


@_requires_binary
def test_github_workflow_1_11__binary__reports_the_version_it_ships_with() -> None:
    """NFR-005: the stamp, the payload directory, and the build script move together."""
    result = subprocess.run(
        [str(_V111 / _BINARY), "help"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    output = result.stdout + result.stderr

    assert "gh-workflow 1.11" in output
    assert "land" in output


@_requires_binary
def test_github_workflow_1_11__binary__states_the_exclusive_floor_in_its_help() -> None:
    """#273: the help an operator reads names the floor as an exclusive lower bound."""
    result = subprocess.run(
        [str(_V111 / _BINARY), "admission", "-h"],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert "exclusive lower bound" in result.stdout + result.stderr


def test_github_workflow_1_11__predecessor_bytes_and_catalog_roles__stay_exact() -> None:
    """1.10 is advertised, so its bytes may not move and its role only steps back."""
    manifest = load_payload_manifest(_V110 / "payload.toml")
    assert (
        validate_payload_integrity(_V110, manifest).aggregate_digest.value
        == "sha256:93c2d40b83875ea82f98cec17567c667eca5327e68b81006a661e3cfa4ad2b99"
    )
    assert (
        hashlib.sha256((_V110 / _BINARY).read_bytes()).hexdigest()
        == "6868b345a31a320f3fd0762893a9d86a83120f5f9a4d45411fae2ec5f4d69c01"
    )

    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    roles = {
        item["version"]: item["role"]
        for item in cast("list[dict[str, str]]", catalog["packages"])
        if item["id"] == "github-workflow"
    }
    # Withdrawing an advertised package is a catalog-major transition (ADR 0024), so
    # every predecessor stays advertised and only its role moves to `retained`.
    assert roles == {
        **{f"1.{minor}": "retained" for minor in range(12)},
        "1.12": "default",
    }


def test_github_workflow_1_11__machine_readable_payload__carries_no_stale_1_10_reference() -> None:
    """Guard the copied-payload failure mode: constants left pointing at 1.10.

    Markdown is excluded because README and adopt.md carry this cut's account of what
    changed, which cannot be written without naming 1.10.
    """
    assert assert_schema_payload_references(build_package_repository(_ROOT)) == []

    stale = {
        relative
        for relative, path in _files(_V111).items()
        if path.suffix in {".json", ".toml", ".yml", ".yaml"}
        and re.search(
            r"(?<![\d.])1\.10(?!\d)", re.sub(r"#.*", "", path.read_text(encoding="utf-8"))
        )
    }
    assert stale == set()
    assert load_payload_manifest(_V111 / "payload.toml").payload.version.value == "1.11"
    assert "version: '1.11'" in _text(_SKILL)


def test_github_workflow_1_11__projection_and_index__are_complete() -> None:
    source_files = set(_files(_V111))
    projected_files = {
        path.relative_to(_PROJECTION_111).as_posix()
        for path in payload_tree(_PROJECTION_111)
        if path.is_symlink()
    }
    assert projected_files == source_files
    assert all(
        (_PROJECTION_111 / relative).resolve() == (_V111 / relative).resolve()
        for relative in source_files
    )

    standard = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    versions = {
        item["version"]: item for item in cast("list[dict[str, str]]", standard["versions"])
    }
    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    catalog_digest = next(
        item["digest"]
        for item in cast("list[dict[str, str]]", catalog["packages"])
        if item["id"] == "github-workflow" and item["version"] == "1.11"
    )
    aggregate = _payload(_V111).integrity.aggregate_digest.value
    assert versions["1.11"]["payload"] == "versions/1.11/payload.toml"
    assert versions["1.11"]["digest"] == aggregate == catalog_digest
    assert "github-workflow@1.11" in (_ROOT / "standards/catalog.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "code",
    [
        "GHW-ADMISSION-BRANCH-INVALID",
        "GHW-ADMISSION-SHALLOW",
        "GHW-ADMISSION-EMPTY-RANGE",
        "GHW-ADMISSION-PR-DUPLICATE",
        "GHW-ADMISSION-PR-BASE",
        "GHW-ADMISSION-PR-UNVERIFIED",
        "GHW-PR-MERGE-CHECK-AMBIGUOUS",
    ],
)
def test_github_workflow_1_11__pr_standard__names_each_new_finding_code(code: str) -> None:
    """An agent handed one of these refusals finds its meaning in the delivered reference."""
    assert code in _text(_PR_STANDARD)


def test_github_workflow_1_11__records_what_the_cut_changed() -> None:
    """The delivered prose names each corrected behavior and every accepted residual."""
    readme = _text("README.md")
    assert "# GitHub Workflow Standard 1.11" in readme
    assert "### What 1.11 changed" in readme
    for issue in ("#275", "#273", "#261", "#264", "#265", "#254"):
        assert issue in readme
    # #254's revised acceptance criteria: each residual with its reason and its trigger.
    residuals = readme.split("## 7. Accepted residuals", 1)[1]
    for heading in (
        "### Disposition records are attributed by login only",
        "### The trusted-author allowlist cannot be configured",
        "### `GET /user` is required, so installation tokens cannot run some commands",
        "### GraphQL error arrays are decoded in full",
    ):
        section = residuals.split(heading, 1)[1].split("\n### ", 1)[0]
        assert "**Why accepted:**" in section
        assert "**Revisit when**" in section

    pr_standard = _text(_PR_STANDARD)
    assert "exclusive" in pr_standard
    assert "first-parent" in pr_standard
    assert "`workflow_dispatch` run never counts" in pr_standard
    assert "first line is exactly `Final-Disposition: VALUE`" in pr_standard

    summary_format = _text(_SUMMARY_FORMAT)
    assert "## Output bounds" in summary_format
    assert "--literal-pathspecs" in summary_format

    adopt = _text("adopt.md")
    assert "# Adopt GitHub Workflow 1.11" in adopt
    assert "### Upgrading from 1.10" in adopt

    assert "# GitHub Workflow 1.11 summary" in _text("agent-summary.md")
