from __future__ import annotations

import contextlib
import hashlib
import json
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

import project_standards.control_plane.planner as planner_module
import project_standards.control_plane.snapshot as snapshot_module
from project_standards.control_plane.adapters.toml import TomlAdapter
from project_standards.control_plane.codec import parse_lock, render_lock
from project_standards.control_plane.diagnostics import (
    ActionKind,
    ControlAction,
    ControlFinding,
    findings_to_jsonable,
)
from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.models import CentralLock
from project_standards.control_plane.planner import (
    PlannerRequest,
    ReconciliationPlan,
    plan_reconciliation,
)
from project_standards.control_plane.providers import (
    ProviderInvocation,
    ProviderResult,
    invoke_provider,
)
from project_standards.control_plane.resolution import DeclaredTransition
from project_standards.control_plane.schemas import ReconciliationPlanSchema
from project_standards.package_contract.paths import (
    PackageVersion,
    SafeRelativePath,
    Sha256Digest,
)
from project_standards.package_contract.payload import (
    ArtifactPolicy,
    JsonValue,
    ProviderEffect,
)
from tests.control_plane.planner_helpers import (
    ContributionFixture,
    digest,
    locked_unit,
    previous_lock,
    resolution_request,
    write_payload,
)
from tests.control_plane.test_providers import (
    provider_invocation,
    write_provider_payload,
)


def _request(
    repo: Path,
    payloads: Sequence[InstalledPayload],
    *,
    lock: CentralLock | None = None,
    configs: Mapping[str, Mapping[str, JsonValue]] | None = None,
    provider_runner: Callable[[ProviderInvocation], ProviderResult] | None = None,
    transition_paths: frozenset[DeclaredTransition] = frozenset(),
) -> PlannerRequest:
    resolution = resolution_request(
        payloads,
        configs=configs,
        previous_lock=lock,
    )
    return PlannerRequest(
        repo=repo,
        resolution=replace(resolution, transition_paths=transition_paths),
        payloads=tuple(payloads),
        provider_runner=provider_runner,
    )


def _action(plan: ReconciliationPlan, target: str) -> ControlAction:
    return next(action for action in plan.actions if action.target == target)


def test_planner_composes_complete_virtual_tree_and_next_lock(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_bytes(b"[project]\nname = 'consumer'\n")
    alpha = write_payload(
        tmp_path / "alpha",
        "alpha",
        artifacts=[
            {"id": "tool", "target": "tools/alpha.py", "content": b"alpha\n"},
            {
                "id": "report",
                "target": ".standards/packages/alpha/report.md",
                "content": b"report\n",
            },
        ],
        contributions=[
            {
                "id": "line-length",
                "target": "pyproject.toml",
                "adapter": "toml",
                "scope": "key:/tool/ruff/line-length",
                "content": b"[tool.ruff]\nline-length = 100\n",
            }
        ],
        verify_providers=["verify-alpha"],
    )
    beta = write_payload(
        tmp_path / "beta",
        "beta",
        contributions=[
            {
                "id": "branch",
                "target": "pyproject.toml",
                "adapter": "toml",
                "scope": "key:/tool/coverage/branch",
                "content": b"[tool.coverage]\nbranch = true\n",
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (beta, alpha)))

    assert plan.applicable
    assert plan.findings == ()
    assert {action.target for action in plan.actions} == {
        ".standards/packages/alpha/report.md",
        "pyproject.toml",
        "tools/alpha.py",
    }
    assert _action(plan, "pyproject.toml").kind is ActionKind.UPDATE
    composed = plan.proposed_content("pyproject.toml")
    assert composed.startswith(b"[project]\nname = 'consumer'\n")
    assert b"[tool.coverage]\nbranch = true\n" in composed
    assert b"[tool.ruff]\nline-length = 100\n" in composed
    assert len(plan.next_lock.artifacts) == 4
    assert [request.provider_id for request in plan.verification_requests] == ["verify-alpha"]
    assert len(plan.preconditions) == 3
    public = plan.to_jsonable()
    assert public["schema_version"] == "1.3"
    assert ReconciliationPlanSchema.model_validate(public).schema_version == "1.3"
    assert json.dumps(public, sort_keys=True)
    assert "alpha\\n" not in json.dumps(public, sort_keys=True)
    assert (repo / "tools/alpha.py").exists() is False


@pytest.mark.parametrize("adapter", ["json", "jsonc"])
def test_fresh_json_family_target_is_prettier_clean(
    tmp_path: Path,
    adapter: str,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    payload = write_payload(
        tmp_path / "demo",
        "demo",
        contributions=[
            {
                "id": "tasks",
                "target": ".vscode/tasks.json",
                "adapter": adapter,
                "scope": "key:/tasks",
                "content": (
                    b'{"tasks":[{"label":"Project standards: check","type":"shell",'
                    b'"command":"uv run project-standards reconcile --check",'
                    b'"problemMatcher":[]}]}'
                ),
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (payload,)))

    assert plan.applicable
    assert plan.proposed_content(".vscode/tasks.json") == (
        b'{\n\t"tasks": [\n\t\t{\n\t\t\t"label": "Project standards: check",\n'
        b'\t\t\t"type": "shell",\n\t\t\t"command": '
        b'"uv run project-standards reconcile --check",\n'
        b'\t\t\t"problemMatcher": []\n\t\t}\n\t]\n}\n'
    )


def test_true_noop_action_uses_comparable_content_digests(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    payload = write_payload(
        tmp_path / "demo",
        "demo",
        contributions=[
            {
                "id": "setting",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/tool/enabled",
                "content": b'{"tool": {"enabled": true}}\n',
            }
        ],
    )
    initial = plan_reconciliation(_request(repo, (payload,)))
    content = initial.proposed_content("settings.json")
    (repo / "settings.json").write_bytes(content)

    settled = plan_reconciliation(_request(repo, (payload,), lock=initial.next_lock))

    action = _action(settled, "settings.json")
    assert action.kind is ActionKind.NOOP
    assert action.before_digest == digest(content)
    assert action.after_digest == digest(content)


@pytest.mark.parametrize(
    ("case", "expected", "expected_summary"),
    [
        ("adopt", ActionKind.ADOPT, "adopt matching managed units"),
        ("update", ActionKind.UPDATE, "update managed units in target"),
        ("repair", ActionKind.CREATE, "create composed target"),
        ("no-op", ActionKind.NOOP, "target already matches managed units"),
    ],
)
def test_whole_file_lifecycle_classification(
    tmp_path: Path,
    case: str,
    expected: ActionKind,
    expected_summary: str,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[{"id": "tool", "target": "tool.txt", "content": b"desired\n"}],
    )
    lock = None
    if case == "adopt":
        (repo / "tool.txt").write_bytes(b"desired\n")
    else:
        live = b"desired\n" if case == "no-op" else b"old\n"
        if case != "repair":
            (repo / "tool.txt").write_bytes(live)
            (repo / "tool.txt").chmod(0o644)
        recorded = b"desired\n" if case == "repair" else live
        lock = previous_lock(
            locked_unit(
                path="tool.txt",
                adapter="whole-file",
                scope="$file",
                owners=["demo"],
                semantic_digest=digest(recorded),
                content_digest=digest(recorded),
            )
        )

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert plan.applicable
    action = _action(plan, "tool.txt")
    assert action.kind is expected
    assert expected_summary in action.summary


def test_whole_file_mode_only_change_is_an_update(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "tool.sh"
    path.write_bytes(b"#!/bin/sh\n")
    path.chmod(0o644)
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "tool",
                "target": "tool.sh",
                "content": b"#!/bin/sh\n",
                "mode": "0755",
            }
        ],
    )
    lock = previous_lock(
        locked_unit(
            path="tool.sh",
            adapter="whole-file",
            scope="$file",
            owners=["demo"],
            semantic_digest=digest(b"#!/bin/sh\n"),
            content_digest=digest(b"#!/bin/sh\n"),
        )
    )

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert plan.applicable
    action = _action(plan, "tool.sh")
    assert action.kind is ActionKind.UPDATE
    assert action.before_mode == "0644"
    assert action.after_mode == "0755"
    assert plan.targets[0].mode == "0755"


def test_whole_file_update__undeclared_mode__preserves_observed_mode(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "tool.sh"
    installed = b"#!/bin/sh\necho old\n"
    desired = b"#!/bin/sh\necho new\n"
    path.write_bytes(installed)
    path.chmod(0o755)
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "tool",
                "target": "tool.sh",
                "content": desired,
                "mode": None,
            }
        ],
    )
    lock = previous_lock(
        {
            **locked_unit(
                path="tool.sh",
                adapter="whole-file",
                scope="$file",
                owners=["demo"],
                semantic_digest=digest(installed),
                content_digest=digest(installed),
            ),
            "mode": None,
        }
    )

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert plan.applicable
    assert _action(plan, "tool.sh").kind is ActionKind.UPDATE
    target = next(item for item in plan.targets if item.target == "tool.sh")
    assert target.mode == "0755"


@pytest.mark.parametrize("enabled", [True, False])
def test_edited_create_only_file_is_preserved_on_reapply_and_disable(
    tmp_path: Path,
    enabled: bool,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    installed = b"installed\n"
    edited = b"consumer edit\n"
    path = repo / "usage.md"
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "usage",
                "target": "usage.md",
                "content": installed,
                "policy": "create-only",
            }
        ],
    )
    initial = plan_reconciliation(_request(repo, (payload,)))
    path.write_bytes(initial.proposed_content("usage.md"))
    path.write_bytes(edited)
    lock = initial.next_lock
    resolution = resolution_request((payload,), previous_lock=lock)
    if not enabled:
        desired = resolution.desired.model_copy(
            update={
                "standards": {
                    "demo": resolution.desired.standards["demo"].model_copy(
                        update={"enabled": False}
                    )
                }
            }
        )
        resolution = replace(resolution, desired=desired)

    plan = plan_reconciliation(
        PlannerRequest(repo=repo, resolution=resolution, payloads=(payload,))
    )

    assert plan.applicable
    assert plan.findings == ()
    assert _action(plan, "usage.md").kind is ActionKind.PRESERVE
    assert plan.proposed_content("usage.md") == edited
    if enabled:
        assert plan.next_lock == lock


