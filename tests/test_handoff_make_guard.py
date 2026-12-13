"""Behavioral tests for the Makefile guard on the handoff validation targets.

`make handoff-validate` and `make handoff-drift-check` are read-only grants in
.agents/command-guard-allow.txt, so the Makefile refuses any invocation that
names one of them beside another goal (#223) — and that refusal must survive
command-line and environment variable assignments, which GNU make otherwise
lets replace any makefile variable (#263), and must hold against variable
values that run make code when expanded and against make's special
variables that add prerequisites without naming a goal.

Every case runs `make -f <repo Makefile>` from an empty temporary directory,
almost always with `-n` so a regressed guard cannot execute the co-invoked
goal; the empty directory keeps the Makefile's parse-time `find`/`go list`
cheap and away from the checkout. The SINCE cases run the recipe for real:
its first step is the SINCE check, and the next one fails on the missing
build/wheel-runtime, so nothing past validation can run there.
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
_IMMEDIATE_REFUSAL = "not an immediate assignment"
_VARIABLES_REFUSAL = ".VARIABLES was tampered with"
_COMMAND_LINE_VARIABLE_REFUSAL = "accept no command-line variable but SINCE"
_ENVIRONMENT_REFUSAL = "refuse make special variables from the environment"
_SINCE_REFUSAL = "SINCE must be a 7-40 character hex object id"
_WHEEL_RUNTIME_MISSING = "build/wheel-runtime missing"
# The go-tools recipe's network install: its presence in dry-run output means
# the second goal would have run without `-n`.
_SECOND_GOAL_MARKER = "go install"

pytestmark = pytest.mark.skipif(shutil.which("make") is None, reason="GNU make is required")


def _make(
    *arguments: str,
    cwd: Path,
    env: dict[str, str] | None = None,
    dry_run: bool = True,
) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    # A parent make (or a developer shell) can leak these into the child and
    # change goal handling, so each case starts from make's own defaults.
    for name in ("MAKECMDGOALS", "MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEFILES", "SINCE"):
        environment.pop(name, None)
    environment.update(env or {})
    mode = ["-n"] if dry_run else []
    return subprocess.run(
        ["make", "--no-print-directory", *mode, "-f", str(_MAKEFILE), *arguments],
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


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(("go-tools", "X=1"), id="recursive-variable"),
        pytest.param(("release-golden", "RELEASE=5.30.0"), id="documented-release-variable"),
    ],
)
def test_non_handoff_invocation_keeps_its_variables(
    tmp_path: Path, arguments: tuple[str, ...]
) -> None:
    result = _make(*arguments, cwd=tmp_path)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("arguments", "refusal"),
    [
        # A command-line value the Makefile expanded before the guard (the
        # guard once sat below `go-lint: $(GOLANGCI_LINT)`) could undefine the
        # goal list; the guard now runs first, so the goal is still seen.
        pytest.param(
            (
                "handoff-validate",
                "GOLANGCI_LINT=$(eval undefine MAKECMDGOALS).tools/bin/golangci-lint",
                "go-tools",
            ),
            _CO_INVOKED_REFUSAL,
            id="pre-guard-expansion",
        ),
        # Immediate assignments expand while make is still collecting goals:
        # this one drops `handoff-validate` from MAKECMDGOALS, leaving only
        # `go-tools` for the guard to see.
        pytest.param(
            ("handoff-validate", "X:=$(eval undefine MAKECMDGOALS)", "go-tools"),
            _IMMEDIATE_REFUSAL,
            id="simple-assignment-eval",
        ),
        pytest.param(
            ("handoff-validate", "X::=$(eval undefine MAKECMDGOALS)", "go-tools"),
            _IMMEDIATE_REFUSAL,
            id="posix-simple-assignment-eval",
        ),
        pytest.param(
            ("handoff-validate", "SINCE:=abc1234"),
            _IMMEDIATE_REFUSAL,
            id="since-simple-assignment",
        ),
        pytest.param(
            ("handoff-validate", "X:=$(eval undefine .VARIABLES)", "go-tools"),
            _VARIABLES_REFUSAL,
            id="variables-undefined",
        ),
    ],
)
def test_expansion_before_the_guard_is_refused(
    tmp_path: Path, arguments: tuple[str, ...], refusal: str
) -> None:
    result = _make(*arguments, cwd=tmp_path)

    assert result.returncode != 0
    assert refusal in result.stderr
    assert _SECOND_GOAL_MARKER not in result.stdout


@pytest.mark.parametrize(
    "assignment",
    [
        ".EXTRA_PREREQS=go-tools",
        "MAKEFILES=/dev/null",
        "SHELL=/bin/bash",
        ".SHELLFLAGS=-xc",
        ".DEFAULT_GOAL=go-tools",
        "MAKEFLAGS=-k",
        "X+=1",
        "X?=1",
    ],
)
@pytest.mark.parametrize("target", ["handoff-validate", "handoff-drift-check"])
def test_command_line_variable_on_handoff_target_is_refused(
    tmp_path: Path, target: str, assignment: str
) -> None:
    result = _make(target, assignment, cwd=tmp_path)

    assert result.returncode != 0
    assert _COMMAND_LINE_VARIABLE_REFUSAL in result.stderr
    assert _SECOND_GOAL_MARKER not in result.stdout


@pytest.mark.parametrize(
    "env",
    [
        pytest.param({".EXTRA_PREREQS": "go-tools"}, id="extra-prereqs"),
        pytest.param({"MAKEFILES": "/dev/null"}, id="makefiles"),
    ],
)
def test_environment_special_variable_on_handoff_target_is_refused(
    tmp_path: Path, env: dict[str, str]
) -> None:
    result = _make("handoff-validate", cwd=tmp_path, env=env)

    assert result.returncode != 0
    assert _ENVIRONMENT_REFUSAL in result.stderr
    assert _SECOND_GOAL_MARKER not in result.stdout


def test_since_carrying_make_syntax_is_refused(tmp_path: Path) -> None:
    # SINCE is exported, so make would expand this value (running `id`) while
    # building the recipe environment.
    result = _make("handoff-validate", "SINCE=$(shell id)", cwd=tmp_path)

    assert result.returncode != 0
    assert "SINCE must be a literal object id" in result.stderr


def test_injected_target_prerequisite_is_neutralised(tmp_path: Path) -> None:
    # `:::=` expands before any makefile line yet reports flavor `recursive`,
    # so the guard cannot refuse it; the `.EXTRA_PREREQS` pin on the handoff
    # targets must still keep the injected writer from being scheduled.
    result = _make(
        "handoff-validate",
        "SINCE:::=$(eval handoff-validate: .EXTRA_PREREQS:=go-tools)abc1234",
        cwd=tmp_path,
    )

    assert _SECOND_GOAL_MARKER not in result.stdout


@pytest.mark.parametrize(
    "since",
    [
        # grep matched per line, so this passed on its valid first line (C4).
        pytest.param("abc1234\nzz;id", id="embedded-newline"),
        pytest.param("abc12", id="too-short"),
        pytest.param("g" * 7, id="not-hex"),
        pytest.param("a" * 41, id="too-long"),
    ],
)
def test_malformed_since_is_refused_as_a_whole_string(tmp_path: Path, since: str) -> None:
    result = _make("handoff-validate", f"SINCE={since}", cwd=tmp_path, dry_run=False)

    assert result.returncode != 0
    assert _SINCE_REFUSAL in result.stderr
    assert _WHEEL_RUNTIME_MISSING not in result.stdout + result.stderr


def test_well_formed_since_passes_validation(tmp_path: Path) -> None:
    result = _make("handoff-validate", "SINCE=abc1234", cwd=tmp_path, dry_run=False)

    assert _SINCE_REFUSAL not in result.stderr
    assert _WHEEL_RUNTIME_MISSING in result.stdout + result.stderr
