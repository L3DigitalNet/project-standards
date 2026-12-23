"""Reconcile a consumer that keeps AGENTS.md as its only instruction file (ADR 0032).

Agent Handoff and GitHub Workflow both write a managed block and both validate where it
landed, so they are the packages that could make `instruction_files = "agents-md"`
unusable. These tests run the real catalog defaults through the real distribution: the
engine tests in `tests/control_plane/test_instruction_files.py` use synthetic payloads and
cannot see a packaged validator that still insists on CLAUDE.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from project_standards.control_plane.bootstrap import initialize_control_plane
from project_standards.control_plane.cli import build_planner_request
from project_standards.control_plane.command_resolution import (
    invoke_selected_provider,
    resolve_selected_package,
)
from project_standards.control_plane.distribution import InstalledDistribution
from project_standards.control_plane.executor import ApplyRequest, apply_reconciliation
from project_standards.control_plane.planner import plan_reconciliation
from project_standards.control_plane.provider_inputs import provider_dispatch_input
from project_standards.package_contract.payload import ProviderOperation
from tests.installed_package import copy_installed_package

_PACKAGES = ("agent-handoff", "github-workflow")
_SELECTIONS = {
    "both": ("claude-code", "codex"),
    "claude-code": ("claude-code",),
    "codex": ("codex",),
}
_BLOCKS = tuple(f"<!-- BEGIN project-standards:{package} -->" for package in _PACKAGES)


@pytest.fixture(scope="module")
def distribution(tmp_path_factory: pytest.TempPathFactory) -> InstalledDistribution:
    installed = tmp_path_factory.mktemp("agents-md-distribution") / "project_standards"
    copy_installed_package(installed)
    return InstalledDistribution(installed, tool_release="5.0.0")


def _configure(repo: Path, harnesses: Sequence[str], *, agents_only: bool) -> None:
    selected = ", ".join(f'"{harness}"' for harness in harnesses)
    header = 'schema_version = "1.2"\ncatalog = "5"\n'
    if agents_only:
        header += 'instruction_files = "agents-md"\n'
    (repo / ".standards/config.toml").write_text(
        f"[project_standards]\n{header}\n"
        '[standards.agent-handoff]\nenabled = true\nversion = "latest"\n\n'
        '[standards.agent-handoff.config]\ncontract_version = "1.0"\n'
        f'startup = "automatic"\nharnesses = [{selected}]\n\n'
        '[standards.github-workflow]\nenabled = true\nversion = "latest"\n\n'
        '[standards.github-workflow.config]\norganization = "example-fixture-org"\n'
        f"harnesses = [{selected}]\n",
        encoding="utf-8",
    )


def _reconcile(repo: Path, distribution: InstalledDistribution) -> None:
    request = build_planner_request(repo, distribution, frozenset())
    plan = plan_reconciliation(request)
    assert plan.applicable, plan.findings
    result = apply_reconciliation(ApplyRequest(request, plan))
    assert result.success, (result.error_code, result.verification_findings)


def _consumer(
    root: Path,
    distribution: InstalledDistribution,
    harnesses: Sequence[str],
    *,
    agents_only: bool,
) -> Path:
    repo = root / "consumer"
    repo.mkdir(parents=True)
    initialize_control_plane(repo, "5", distribution=distribution)
    _configure(repo, harnesses, agents_only=agents_only)
    _reconcile(repo, distribution)
    return repo


def _instruction_findings(
    repo: Path, distribution: InstalledDistribution
) -> set[tuple[str, str, str]]:
    """Run each package's read-only checks with the input the public commands build."""
    found: set[tuple[str, str, str]] = set()
    for package in _PACKAGES:
        selected = resolve_selected_package(repo, package, distribution)
        assert selected is not None
        for operation in (ProviderOperation.VALIDATE, ProviderOperation.DRIFT_CHECK):
            result = invoke_selected_provider(
                selected, operation, provider_dispatch_input(selected, operation)
            )
            found.update(
                (package, finding.code, finding.path)
                for finding in result.findings
                if finding.path in {"AGENTS.md", "CLAUDE.md"}
            )
    return found


@pytest.mark.parametrize("selection", sorted(_SELECTIONS))
def test_agents_md_only_consumer__adoption__writes_every_block_to_agents_md(
    tmp_path: Path, distribution: InstalledDistribution, selection: str
) -> None:
    repo = _consumer(tmp_path, distribution, _SELECTIONS[selection], agents_only=True)

    text = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert [text.count(block) for block in _BLOCKS] == [1, 1]
    assert not (repo / "CLAUDE.md").exists()
    assert (repo / ".claude/settings.json").exists() == ("claude-code" in _SELECTIONS[selection])
    assert _instruction_findings(repo, distribution) == set()


def test_agents_md_only_consumer__switch__retires_claude_md_and_can_go_back(
    tmp_path: Path, distribution: InstalledDistribution
) -> None:
    harnesses = _SELECTIONS["both"]
    repo = _consumer(tmp_path, distribution, harnesses, agents_only=False)
    before = (repo / "CLAUDE.md").read_bytes()

    _configure(repo, harnesses, agents_only=True)
    _reconcile(repo, distribution)
    assert not (repo / "CLAUDE.md").exists()
    assert _instruction_findings(repo, distribution) == set()

    _configure(repo, harnesses, agents_only=False)
    _reconcile(repo, distribution)
    assert (repo / "CLAUDE.md").read_bytes() == before
    assert _instruction_findings(repo, distribution) == set()


def test_agents_md_only_consumer__block_left_in_claude_md__is_profile_drift(
    tmp_path: Path, distribution: InstalledDistribution
) -> None:
    repo = _consumer(tmp_path, distribution, _SELECTIONS["claude-code"], agents_only=True)
    (repo / "CLAUDE.md").write_bytes((repo / "AGENTS.md").read_bytes())

    # The copy also draws a size warning, since no lock entry owns its bytes.
    findings = _instruction_findings(repo, distribution)
    assert {item for item in findings if item[1].endswith("-PROFILE-DRIFT")} == {
        ("agent-handoff", "AH-PROFILE-DRIFT", "CLAUDE.md"),
        ("github-workflow", "GHW-PROFILE-DRIFT", "CLAUDE.md"),
    }


def test_agents_md_only_consumer__block_missing_from_agents_md__is_reported(
    tmp_path: Path, distribution: InstalledDistribution
) -> None:
    repo = _consumer(tmp_path, distribution, _SELECTIONS["claude-code"], agents_only=True)
    (repo / "AGENTS.md").write_text("# Local rules\n", encoding="utf-8")

    assert _instruction_findings(repo, distribution) == {
        ("agent-handoff", "AH-INSTRUCTIONS-INVALID", "AGENTS.md"),
        ("github-workflow", "GHW-DRIFT", "AGENTS.md"),
    }


def test_agents_md_only_consumer__default_mode__still_requires_claude_md(
    tmp_path: Path, distribution: InstalledDistribution
) -> None:
    repo = _consumer(tmp_path, distribution, _SELECTIONS["both"], agents_only=False)
    (repo / "CLAUDE.md").write_text("# Local rules\n", encoding="utf-8")

    assert _instruction_findings(repo, distribution) == {
        ("agent-handoff", "AH-INSTRUCTIONS-INVALID", "CLAUDE.md"),
        ("github-workflow", "GHW-DRIFT", "CLAUDE.md"),
    }