def test_truncated_create_only_file_is_preserved_not_removed(tmp_path: Path) -> None:
    """A create-only artifact emptied by its consumer stays preserved (issue #66).

    Whole-file PRESERVE renders the current bytes, so a zero-byte target renders
    b"" exactly like a removal does. Planning must read the unit action, not the
    rendered length, or `reconcile --apply` deletes the consumer's file.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "notes.md"
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "notes",
                "target": "notes.md",
                "content": b"installed\n",
                "policy": "create-only",
            }
        ],
    )
    initial = plan_reconciliation(_request(repo, (payload,)))
    path.write_bytes(initial.proposed_content("notes.md"))
    path.write_bytes(b"")
    lock = initial.next_lock

    plan = plan_reconciliation(
        PlannerRequest(
            repo=repo,
            resolution=resolution_request((payload,), previous_lock=lock),
            payloads=(payload,),
        )
    )

    assert plan.applicable
    assert plan.findings == ()
    assert _action(plan, "notes.md").kind is ActionKind.PRESERVE
    assert plan.proposed_content("notes.md") == b""
    assert all(action.kind is not ActionKind.REMOVE for action in plan.actions)
    # `reconcile --check` reports drift from a mutating action or a lock change;
    # a preserved truncation is neither.
    assert plan.next_lock == lock


def _absence_findings(plan: ReconciliationPlan) -> tuple[ControlFinding, ...]:
    return tuple(finding for finding in plan.findings if finding.code == "CP-CREATE-ONLY-ABSENT")


def _stale_create_only_findings(plan: ReconciliationPlan) -> tuple[ControlFinding, ...]:
    return tuple(finding for finding in plan.findings if finding.code == "CP-CREATE-ONLY-STALE")


@pytest.mark.parametrize(
    ("declaration_kind", "target", "adapter", "scope", "old_content", "new_content"),
    [
        pytest.param(
            "artifact",
            "usage.md",
            "whole-file",
            "$file",
            b"old usage\n",
            b"new usage\n",
            id="whole-file",
        ),
        pytest.param(
            "contribution",
            "settings.json",
            "json",
            "key:/tool/enabled",
            b'{"tool": {"enabled": false}}\n',
            b'{"tool": {"enabled": true}}\n',
            id="semantic-contribution",
        ),
    ],
)
def test_create_only_unit__matches_predecessor__reports_content_safe_advisory(
    tmp_path: Path,
    declaration_kind: str,
    target: str,
    adapter: str,
    scope: str,
    old_content: bytes,
    new_content: bytes,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    if declaration_kind == "artifact":
        old = write_payload(
            tmp_path / "old",
            "demo",
            version="1.0",
            artifacts=[
                {
                    "id": "content",
                    "target": target,
                    "content": old_content,
                    "policy": "create-only",
                }
            ],
        )
        selected = write_payload(
            tmp_path / "selected",
            "demo",
            version="2.0",
            artifacts=[
                {
                    "id": "content",
                    "target": target,
                    "content": new_content,
                    "policy": "create-only",
                }
            ],
        )
    else:
        old = write_payload(
            tmp_path / "old",
            "demo",
            version="1.0",
            contributions=[
                {
                    "id": "content",
                    "target": target,
                    "adapter": adapter,
                    "scope": scope,
                    "content": old_content,
                    "policy": "create-only",
                }
            ],
        )
        selected = write_payload(
            tmp_path / "selected",
            "demo",
            version="2.0",
            contributions=[
                {
                    "id": "content",
                    "target": target,
                    "adapter": adapter,
                    "scope": scope,
                    "content": new_content,
                    "policy": "create-only",
                }
            ],
        )
    seed = plan_reconciliation(_request(repo, (old,)))
    (repo / target).parent.mkdir(parents=True, exist_ok=True)
    (repo / target).write_bytes(seed.proposed_content(target))
    request = PlannerRequest(
        repo=repo,
        resolution=resolution_request((selected, old), selected_versions={"demo": "2.0"}),
        payloads=(selected, old),
    )

    plan = plan_reconciliation(request)
    without_history = plan_reconciliation(
        PlannerRequest(
            repo=repo,
            resolution=resolution_request(
                (selected,),
                selected_versions={"demo": "2.0"},
            ),
            payloads=(selected,),
        )
    )

    assert plan.applicable
    assert _action(plan, target).kind is ActionKind.PRESERVE
    assert plan.actions == without_history.actions
    assert plan.units == without_history.units
    assert plan.targets == without_history.targets
    assert plan.next_lock == without_history.next_lock
    findings = _stale_create_only_findings(plan)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity == "warning"
    assert finding.standard_id == "demo"
    assert finding.version == "2.0"
    assert finding.path == target
    assert finding.identity == scope
    assert "1.0" in finding.message
    assert "2.0" in finding.message
    assert finding.expected_digest is not None
    assert finding.actual_digest is not None
    assert old_content.decode().strip() not in repr(finding)
    assert plan.proposed_content(target) == (repo / target).read_bytes()


def test_create_only_unit__matches_repeated_older_digest__names_nearest_version(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    old_content = b"old usage\n"

    def payload(version: str, content: bytes) -> InstalledPayload:
        return write_payload(
            tmp_path / version,
            "demo",
            version=version,
            artifacts=[
                {
                    "id": "usage",
                    "target": "usage.md",
                    "content": content,
                    "policy": "create-only",
                }
            ],
        )

    oldest = payload("1.0", old_content)
    nearest = payload("1.1", old_content)
    selected = payload("2.0", b"current usage\n")
    (repo / "usage.md").write_bytes(old_content)
    request = PlannerRequest(
        repo=repo,
        resolution=resolution_request(
            (selected, oldest, nearest),
            selected_versions={"demo": "2.0"},
        ),
        payloads=(selected, oldest, nearest),
    )

    plan = plan_reconciliation(request)
    reordered = plan_reconciliation(
        PlannerRequest(
            repo=repo,
            resolution=resolution_request(
                (nearest, selected, oldest),
                selected_versions={"demo": "2.0"},
            ),
            payloads=(nearest, selected, oldest),
        )
    )

    [finding] = _stale_create_only_findings(plan)
    assert "1.1" in finding.message
    assert "1.0" not in finding.message
    assert reordered.findings == plan.findings


@pytest.mark.parametrize(
    ("observed", "selected_content", "old_content", "future_content"),
    [
        pytest.param(
            b"current\n",
            b"current\n",
            b"current\n",
            None,
            id="selected-match-wins-over-repeated-old-digest",
        ),
        pytest.param(
            b"consumer customization\n",
            b"current\n",
            b"old\n",
            None,
            id="customized",
        ),
        pytest.param(
            b"future\n",
            b"current\n",
            b"old\n",
            b"future\n",
            id="later-only",
        ),
    ],
)
def test_create_only_unit__nonhistorical_state__stays_silent(
    tmp_path: Path,
    observed: bytes,
    selected_content: bytes,
    old_content: bytes,
    future_content: bytes | None,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def payload(version: str, content: bytes) -> InstalledPayload:
        return write_payload(
            tmp_path / version,
            "demo",
            version=version,
            artifacts=[
                {
                    "id": "usage",
                    "target": "usage.md",
                    "content": content,
                    "policy": "create-only",
                }
            ],
        )

    old = payload("1.0", old_content)
    selected = payload("1.1", selected_content)
    payloads = [old, selected]
    if future_content is not None:
        payloads.append(payload("1.2", future_content))
    (repo / "usage.md").write_bytes(observed)

    plan = plan_reconciliation(
        PlannerRequest(
            repo=repo,
            resolution=resolution_request(
                payloads,
                selected_versions={"demo": "1.1"},
            ),
            payloads=tuple(reversed(payloads)),
        )
    )

    assert _stale_create_only_findings(plan) == ()
    assert _action(plan, "usage.md").kind in {ActionKind.ADOPT, ActionKind.PRESERVE}


def test_create_only_unit__absent_or_unrelated_or_managed__stays_silent(
    tmp_path: Path,
) -> None:
    old_content = b"old\n"
    selected_content = b"current\n"

    def payload(
        root: str,
        standard_id: str,
        version: str,
        target: str,
        content: bytes,
        policy: str = "create-only",
    ) -> InstalledPayload:
        return write_payload(
            tmp_path / root,
            standard_id,
            version=version,
            artifacts=[
                {
                    "id": "usage",
                    "target": target,
                    "content": content,
                    "policy": policy,
                }
            ],
        )

    old = payload("old", "demo", "1.0", "usage.md", old_content)
    selected = payload("selected", "demo", "2.0", "usage.md", selected_content)
    unrelated = payload("unrelated", "other", "1.0", "other.md", old_content)

    absent_repo = tmp_path / "absent"
    absent_repo.mkdir()
    absent_plan = plan_reconciliation(
        PlannerRequest(
            repo=absent_repo,
            resolution=resolution_request(
                (old, selected),
                selected_versions={"demo": "2.0"},
            ),
            payloads=(old, selected),
        )
    )
    assert _stale_create_only_findings(absent_plan) == ()

    unrelated_repo = tmp_path / "unrelated-repo"
    unrelated_repo.mkdir()
    (unrelated_repo / "usage.md").write_bytes(old_content)
    unrelated_plan = plan_reconciliation(
        PlannerRequest(
            repo=unrelated_repo,
            resolution=resolution_request(
                (selected, unrelated),
                selected_versions={"demo": "2.0"},
            ),
            payloads=(unrelated, selected),
        )
    )
    assert _stale_create_only_findings(unrelated_plan) == ()

    managed = payload(
        "managed",
        "demo",
        "2.0",
        "usage.md",
        selected_content,
        policy="managed",
    )
    managed_plan = plan_reconciliation(
        PlannerRequest(
            repo=unrelated_repo,
            resolution=resolution_request((old, managed)),
            payloads=(old, managed),
        )
    )
    assert _stale_create_only_findings(managed_plan) == ()


def test_create_only_unit__provider_generated_declaration__stays_silent(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.json").write_bytes(b'{"generated": false}\n')

    def payload(version: str) -> InstalledPayload:
        return write_payload(
            tmp_path / version,
            "demo",
            version=version,
            contributions=[
                {
                    "id": "generated",
                    "target": "settings.json",
                    "adapter": "json",
                    "scope": "key:/generated",
                    "provider": "render-generated",
                    "policy": "create-only",
                }
            ],
            render_providers=("render-generated",),
        )

    old = payload("1.0")
    selected = payload("2.0")

    def runner(_invocation: ProviderInvocation) -> ProviderResult:
        return ProviderResult(ProviderEffect.CONTENT, content=b'{"generated": true}\n')

    plan = plan_reconciliation(
        PlannerRequest(
            repo=repo,
            resolution=resolution_request(
                (old, selected),
                selected_versions={"demo": "2.0"},
            ),
            payloads=(old, selected),
            provider_runner=runner,
        )
    )

    assert plan.applicable
    assert _stale_create_only_findings(plan) == ()
    assert _action(plan, "settings.json").kind is ActionKind.PRESERVE


def test_deleted_create_only_file_reports_a_named_absence_finding(tmp_path: Path) -> None:
    """A consumer-deleted create-only artifact explains its own drift (issue #70).

    Deleting the file leaves no semantic unit to plan, so reconciliation emits no
    mutating action and the only remaining drift signal is `next_lock !=
    previous_lock`. Before this finding an operator saw a bare `drift: true` with
    nothing to apply and had to diff the lock's `create_only_absences` partition
    by hand. The finding rides `plan.findings`, which is what the `--json`
    summary publishes, so the deletion is named in the summary itself.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "notes.md"
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "notes",
                "target": "notes.md",
                "content": b"installed\n",
                "policy": "create-only",
            }
        ],
    )
    initial = plan_reconciliation(_request(repo, (payload,)))
    path.write_bytes(initial.proposed_content("notes.md"))
    lock = initial.next_lock
    path.unlink()

    deleted = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert deleted.applicable
    assert all(
        action.kind not in {ActionKind.CREATE, ActionKind.UPDATE, ActionKind.REMOVE}
        for action in deleted.actions
    )
    assert deleted.next_lock != lock
    absences = _absence_findings(deleted)
    assert len(absences) == 1
    finding = absences[0]
    assert finding.severity == "warning"
    assert finding.path == "notes.md"
    assert finding.standard_id == "demo"
    assert "create-only" in finding.message
    assert [item.path.original for item in deleted.next_lock.create_only_absences] == ["notes.md"]
    published = cast("list[dict[str, JsonValue]]", deleted.to_jsonable()["findings"])
    assert {"CP-CREATE-ONLY-ABSENT"} & {str(item["code"]) for item in published}

    settled = plan_reconciliation(_request(repo, (payload,), lock=deleted.next_lock))

    # Once the absence is locked the deletion is steady state, not drift, so the
    # finding disappears instead of warning on every future check.
    assert settled.next_lock == deleted.next_lock
    assert _absence_findings(settled) == ()


