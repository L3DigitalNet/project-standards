"""Contract of the repository-level `instruction_files` setting (ADR 0032).

Claude Code reads `AGENTS.md` only where no `CLAUDE.md` exists, so the dangerous
failure is silent: managed blocks withdrawn from a `CLAUDE.md` that still exists
are simply no longer seen. The tests therefore pin the refusal as firmly as the
retargeting.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from project_standards.control_plane.codec import parse_config, parse_lock, render_lock
from project_standards.control_plane.diagnostics import ActionKind, ControlFinding
from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.executor import ApplyRequest, apply_reconciliation
from project_standards.control_plane.models import CentralLock, ControlHeader, InstructionFiles
from project_standards.control_plane.planner import (
    PlannerRequest,
    ReconciliationPlan,
    plan_reconciliation,
)
from project_standards.control_plane.provider_inputs import provider_dispatch_input
from project_standards.package_contract.payload import JsonValue, ProviderOperation
from tests.control_plane.planner_helpers import (
    ContributionFixture,
    resolution_request,
    write_payload,
)

_BOTH = ("claude-code", "codex")


def _block(owner: str, body: str) -> bytes:
    return (
        "<!-- prettier-ignore-start -->\n\n"
        f"<!-- BEGIN project-standards:{owner} -->\n{body}\n"
        f"<!-- END project-standards:{owner} -->\n\n"
        "<!-- prettier-ignore-end -->\n"
    ).encode()


def _contribution(owner: str, target: str, harness: str) -> ContributionFixture:
    return {
        "id": f"{target.split('.')[0].lower()}-instructions",
        "target": target,
        "adapter": "markdown-block",
        "scope": f"block:{owner}",
        "content": _block(owner, f"{owner} rules from the {target} declaration."),
        "when_any": [{"option": "harnesses", "contains": harness}],
    }


def _payload(root: Path, owner: str = "demo", *, claude_only: bool = False) -> InstalledPayload:
    contributions = [_contribution(owner, "CLAUDE.md", "claude-code")]
    if not claude_only:
        contributions.append(_contribution(owner, "AGENTS.md", "codex"))
    return write_payload(
        root / f"payload-{owner}",
        owner,
        contributions=contributions,
        option_properties={
            "harnesses": {
                "type": "array",
                "items": {"enum": list(_BOTH)},
                "default": list(_BOTH),
            }
        },
    )


def _planner(
    repo: Path,
    payloads: Sequence[InstalledPayload],
    *,
    mode: InstructionFiles = InstructionFiles.AGENTS_MD,
    harnesses: Sequence[str] = _BOTH,
    lock: CentralLock | None = None,
) -> PlannerRequest:
    config: Mapping[str, JsonValue] = {"harnesses": list(harnesses)}
    resolution = resolution_request(
        payloads,
        configs={item.manifest.payload.standard: config for item in payloads},
        previous_lock=lock,
    )
    header = ControlHeader(
        schema_version="1.2",
        catalog=resolution.desired.project_standards.catalog,
        instruction_files=mode,
    )
    desired = resolution.desired.model_copy(update={"project_standards": header})
    return PlannerRequest(repo, replace(resolution, desired=desired), tuple(payloads))


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".standards").mkdir(parents=True)
    return repo


def _apply(planner: PlannerRequest) -> CentralLock:
    lock_path = planner.repo / ".standards/lock.toml"
    if not lock_path.exists():
        lock_path.write_bytes(render_lock(planner.resolution.previous_lock))
    result = apply_reconciliation(
        ApplyRequest(planner=planner, expected_plan=plan_reconciliation(planner))
    )
    assert result.success, (result.error_code, result.verification_findings)
    return parse_lock(lock_path.read_bytes())


def _kinds(plan: ReconciliationPlan) -> dict[str, ActionKind]:
    return {action.target: action.kind for action in plan.actions}


def _shadowed(plan: ReconciliationPlan) -> list[ControlFinding]:
    return [item for item in plan.findings if item.code == "CP-INSTRUCTION-FILE-SHADOWED"]


def test_control_header__instruction_files_before_schema_1_2__is_rejected() -> None:
    for version in ("1.0", "1.1"):
        with pytest.raises(ValidationError, match="instruction_files requires"):
            ControlHeader.model_validate(
                {"schema_version": version, "catalog": "5", "instruction_files": "agents-md"}
            )
    with pytest.raises(ValidationError):
        ControlHeader.model_validate(
            {"schema_version": "1.2", "catalog": "5", "instruction_files": "both"}
        )


def test_control_header__role_at_schema_1_2__is_still_accepted() -> None:
    header = ControlHeader.model_validate(
        {"schema_version": "1.2", "catalog": "5", "role": "producer"}
    )
    assert header.role == "producer"
    assert header.instruction_files is InstructionFiles.PER_HARNESS


def test_control_header__default_mode__stays_out_of_the_config_digest_basis() -> None:
    # The lock digests this dump, so a serialized default would report every
    # existing consumer as drifted on upgrade.
    implicit = parse_config(b'[project_standards]\nschema_version = "1.0"\ncatalog = "5"\n')
    assert implicit.model_dump(mode="json")["project_standards"] == {
        "schema_version": "1.0",
        "catalog": "5",
    }
    chosen = parse_config(
        b'[project_standards]\nschema_version = "1.2"\ncatalog = "5"\n'
        b'instruction_files = "agents-md"\n'
    )
    assert chosen.model_dump(mode="json")["project_standards"]["instruction_files"] == "agents-md"


def test_plan__per_harness_mode__writes_one_block_per_selected_harness(tmp_path: Path) -> None:
    plan = plan_reconciliation(
        _planner(_repo(tmp_path), [_payload(tmp_path)], mode=InstructionFiles.PER_HARNESS)
    )

    assert _kinds(plan) == {"AGENTS.md": ActionKind.CREATE, "CLAUDE.md": ActionKind.CREATE}


@pytest.mark.parametrize("harnesses", [_BOTH, ("claude-code",), ("codex",)], ids="+".join)
def test_plan__agents_md_mode__writes_the_agents_declaration_once(
    tmp_path: Path, harnesses: tuple[str, ...]
) -> None:
    plan = plan_reconciliation(_planner(_repo(tmp_path), [_payload(tmp_path)], harnesses=harnesses))

    assert plan.findings == ()
    assert _kinds(plan) == {"AGENTS.md": ActionKind.CREATE}
    content = plan.proposed_content("AGENTS.md").decode()
    assert content.count("BEGIN project-standards:demo") == 1
    assert "from the AGENTS.md declaration" in content


def test_plan__agents_md_mode_with_a_claude_only_declaration__retargets_it(
    tmp_path: Path,
) -> None:
    plan = plan_reconciliation(_planner(_repo(tmp_path), [_payload(tmp_path, claude_only=True)]))

    assert _kinds(plan) == {"AGENTS.md": ActionKind.CREATE}
    assert "from the CLAUDE.md declaration" in plan.proposed_content("AGENTS.md").decode()


@pytest.mark.parametrize("preexisting", [False, True], ids=["created", "preexisting"])
def test_apply__switch_to_agents_md_with_only_managed_blocks__deletes_claude_md(
    tmp_path: Path, preexisting: bool
) -> None:
    repo = _repo(tmp_path)
    if preexisting:
        (repo / "CLAUDE.md").write_text("\n")
    payloads = [_payload(tmp_path, "alpha"), _payload(tmp_path, "beta")]
    lock = _apply(_planner(repo, payloads, mode=InstructionFiles.PER_HARNESS))
    assert (repo / "CLAUDE.md").read_text().count("BEGIN project-standards:") == 2

    lock = _apply(_planner(repo, payloads, lock=lock))

    assert not (repo / "CLAUDE.md").exists()
    assert (repo / "AGENTS.md").read_text().count("BEGIN project-standards:") == 2
    assert {item.path.original for item in lock.artifacts} == {"AGENTS.md"}
    settled = plan_reconciliation(_planner(repo, payloads, lock=lock))
    assert settled.applicable
    assert set(_kinds(settled).values()) == {ActionKind.NOOP}


def test_plan__switch_to_agents_md_with_consumer_text_left__refuses_and_keeps_the_blocks(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    (repo / "CLAUDE.md").write_text("# House rules\n\nNever deploy on Friday.\n")
    payloads = [_payload(tmp_path)]
    lock = _apply(_planner(repo, payloads, mode=InstructionFiles.PER_HARNESS))
    before = (repo / "CLAUDE.md").read_bytes()

    plan = plan_reconciliation(_planner(repo, payloads, lock=lock))

    assert not plan.applicable
    (finding,) = _shadowed(plan)
    assert (finding.path, finding.severity) == ("CLAUDE.md", "error")
    assert "AGENTS.md" in finding.hint
    assert plan.next_lock == lock
    assert (repo / "CLAUDE.md").read_bytes() == before


@pytest.mark.parametrize(
    ("path", "severity"),
    [
        ("CLAUDE.md", "error"),
        (".claude/CLAUDE.md", "error"),
        ("CLAUDE.local.md", "warning"),
    ],
)
def test_plan__agents_md_mode_with_an_unmanaged_claude_file__reports_the_shadow(
    tmp_path: Path, path: str, severity: str
) -> None:
    repo = _repo(tmp_path)
    (repo / path).parent.mkdir(exist_ok=True)
    (repo / path).write_text("Unmanaged.\n")

    plan = plan_reconciliation(_planner(repo, [_payload(tmp_path)]))

    assert [(item.path, item.severity) for item in _shadowed(plan)] == [(path, severity)]
    # A personal, usually uncommitted file must not block the shared repository.
    assert plan.applicable is (severity == "warning")


@pytest.mark.parametrize(
    ("path", "link", "accepted"),
    [
        ("CLAUDE.md", "AGENTS.md", True),
        (".claude/CLAUDE.md", "../AGENTS.md", True),
        ("CLAUDE.md", "docs/other.md", False),
    ],
)
def test_plan__agents_md_mode_with_a_claude_symlink__accepts_only_agents_md(
    tmp_path: Path, path: str, link: str, accepted: bool
) -> None:
    repo = _repo(tmp_path)
    (repo / path).parent.mkdir(exist_ok=True)
    (repo / path).symlink_to(link)

    plan = plan_reconciliation(_planner(repo, [_payload(tmp_path)]))

    assert (_shadowed(plan) == []) is accepted


def test_plan__per_harness_mode_with_an_unmanaged_claude_file__reports_nothing(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    (repo / "CLAUDE.md").write_text("Unmanaged.\n")

    plan = plan_reconciliation(
        _planner(repo, [_payload(tmp_path)], mode=InstructionFiles.PER_HARNESS)
    )

    assert plan.findings == ()


def test_verification_input__only_agents_md_mode__names_the_instruction_file(
    tmp_path: Path,
) -> None:
    # Retained payload versions predate the key, so the default mode must send
    # them exactly the input they were released against.
    payload = write_payload(
        tmp_path / "verified",
        "verified",
        contributions=[_contribution("verified", "CLAUDE.md", "claude-code")],
        verify_providers=["verify-demo"],
        option_properties={"harnesses": {"type": "array", "default": list(_BOTH)}},
    )
    inputs = {
        mode: provider_dispatch_input(
            None,
            ProviderOperation.VERIFY,
            provider_id="verify-demo",
            repo=repo,
            standard_id="verified",
            plan=plan_reconciliation(_planner(repo, [payload], mode=mode)),
        )
        for mode in InstructionFiles
        for repo in [_repo(tmp_path / mode.value)]
    }

    assert "instruction_files" not in inputs[InstructionFiles.PER_HARNESS]
    assert inputs[InstructionFiles.AGENTS_MD]["instruction_files"] == "agents-md"
