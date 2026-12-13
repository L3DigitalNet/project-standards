"""Behavioral tests for the Makefile guard on the handoff validation targets.

`make handoff-validate` and `make handoff-drift-check` are read-only grants in
.agents/command-guard-allow.txt, so the Makefile refuses any invocation that
names one of them beside another goal (#223) — and that refusal must survive
command-line and environment variable assignments, which GNU make otherwise
lets replace any makefile variable (#263).

Every case runs `make -n -f <repo Makefile>` from an empty temporary
directory: `-n` keeps a regressed guard from executing the co-invoked goal,
and the empty directory keeps the Makefile's parse-time `find`/`go list` cheap
and away from the checkout.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_MAKEFILE = Path(__file__).resolve().parent.parent / "Makefile"
_CO_INVOKED_REFUSAL = "handoff targets must be invoked alone"
_GOALS_OVERRIDE_REFUSAL = "MAKECMDGOALS must not be assigned"
# The go-tools recipe's network install: its presence in dry-run output means
# the second goal would have run without `-n`.
_SECOND_GOAL_MARKER = "go install"

pytestmark = pytest.mark.skipif(shutil.which("make") is None, reason="GNU make is required")


def _make(
    *arguments: str,
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    # A parent make (or a developer shell) can leak these into the child and
    # change goal handling, so each case starts from make's own defaults.
    for name in ("MAKECMDGOALS", "MAKEFLAGS", "MFLAGS", "MAKELEVEL"):
        environment.pop(name, None)
    environment.update(env or {})
    return subprocess.run(
        ["make", "--no-print-directory", "-n", "-f", str(_MAKEFILE), *arguments],
        cwd=cwd,
        env=environment,
        capture_output=True,
        encoding="utf-8",
    )


@pytest.mark.parametrize("target", ["handoff-validate", "handoff-drift-check"])
def test_handoff_target_alone_is_admitted(tmp_path: Path, target: str) -> None:
    result = _make(target, cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "project-standards agent-handoff" in result.stdout


def test_handoff_validate_still_accepts_since(tmp_path: Path) -> None:
    result = _make("handoff-validate", "SINCE=abc1234", cwd=tmp_path)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(("handoff-validate", "go-tools"), id="validate-co-invoked"),
        pytest.param(("handoff-drift-check", "go-tools"), id="drift-check-co-invoked"),
        # Order matters for a recipe-time check: make would build go-tools
        # before ever expanding the handoff recipe.
        pytest.param(("go-tools", "handoff-validate"), id="second-goal-first"),
        # The variables the guard derives its verdict from (#263).
        pytest.param(
            ("handoff-validate", "handoff-goal-guard=", "go-tools"), id="legacy-guard-var"
        ),
        pytest.param(
            ("handoff-validate", "HANDOFF_EXTRA_GOALS=", "go-tools"), id="validate-extra-goals"
        ),
        pytest.param(
            ("handoff-drift-check", "HANDOFF_EXTRA_GOALS=", "go-tools"),
            id="drift-check-extra-goals",
        ),
        pytest.param(("handoff-validate", "HANDOFF_TARGETS=", "go-tools"), id="targets-empty"),
        pytest.param(
            ("handoff-validate", "HANDOFF_TARGETS=handoff-validate go-tools", "go-tools"),
            id="targets-widened",
        ),
    ],
)
def test_co_invoked_goal_is_refused(tmp_path: Path, arguments: tuple[str, ...]) -> None:
    result = _make(*arguments, cwd=tmp_path)

    assert result.returncode != 0
    assert _CO_INVOKED_REFUSAL in result.stderr
    assert _SECOND_GOAL_MARKER not in result.stdout


@pytest.mark.parametrize(
    ("arguments", "env"),
    [
        pytest.param(
            ("handoff-validate", "MAKECMDGOALS=handoff-validate", "go-tools"),
            None,
            id="command-line",
        ),
        pytest.param(("handoff-validate", "MAKECMDGOALS=", "go-tools"), None, id="emptied"),
        # make skips setting MAKECMDGOALS when the environment already has it.
        pytest.param(
            ("handoff-validate", "go-tools"),
            {"MAKECMDGOALS": "handoff-validate"},
            id="environment",
        ),
    ],
)
def test_overridden_goal_list_is_refused(
    tmp_path: Path,
    arguments: tuple[str, ...],
    env: dict[str, str] | None,
) -> None:
    result = _make(*arguments, cwd=tmp_path, env=env)

    assert result.returncode != 0
    assert _GOALS_OVERRIDE_REFUSAL in result.stderr
    assert _SECOND_GOAL_MARKER not in result.stdout