def test_truncated_create_only_file_reports_no_absence_finding(tmp_path: Path) -> None:
    """The #66 truncation neighbor stays silent: zero bytes are not an absence.

    A zero-byte create-only file still holds a `$file` unit, so it is preserved
    with no drift and must not acquire the issue #70 absence finding — otherwise
    every `end-of-file-fixer` run would report a deletion that never happened.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "notes.md"
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "notes",
                "target": "notes.md",
                "content": b"installed\n",
                "policy": "create-only",
            }
        ],
    )
    initial = plan_reconciliation(_request(repo, (payload,)))
    path.write_bytes(initial.proposed_content("notes.md"))
    lock = initial.next_lock
    path.write_bytes(b"")

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert plan.findings == ()
    assert _absence_findings(plan) == ()
    assert _action(plan, "notes.md").kind is ActionKind.PRESERVE
    assert all(action.kind is not ActionKind.REMOVE for action in plan.actions)
    assert plan.next_lock == lock


def test_preexisting_create_only_file_is_preserved_without_a_lock(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    edited = b"consumer edit\n"
    (repo / "usage.md").write_bytes(edited)
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "usage",
                "target": "usage.md",
                "content": b"package template\n",
                "policy": "create-only",
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (payload,)))

    assert plan.applicable
    assert plan.findings == ()
    assert _action(plan, "usage.md").kind is ActionKind.PRESERVE
    assert plan.proposed_content("usage.md") == edited


def test_deleted_create_only_unit_moves_to_absence_and_is_not_resurrected(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "settings.json"
    consumer_content = b'{"consumer": true}\n'
    target.write_bytes(consumer_content)
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        contributions=[
            {
                "id": "tool-setting",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/tool/enabled",
                "content": b'{"tool": {"enabled": true}}\n',
                "policy": "create-only",
            }
        ],
    )
    installed = plan_reconciliation(_request(repo, (payload,)))
    target.write_bytes(installed.proposed_content("settings.json"))
    target.write_bytes(consumer_content)

    deleted = plan_reconciliation(_request(repo, (payload,), lock=installed.next_lock))

    assert deleted.applicable
    assert _action(deleted, "settings.json").kind is ActionKind.PRESERVE
    assert deleted.next_lock.project_standards.schema_version == "1.1"
    assert deleted.next_lock.artifacts == []
    assert len(deleted.next_lock.create_only_absences) == 1
    absence = deleted.next_lock.create_only_absences[0]
    assert absence.natural_key == ("settings.json", "json", "key:/tool/enabled")
    assert absence.owners == ("demo",)
    assert absence.versions == {"demo": PackageVersion("1.0")}

    settled = plan_reconciliation(_request(repo, (payload,), lock=deleted.next_lock))

    assert settled.applicable
    assert _action(settled, "settings.json").kind is ActionKind.PRESERVE
    assert settled.next_lock.artifacts == []
    assert settled.next_lock.create_only_absences == [absence]
    assert settled.proposed_content("settings.json") == consumer_content


def test_legacy_lock_infers_absence_only_for_matching_version_and_config(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.json").write_bytes(b"{}\n")
    contribution: ContributionFixture = {
        "id": "shared-setting",
        "target": "settings.json",
        "adapter": "json",
        "scope": "key:/tool/enabled",
        "content": b'{"tool": {"enabled": true}}\n',
        "policy": "create-only",
        "shared_identity": "tool-enabled",
    }
    alpha = write_payload(
        tmp_path / "alpha",
        "alpha",
        version="1.1",
        contributions=[contribution],
    )
    beta = write_payload(
        tmp_path / "beta",
        "beta",
        version="1.1",
        contributions=[contribution],
    )
    seeded = plan_reconciliation(_request(repo, (alpha, beta))).next_lock
    legacy_header = seeded.project_standards.model_copy(update={"schema_version": "1.0"})
    damaged = seeded.model_copy(
        update={
            "project_standards": legacy_header,
            "artifacts": [],
            "create_only_absences": [],
        }
    )
    legacy_content = render_lock(damaged).replace(
        b'schema_version = "1.1"',
        b'schema_version = "1.0"',
        1,
    )
    legacy = parse_lock(legacy_content)

    matching = plan_reconciliation(_request(repo, (alpha, beta), lock=legacy))

    assert matching.applicable
    assert _action(matching, "settings.json").kind is ActionKind.PRESERVE
    assert matching.next_lock.artifacts == []
    assert matching.next_lock.create_only_absences[0].owners == ("alpha", "beta")

    alpha_only_request = _request(repo, (alpha, beta), lock=matching.next_lock)
    alpha_only_desired = alpha_only_request.resolution.desired.model_copy(
        update={
            "standards": {
                **alpha_only_request.resolution.desired.standards,
                "beta": alpha_only_request.resolution.desired.standards["beta"].model_copy(
                    update={"enabled": False}
                ),
            }
        }
    )
    alpha_only = plan_reconciliation(
        replace(
            alpha_only_request,
            resolution=replace(
                alpha_only_request.resolution,
                desired=alpha_only_desired,
            ),
        )
    )
    refreshed = alpha_only.next_lock.create_only_absences[0]
    assert refreshed.owners == ("alpha",)
    assert refreshed.versions == {"alpha": PackageVersion("1.1")}

    current_header = legacy.project_standards.model_copy(update={"release": "5.1.0"})
    current_lock = legacy.model_copy(update={"project_standards": current_header})
    current_request = _request(repo, (alpha, beta), lock=current_lock)
    current_catalog_header = current_request.resolution.catalog.project_standards.model_copy(
        update={"release": "5.1.0"}
    )
    current_catalog = current_request.resolution.catalog.model_copy(
        update={"project_standards": current_catalog_header}
    )
    current = plan_reconciliation(
        replace(
            current_request,
            resolution=replace(current_request.resolution, catalog=current_catalog),
        )
    )
    assert _action(current, "settings.json").kind is ActionKind.UPDATE
    assert current.next_lock.create_only_absences == []

    beta_applied = legacy.standards["beta"]
    drifted_records = (
        beta_applied.model_copy(update={"resolved": PackageVersion("1.0")}),
        beta_applied.model_copy(
            update={"effective_config_digest": Sha256Digest(f"sha256:{'f' * 64}")}
        ),
    )
    for drifted_beta in drifted_records:
        drifted = legacy.model_copy(
            update={"standards": {**legacy.standards, "beta": drifted_beta}}
        )

        plan = plan_reconciliation(_request(repo, (alpha, beta), lock=drifted))

        assert plan.applicable
        assert _action(plan, "settings.json").kind is ActionKind.UPDATE
        assert plan.next_lock.create_only_absences == []


@pytest.mark.parametrize("created", [True, False])
def test_disabled_package_removes_created_and_preserves_adopted_file(
    tmp_path: Path,
    created: bool,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    content = b"installed\n"
    path = repo / "tool.txt"
    path.write_bytes(content)
    path.chmod(0o644)
    payload = write_payload(tmp_path / "payload", "demo")
    lock = previous_lock(
        locked_unit(
            path="tool.txt",
            adapter="whole-file",
            scope="$file",
            owners=["demo"],
            semantic_digest=digest(content),
            content_digest=digest(content),
            created_container=created,
        )
    )
    resolution = resolution_request((payload,), previous_lock=lock)
    disabled = resolution.desired.model_copy(
        update={
            "standards": {
                "demo": resolution.desired.standards["demo"].model_copy(update={"enabled": False})
            }
        }
    )
    request = PlannerRequest(
        repo=repo,
        resolution=replace(resolution, desired=disabled),
        payloads=(payload,),
    )

    plan = plan_reconciliation(request)

    expected = ActionKind.REMOVE if created else ActionKind.PRESERVE
    action = _action(plan, "tool.txt")
    assert action.kind is expected
    expected_summary = (
        "remove managed target" if created else "preserve consumer bytes outside managed changes"
    )
    assert expected_summary in action.summary


def test_disabled_package_with_already_missing_target_only_updates_lock(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    content = b"installed\n"
    payload = write_payload(tmp_path / "payload", "demo")
    lock = previous_lock(
        locked_unit(
            path="tool.txt",
            adapter="whole-file",
            scope="$file",
            owners=["demo"],
            semantic_digest=digest(content),
            content_digest=digest(content),
        )
    )
    resolution = resolution_request((payload,), previous_lock=lock)
    disabled = resolution.desired.model_copy(
        update={
            "standards": {
                "demo": resolution.desired.standards["demo"].model_copy(update={"enabled": False})
            }
        }
    )

    plan = plan_reconciliation(
        PlannerRequest(
            repo=repo,
            resolution=replace(resolution, desired=disabled),
            payloads=(payload,),
        )
    )

    assert plan.applicable
    action = _action(plan, "tool.txt")
    assert action.kind is ActionKind.NOOP
    assert action.after_digest is None
    assert plan.next_lock.artifacts == []


@pytest.mark.parametrize("created", [True, False], ids=["created", "preexisting"])
@pytest.mark.parametrize(
    ("target", "adapter", "scope"),
    [
        pytest.param("CLAUDE.md", "markdown-block", "block:demo", id="markdown"),
        pytest.param("settings.json", "json", "key:/tool/demo", id="json"),
        pytest.param("settings.jsonc", "jsonc", "key:/tool/demo", id="jsonc"),
        pytest.param("settings.toml", "toml", "key:/tool/demo", id="toml"),
        pytest.param("settings.yaml", "yaml", "key:/tool/demo", id="yaml"),
        pytest.param(".editorconfig", "editorconfig", "property:*#indent_size", id="editorconfig"),
    ],
)
def test_plan_reconciliation__withdrawn_unit_in_deleted_container__only_updates_lock(
    tmp_path: Path,
    target: str,
    adapter: str,
    scope: str,
    created: bool,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    payload = write_payload(tmp_path / "payload", "demo")
    lock = previous_lock(
        locked_unit(
            path=target,
            adapter=adapter,
            scope=scope,
            owners=["demo"],
            semantic_digest=digest(b"managed"),
            content_digest=digest(b"managed"),
            created_container=created,
        )
    )

    plan = plan_reconciliation(_request(repo, [payload], lock=lock))

    assert plan.applicable
    assert plan.findings == ()
    action = _action(plan, target)
    assert action.kind is ActionKind.NOOP
    assert action.after_digest is None
    assert plan.next_lock.artifacts == []


def test_plan_reconciliation__one_of_two_units_withdrawn_from_deleted_file__recreates_the_other(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    kept: ContributionFixture = {
        "id": "instructions",
        "target": "CLAUDE.md",
        "adapter": "markdown-block",
        "scope": "block:kept",
        "content": (
            b"<!-- prettier-ignore-start -->\n\n"
            b"<!-- BEGIN project-standards:kept -->\n"
            b"Kept.\n"
            b"<!-- END project-standards:kept -->\n\n"
            b"<!-- prettier-ignore-end -->\n"
        ),
    }
    payloads = [
        write_payload(tmp_path / "kept", "kept", contributions=[kept]),
        write_payload(tmp_path / "withdrawn", "withdrawn"),
    ]
    lock = previous_lock(
        *(
            locked_unit(
                path="CLAUDE.md",
                adapter="markdown-block",
                scope=f"block:{owner}",
                owners=[owner],
                semantic_digest=digest(content),
                content_digest=digest(content),
            )
            for owner, content in (("kept", b"Kept.\n"), ("withdrawn", b"Withdrawn.\n"))
        )
    )

    plan = plan_reconciliation(_request(repo, payloads, lock=lock))

    assert plan.findings == ()
    assert _action(plan, "CLAUDE.md").kind is ActionKind.CREATE
    rendered = plan.proposed_content("CLAUDE.md").decode()
    assert "BEGIN project-standards:kept" in rendered
    assert "project-standards:withdrawn" not in rendered
    assert [artifact.scope for artifact in plan.next_lock.artifacts] == ["block:kept"]


def test_shared_equal_unit_combines_owners_and_last_reference_stays_materialized(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    contribution: ContributionFixture = {
        "id": "indent",
        "target": ".editorconfig",
        "adapter": "editorconfig",
        "scope": "property:*#indent_size",
        "content": b"[*]\nindent_size = 4\n",
        "shared_identity": "indent-size",
    }
    alpha = write_payload(tmp_path / "alpha", "alpha", contributions=[contribution])
    beta = write_payload(tmp_path / "beta", "beta", contributions=[contribution])

    plan = plan_reconciliation(_request(repo, (alpha, beta)))

    assert plan.applicable
    assert plan.proposed_content(".editorconfig") == b"[*]\nindent_size = 4\n"
    unit = plan.next_lock.artifacts[0]
    assert unit.owners == ("alpha", "beta")


def test_shared_identity_cannot_refer_to_different_addresses(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    alpha = write_payload(
        tmp_path / "alpha",
        "alpha",
        contributions=[
            {
                "id": "indent",
                "target": ".editorconfig",
                "adapter": "editorconfig",
                "scope": "property:*#indent_size",
                "content": b"[*]\nindent_size = 4\n",
                "shared_identity": "indent-size",
            }
        ],
    )
    beta = write_payload(
        tmp_path / "beta",
        "beta",
        contributions=[
            {
                "id": "indent",
                "target": ".editorconfig",
                "adapter": "editorconfig",
                "scope": "property:*.py#indent_size",
                "content": b"[*.py]\nindent_size = 4\n",
                "shared_identity": "indent-size",
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (alpha, beta)))

    assert not plan.applicable
    assert "CP-SHARED-CONFLICT" in {finding.code for finding in plan.findings}


def test_provider_output_extension_input_and_package_local_output_are_planned(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    extension = repo / ".standards/extensions/demo/settings.json"
    extension.parent.mkdir(parents=True)
    extension.write_bytes(b'{"consumer": true}\n')
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "state",
                "target": ".standards/packages/demo/state.txt",
                "content": b"state\n",
            }
        ],
        contributions=[
            {
                "id": "provider-key",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/generated",
                "provider": "render-settings",
            }
        ],
        extensions=[
            {
                "id": "settings",
                "option": "settings_path",
                "media_type": "application/json",
                "path_policy": "repository-relative",
                "preferred_root": ".standards/extensions/demo/",
            }
        ],
        render_providers=["render-settings"],
    )
    calls: list[ProviderInvocation] = []

    def render(invocation: ProviderInvocation) -> ProviderResult:
        calls.append(invocation)
        return ProviderResult(ProviderEffect.CONTENT, content=b'{"generated": 7}\n')

    plan = plan_reconciliation(
        _request(
            repo,
            (payload,),
            configs={"demo": {"settings_path": extension.relative_to(repo).as_posix()}},
            provider_runner=render,
        )
    )

    assert plan.applicable
    assert plan.proposed_content("settings.json") == b'{ "generated": 7 }\n'
    assert plan.proposed_content(".standards/packages/demo/state.txt") == b"state\n"
    assert len(plan.next_lock.referenced_inputs) == 1
    assert plan.next_lock.referenced_inputs[0].digest.value == digest(extension.read_bytes())
    assert len(calls) == 1
    assert calls[0].snapshots["referenced_inputs"] == [
        {
            "standard_id": "demo",
            "extension_id": "settings",
            "path": ".standards/extensions/demo/settings.json",
            "digest": digest(extension.read_bytes()),
        }
    ]


def test_render_providers_receive_only_package_local_referenced_inputs(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    payloads: list[InstalledPayload] = []
    configs: dict[str, dict[str, JsonValue]] = {}
    for standard_id in ("alpha", "beta"):
        extension = repo / f"config/{standard_id}.json"
        extension.parent.mkdir(exist_ok=True)
        extension.write_text(f'{{"package": "{standard_id}"}}\n', encoding="utf-8")
        payloads.append(
            write_payload(
                tmp_path / standard_id,
                standard_id,
                contributions=[
                    {
                        "id": "provider-key",
                        "target": f"generated/{standard_id}.json",
                        "adapter": "json",
                        "scope": "key:/generated",
                        "provider": f"render-{standard_id}",
                    }
                ],
                extensions=[
                    {
                        "id": "settings",
                        "option": "settings_path",
                        "media_type": "application/json",
                        "path_policy": "repository-relative",
                    }
                ],
                render_providers=[f"render-{standard_id}"],
            )
        )
        configs[standard_id] = {"settings_path": extension.relative_to(repo).as_posix()}
    calls: list[ProviderInvocation] = []

    def render(invocation: ProviderInvocation) -> ProviderResult:
        calls.append(invocation)
        return ProviderResult(ProviderEffect.CONTENT, content=b'{"generated": true}\n')

    plan = plan_reconciliation(_request(repo, payloads, configs=configs, provider_runner=render))

    assert plan.applicable
    assert len(calls) == 2
    for invocation in calls:
        referenced = invocation.snapshots["referenced_inputs"]
        assert isinstance(referenced, list)
        assert len(referenced) == 1
        item = referenced[0]
        assert isinstance(item, dict)
        assert item["standard_id"] == invocation.standard_id


def test_overlapping_historical_lock_scopes_block_before_render(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    content = b"[tool.demo]\nvalue = 1\n"
    (repo / "pyproject.toml").write_bytes(content)
    adapter = TomlAdapter()
    state = adapter.inspect(
        content,
        ("table:/tool/demo", "key:/tool/demo/value"),
    )
    units = {unit.scope: unit for unit in state.units}
    lock = previous_lock(
        locked_unit(
            path="pyproject.toml",
            adapter="toml",
            scope="table:/tool/demo",
            owners=["demo"],
            semantic_digest=units["table:/tool/demo"].semantic_digest.value,
            content_digest=digest(units["table:/tool/demo"].raw),
        ),
        locked_unit(
            path="pyproject.toml",
            adapter="toml",
            scope="key:/tool/demo/value",
            owners=["demo"],
            semantic_digest=units["key:/tool/demo/value"].semantic_digest.value,
            content_digest=digest(units["key:/tool/demo/value"].raw),
        ),
    )
    payload = write_payload(tmp_path / "payload", "demo")

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert not plan.applicable
    assert "CP-LOCK-INCONSISTENT" in {finding.code for finding in plan.findings}


def test_declared_version_transition_replaces_parent_scope_with_child_key(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    content = b"[tool.demo]\nowned = 1\nconsumer = 2\n"
    (repo / "pyproject.toml").write_bytes(content)
    adapter = TomlAdapter()
    table = adapter.inspect(content, ("table:/tool/demo",)).units[0]
    lock = previous_lock(
        locked_unit(
            path="pyproject.toml",
            adapter="toml",
            scope="table:/tool/demo",
            owners=["demo"],
            semantic_digest=table.semantic_digest.value,
            content_digest=digest(table.raw),
        )
    )
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        version="1.1",
        contributions=[
            {
                "id": "owned",
                "target": "pyproject.toml",
                "adapter": "toml",
                "scope": "key:/tool/demo/owned",
                "content": b"[tool.demo]\nowned = 1\n",
            }
        ],
    )
    transition = DeclaredTransition("demo", PackageVersion("1.0"), PackageVersion("1.1"))

    plan = plan_reconciliation(
        _request(repo, (payload,), lock=lock, transition_paths=frozenset({transition}))
    )

    assert plan.applicable, plan.findings
    assert plan.proposed_content("pyproject.toml") == content
    managed = [
        unit.scope for unit in plan.next_lock.artifacts if unit.path.original == "pyproject.toml"
    ]
    assert managed == ["key:/tool/demo/owned"]


@pytest.mark.parametrize(
    ("scenario", "code"),
    [
        ("package-overlap", "CP-PACKAGE-OVERLAP"),
        ("adapter-conflict", "CP-ADAPTER-CONFLICT"),
        ("shared-conflict", "CP-SHARED-CONFLICT"),
        ("consumer-conflict", "CP-CONSUMER-CONFLICT"),
        ("malformed", "CP-MALFORMED-CONTAINER"),
        ("modified-managed", "CP-MODIFIED-MANAGED"),
    ],
)
def test_every_conflict_class_blocks_the_complete_plan(
    tmp_path: Path,
    scenario: str,
    code: str,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    lock = None
    alpha: InstalledPayload | None = None
    beta: InstalledPayload | None = None
    if scenario == "package-overlap":
        alpha = write_payload(
            tmp_path / "alpha",
            "alpha",
            artifacts=[{"id": "same", "target": "same.txt", "content": b"a\n"}],
        )
        beta = write_payload(
            tmp_path / "beta",
            "beta",
            artifacts=[{"id": "same", "target": "same.txt", "content": b"b\n"}],
        )
    else:
        first: ContributionFixture = {
            "id": "value",
            "target": "shared.toml",
            "adapter": "toml",
            "scope": "key:/tool/demo/value",
            "content": b"[tool.demo]\nvalue = 1\n",
        }
        second = first.copy()
        if scenario == "adapter-conflict":
            second.update(
                adapter="json",
                scope="key:/tool/demo/other",
                content=b'{"tool": {"demo": {"other": 2}}}\n',
            )
        elif scenario == "shared-conflict":
            first["shared_identity"] = "demo-value"
            second["shared_identity"] = "demo-value"
            second["content"] = b"[tool.demo]\nvalue = 2\n"
        elif scenario in {"consumer-conflict", "malformed", "modified-managed"}:
            alpha = write_payload(tmp_path / "alpha", "alpha", contributions=[first])
            beta = None
            if scenario == "consumer-conflict":
                (repo / "shared.toml").write_bytes(b"[tool.demo]\nvalue = 9\n")
            elif scenario == "malformed":
                (repo / "shared.toml").write_bytes(b"not = [toml")
            else:
                live = b"[tool.demo]\nvalue = 9\n"
                (repo / "shared.toml").write_bytes(live)
                desired_digest = f"sha256:{hashlib.sha256(b'1').hexdigest()}"
                lock = previous_lock(
                    locked_unit(
                        path="shared.toml",
                        adapter="toml",
                        scope="key:/tool/demo/value",
                        owners=["alpha"],
                        semantic_digest=desired_digest,
                        content_digest=digest(b"1"),
                    )
                )
        if scenario not in {"consumer-conflict", "malformed", "modified-managed"}:
            alpha = write_payload(tmp_path / "alpha", "alpha", contributions=[first])
            beta = write_payload(tmp_path / "beta", "beta", contributions=[second])
    assert alpha is not None
    payloads = (alpha,) if beta is None else (alpha, beta)

    plan = plan_reconciliation(_request(repo, payloads, lock=lock))

    assert not plan.applicable
    assert code in {finding.code for finding in plan.findings}
    assert (repo / "shared.toml").read_bytes() if (repo / "shared.toml").exists() else True


def test_planner__malformed_toml_target__reports_safe_structural_location(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "shared.toml").write_bytes(b'[tool.demo]\nvalue = null\nsecret = "must-not-appear"\n')
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        contributions=[
            {
                "id": "value",
                "target": "shared.toml",
                "adapter": "toml",
                "scope": "key:/tool/demo/value",
                "content": b"[tool.demo]\nvalue = 1\n",
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (payload,)))

    finding = next(item for item in plan.findings if item.code == "CP-MALFORMED-CONTAINER")
    assert finding.path == "shared.toml"
    assert finding.locus == "TOML syntax"
    assert finding.line == 2
    assert finding.column == 9
    assert "must-not-appear" not in json.dumps(findings_to_jsonable((finding,)))


def test_canonical_order_controls_placement_never_value_selection(tmp_path: Path) -> None:
    baseline_repo = tmp_path / "baseline"
    baseline_repo.mkdir()
    alpha = write_payload(
        tmp_path / "alpha",
        "alpha",
        contributions=[
            {
                "id": "zeta",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/zeta",
                "content": b'{"zeta": 2}\n',
            }
        ],
    )
    beta = write_payload(
        tmp_path / "beta",
        "beta",
        contributions=[
            {
                "id": "alpha",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/alpha",
                "content": b'{"alpha": 1}\n',
            }
        ],
    )
    baseline = plan_reconciliation(_request(baseline_repo, (alpha, beta)))
    baseline_json = json.dumps(baseline.to_jsonable(), sort_keys=True, separators=(",", ":"))
    baseline_bytes = tuple((item.target, item.content) for item in baseline.targets)
    generator = random.Random(20260711)

    for index in range(100):
        repo = tmp_path / f"permutation-{index}"
        repo.mkdir()
        ordered = [alpha, beta]
        generator.shuffle(ordered)
        resolution = resolution_request(ordered)
        resolution_payloads = list(resolution.payloads)
        generator.shuffle(resolution_payloads)
        request = PlannerRequest(
            repo=repo,
            resolution=replace(resolution, payloads=tuple(resolution_payloads)),
            payloads=tuple(ordered),
        )

        plan = plan_reconciliation(request)

        assert (
            json.dumps(plan.to_jsonable(), sort_keys=True, separators=(",", ":")) == baseline_json
        )
        assert tuple((item.target, item.content) for item in plan.targets) == baseline_bytes

    assert baseline.proposed_content("settings.json") == b'{ "alpha": 1, "zeta": 2 }\n'


def _conflict_setup(
    tmp_path: Path,
    *,
    governing: list[str] | None = None,
    option_properties: Mapping[str, object] | None = None,
) -> tuple[Path, InstalledPayload]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "shared.toml").write_bytes(b"[tool.demo]\nvalue = 2\n")
    contribution: ContributionFixture = {
        "id": "value",
        "target": "shared.toml",
        "adapter": "toml",
        "scope": "key:/tool/demo/value",
        "content": b"[tool.demo]\nvalue = 1\n",
    }
    if governing is not None:
        contribution["governing_options"] = governing
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        contributions=[contribution],
        option_properties=option_properties,
    )
    return repo, payload


def _consumer_conflict(plan: ReconciliationPlan) -> ControlFinding:
    return next(finding for finding in plan.findings if finding.code == "CP-CONSUMER-CONFLICT")


def _missing_managed_finding(
    plan: ReconciliationPlan,
    identity: str,
) -> ControlFinding:
    return next(
        finding
        for finding in plan.findings
        if finding.code == "CP-MODIFIED-MANAGED" and finding.identity == identity
    )


def _assert_governing_options_rendered(
    finding: ControlFinding,
    expected: tuple[str, ...] | None,
) -> None:
    from project_standards.control_plane.cli import (
        _format_human_finding,  # pyright: ignore[reportPrivateUsage]  # focused renderer contract
    )

    assert finding.governing_options == expected
    [jsonable] = findings_to_jsonable((finding,))
    rendered = _format_human_finding(finding)
    if expected is None:
        assert "governing_options" not in jsonable
        assert "governing options:" not in rendered
    else:
        assert jsonable["governing_options"] == list(expected)
        expected_human = ", ".join(expected) or "none declared"
        assert f"governing options: {expected_human}" in rendered


def test_missing_active_managed_unit__reports_selected_declaration_governing_options(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        contributions=[
            {
                "id": "value",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/value",
                "content": b'{"value": 1}\n',
                "governing_options": ["/vscode/task_prefix"],
            }
        ],
        option_properties={
            "vscode": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"task_prefix": {"type": "string"}},
                "required": ["task_prefix"],
            }
        },
    )
    configs: Mapping[str, Mapping[str, JsonValue]] = {
        "demo": {"vscode": {"task_prefix": "python: "}}
    }
    initial = plan_reconciliation(_request(repo, (payload,), configs=configs))
    (repo / "settings.json").write_bytes(initial.proposed_content("settings.json"))
    lock = initial.next_lock
    lock_bytes = render_lock(lock)
    (repo / "settings.json").write_bytes(b"{}\n")

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock, configs=configs))

    finding = _missing_managed_finding(plan, "key:/value")
    assert not plan.applicable
    assert finding.severity == "error"
    assert finding.standard_id == "demo"
    assert finding.version == "1.0"
    assert finding.message == "previously managed semantic unit is missing"
    _assert_governing_options_rendered(finding, ("/vscode/task_prefix",))
    assert render_lock(plan.next_lock) == lock_bytes


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        pytest.param(None, None, id="absent-is-unknown"),
        pytest.param(((),), (), id="explicit-empty"),
        pytest.param(
            (("mode",), ("mode",)),
            ("mode",),
            id="agreeing-declarations",
        ),
        pytest.param(
            (("mode",), ("profile",)),
            None,
            id="conflicting-declarations-are-unknown",
        ),
    ],
)
def test_missing_removed_managed_unit__uses_unambiguous_inactive_declaration_metadata(
    tmp_path: Path,
    declared: tuple[tuple[str, ...], ...] | None,
    expected: tuple[str, ...] | None,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.json").write_bytes(b"{}\n")
    declarations = [None] if declared is None else declared
    payloads: list[InstalledPayload] = []
    owners: list[str] = []
    for index, governing in enumerate(declarations):
        owner = "demo" if len(declarations) == 1 else f"demo-{index}"
        owners.append(owner)
        contribution: ContributionFixture = {
            "id": f"legacy-{index}",
            "target": "settings.json",
            "adapter": "json",
            "scope": "key:/tool/demo/legacy",
            "content": b'{"tool": {"demo": {"legacy": true}}}\n',
            "when_any": [{"option": "profile", "equals": f"legacy-{index}"}],
        }
        if len(declarations) > 1:
            contribution["shared_identity"] = "demo-legacy"
        if governing is not None:
            contribution["governing_options"] = list(governing)
        payloads.append(
            write_payload(
                tmp_path / f"payload-{index}",
                owner,
                contributions=[contribution],
                option_properties={
                    "mode": {"type": "string", "default": "managed"},
                    "profile": {"type": "string", "default": "current"},
                },
            )
        )
    locked = locked_unit(
        path="settings.json",
        adapter="json",
        scope="key:/tool/demo/legacy",
        owners=owners,
        semantic_digest=digest(b"true"),
        content_digest=digest(b"true"),
        created_container=False,
    )
    if len(owners) > 1:
        locked["shared_identity"] = "demo-legacy"
    lock = previous_lock(locked)
    lock_bytes = render_lock(lock)

    plan = plan_reconciliation(_request(repo, payloads, lock=lock))

    finding = _missing_managed_finding(plan, "key:/tool/demo/legacy")
    assert not plan.applicable
    assert finding.severity == "error"
    assert finding.standard_id == owners[0]
    assert finding.version == "1.0"
    assert finding.message == "previously managed semantic unit is missing from its container"
    _assert_governing_options_rendered(finding, expected)
    assert render_lock(plan.next_lock) == lock_bytes


def test_missing_removed_managed_unit__does_not_borrow_other_owners_metadata(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.json").write_bytes(b"{}\n")
    other = write_payload(
        tmp_path / "other",
        "other",
        contributions=[
            {
                "id": "legacy",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/tool/demo/legacy",
                "content": b'{"tool": {"demo": {"legacy": true}}}\n',
                "when_any": [{"option": "profile", "equals": "legacy"}],
                "governing_options": ["profile"],
            }
        ],
        option_properties={"profile": {"type": "string", "default": "current"}},
    )
    lock = previous_lock(
        locked_unit(
            path="settings.json",
            adapter="json",
            scope="key:/tool/demo/legacy",
            owners=["demo"],
            semantic_digest=digest(b"true"),
            content_digest=digest(b"true"),
            created_container=False,
        )
    )

    plan = plan_reconciliation(_request(repo, (other,), lock=lock))

    finding = _missing_managed_finding(plan, "key:/tool/demo/legacy")
    assert finding.standard_id == "demo"
    _assert_governing_options_rendered(finding, None)


def test_missing_removed_managed_unit__does_not_borrow_other_address_metadata(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.json").write_bytes(b"{}\n")
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        contributions=[
            {
                "id": "other",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/tool/demo/other",
                "content": b'{"tool": {"demo": {"other": true}}}\n',
                "when_any": [{"option": "profile", "equals": "legacy"}],
                "governing_options": ["profile"],
            }
        ],
        option_properties={"profile": {"type": "string", "default": "current"}},
    )
    lock = previous_lock(
        locked_unit(
            path="settings.json",
            adapter="json",
            scope="key:/tool/demo/legacy",
            owners=["demo"],
            semantic_digest=digest(b"true"),
            content_digest=digest(b"true"),
            created_container=False,
        )
    )

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    finding = _missing_managed_finding(plan, "key:/tool/demo/legacy")
    _assert_governing_options_rendered(finding, None)


def test_consumer_conflict_finding_carries_expected_actual_values_and_digests(
    tmp_path: Path,
) -> None:
    repo, payload = _conflict_setup(tmp_path)

    plan = plan_reconciliation(_request(repo, (payload,)))
    finding = _consumer_conflict(plan)

    assert finding.expected == 1
    assert finding.actual == 2
    assert finding.expected_digest is not None and finding.expected_digest.startswith("sha256:")
    assert finding.actual_digest is not None and finding.actual_digest.startswith("sha256:")
    assert finding.expected_digest != finding.actual_digest
    assert finding.governing_options is None
    jsonable = next(
        item
        for item in findings_to_jsonable(plan.findings)
        if item["code"] == "CP-CONSUMER-CONFLICT"
    )
    assert jsonable["expected"] == 1
    assert jsonable["actual"] == 2
    assert "governing_options" not in jsonable


def test_consumer_conflict_finding_lists_declared_governing_options(tmp_path: Path) -> None:
    repo, payload = _conflict_setup(
        tmp_path,
        governing=["mode"],
        option_properties={"mode": {"type": "string", "default": "on"}},
    )

    plan = plan_reconciliation(_request(repo, (payload,)))
    finding = _consumer_conflict(plan)

    assert finding.governing_options == ("mode",)
    jsonable = next(
        item
        for item in findings_to_jsonable(plan.findings)
        if item["code"] == "CP-CONSUMER-CONFLICT"
    )
    assert jsonable["governing_options"] == ["mode"]


def test_consumer_conflict_finding_states_no_declared_governing_option(tmp_path: Path) -> None:
    repo, payload = _conflict_setup(tmp_path, governing=[])

    plan = plan_reconciliation(_request(repo, (payload,)))
    finding = _consumer_conflict(plan)

    assert finding.governing_options == ()
    assert "no declared package option governs this unit" in finding.hint
    jsonable = next(
        item
        for item in findings_to_jsonable(plan.findings)
        if item["code"] == "CP-CONSUMER-CONFLICT"
    )
    assert jsonable["governing_options"] == []


def test_whole_file_conflict_finding_carries_digests_without_values(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tool.txt").write_bytes(b"consumer\n")
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[{"id": "tool", "target": "tool.txt", "content": b"managed\n"}],
    )

    plan = plan_reconciliation(_request(repo, (payload,)))
    finding = _consumer_conflict(plan)

    assert finding.expected is None
    assert finding.actual is None
    assert finding.expected_digest == digest(b"managed\n")
    assert finding.actual_digest == digest(b"consumer\n")


def test_consumer_conflict_finding_preserves_json_null_values(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "settings.json").write_bytes(b'{"tool": {"demo": {"value": 2}}}\n')
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        contributions=[
            {
                "id": "value",
                "target": "settings.json",
                "adapter": "json",
                "scope": "key:/tool/demo/value",
                "content": b'{"tool": {"demo": {"value": null}}}\n',
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (payload,)))
    finding = _consumer_conflict(plan)

    assert finding.actual == 2
    jsonable = next(
        item
        for item in findings_to_jsonable(plan.findings)
        if item["code"] == "CP-CONSUMER-CONFLICT"
    )
    assert "expected" in jsonable and jsonable["expected"] is None
    assert jsonable["actual"] == 2
    assert "null_values" not in jsonable


def test_empty_managed_artifact_plans_create_over_missing_path(tmp_path: Path) -> None:
    """A managed artifact whose declared content is empty still plans CREATE (issue #77).

    `py.typed`-style markers are empty by design. Deciding CREATE by rendered
    truthiness planned them as NOOP with no after-digest, so the file was never
    created and apply failed closed (CP-VERIFY) instead of converging.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[
            {
                "id": "marker",
                "target": "py.typed",
                "content": b"",
                "policy": "managed",
            }
        ],
    )

    plan = plan_reconciliation(_request(repo, (payload,)))

    action = _action(plan, "py.typed")
    assert action.kind is ActionKind.CREATE
    assert action.after_digest is not None
    assert plan.proposed_content("py.typed") == b""
    assert [unit.path.original for unit in plan.next_lock.artifacts] == ["py.typed"]


def test_deleted_create_only_target_converges_when_policy_turns_managed(
    tmp_path: Path,
) -> None:
    """A create-only→managed flip over a deleted file plans CREATE in one cycle (issue #76).

    Classification keyed on the locked policy while absence detection keyed on
    the payload policy, so the flip planned PRESERVE with no absence record and
    the managed-declared artifact was never recreated; convergence needed a
    second apply cycle after the lock dropped the unit.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "notes.md"
    create_only = write_payload(
        tmp_path / "payload-create-only",
        "demo",
        artifacts=[
            {
                "id": "notes",
                "target": "notes.md",
                "content": b"installed\n",
                "policy": "create-only",
            }
        ],
    )
    initial = plan_reconciliation(_request(repo, (create_only,)))
    path.write_bytes(initial.proposed_content("notes.md"))
    lock = initial.next_lock
    path.unlink()
    managed = write_payload(
        tmp_path / "payload-managed",
        "demo",
        version="1.1",
        artifacts=[
            {
                "id": "notes",
                "target": "notes.md",
                "content": b"installed\n",
                "policy": "managed",
            }
        ],
    )

    flipped = plan_reconciliation(_request(repo, (managed,), lock=lock))

    assert _action(flipped, "notes.md").kind is ActionKind.CREATE
    assert flipped.proposed_content("notes.md") == b"installed\n"
    assert flipped.next_lock.create_only_absences == []
    locked = [unit for unit in flipped.next_lock.artifacts if unit.path.original == "notes.md"]
    assert len(locked) == 1
    assert locked[0].policy is ArtifactPolicy.MANAGED

    path.write_bytes(flipped.proposed_content("notes.md"))
    settled = plan_reconciliation(_request(repo, (managed,), lock=flipped.next_lock))

    # One apply converges: the republished lock is steady state, not a second
    # mutation cycle.
    assert settled.next_lock == flipped.next_lock
    assert all(
        action.kind not in {ActionKind.CREATE, ActionKind.UPDATE, ActionKind.REMOVE}
        for action in settled.actions
    )


@pytest.mark.parametrize(
    ("created_container", "expected"),
    [(False, ActionKind.PRESERVE), (True, ActionKind.REMOVE)],
)
def test_undeclared_whole_file_relinquishment_follows_created_container(
    tmp_path: Path,
    created_container: bool,
    expected: ActionKind,
) -> None:
    """Pin the owner decision recorded in docs/reference/control-plane-diagnostics.md.

    An enabled package that stops declaring a whole-file target must never
    delete a container it did not create: `created_container = false` marks
    bytes that were the consumer's before project-standards touched them
    (adoption, or a residual V4-migration record), so withdrawing the
    declaration relinquishes ownership and leaves the file. Preservation is
    silent by design, which is why the no-findings assertion is part of the
    contract rather than incidental (issue #198).
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    content = b"adopted\n"
    target = repo / "notes.md"
    target.write_bytes(content)
    target.chmod(0o644)
    # The package stays enabled and keeps declaring something else: this is the
    # un-declared-contribution route, distinct from the whole-package
    # disablement covered above, and it must reach the same classification.
    payload = write_payload(
        tmp_path / "payload",
        "demo",
        artifacts=[{"id": "tool", "target": "tools/demo.py", "content": b"demo\n"}],
    )
    lock = previous_lock(
        locked_unit(
            path="notes.md",
            adapter="whole-file",
            scope="$file",
            owners=["demo"],
            semantic_digest=digest(content),
            content_digest=digest(content),
            created_container=created_container,
        )
    )

    plan = plan_reconciliation(_request(repo, (payload,), lock=lock))

    assert plan.applicable
    assert plan.findings == ()
    assert _action(plan, "notes.md").kind is expected
    assert target.read_bytes() == content
    assert all(artifact.path.original != "notes.md" for artifact in plan.next_lock.artifacts)


def _capture_counter(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    counted = [0]
    original = snapshot_module.RepositorySnapshot.capture

    def counting(
        repo: Path,
        targets: tuple[SafeRelativePath, ...],
        *,
        retain_content: bool = True,
    ) -> snapshot_module.RepositorySnapshot:
        counted[0] += 1
        return original(repo, targets, retain_content=retain_content)

    monkeypatch.setattr(snapshot_module.RepositorySnapshot, "capture", counting)
    return counted


def _chained_planner_fixture(tmp_path: Path) -> tuple[Path, PlannerRequest]:
    """A plan whose two contributions each run one real, executable provider.

    The runner ignores the planner's own invocation and dispatches the
    executable fixture payload instead, because chaining is only observable
    across invocations that declare the identical target set — which is what
    the real reconcile path does, and what an inert stub runner cannot show.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    executable = write_provider_payload(tmp_path / "executable")
    payload = write_payload(
        tmp_path / "demo",
        "demo",
        contributions=[
            {
                "id": "first",
                "target": "first.txt",
                "adapter": "whole-file",
                "scope": "$file",
                "provider": "render-tool",
            },
            {
                "id": "second",
                "target": "second.txt",
                "adapter": "whole-file",
                "scope": "$file",
                "provider": "render-tool",
            },
        ],
        render_providers=["render-tool"],
    )

    def runner(_invocation: ProviderInvocation) -> ProviderResult:
        return invoke_provider(provider_invocation(repo, executable))

    return repo, _request(repo, (payload,), provider_runner=runner)


def test_planning_shares_one_integrity_snapshot_between_consecutive_providers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, request = _chained_planner_fixture(tmp_path)
    monkeypatch.chdir(repo)
    chained = _capture_counter(monkeypatch)

    plan = plan_reconciliation(request)

    assert plan.applicable
    # One capture for the plan's own target snapshot, then N+1 rather than 2N
    # for the two provider invocations the contributions drive.
    assert chained[0] == 4


def test_planning_without_the_chain_captures_twice_per_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, request = _chained_planner_fixture(tmp_path)
    monkeypatch.chdir(repo)
    unchained = _capture_counter(monkeypatch)

    # Removing the window is the only difference from the test above, so the
    # saving is pinned to the window itself rather than to any other change in
    # the planner.
    monkeypatch.setattr(planner_module, "provider_snapshot_chain", contextlib.nullcontext)
    plan = plan_reconciliation(request)

    assert plan.applicable
    assert unchained[0] == 5
