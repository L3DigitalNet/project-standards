"""Exercise the declared console script targets without POSIX filesystem primitives."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path
from typing import cast

import pytest

from project_standards._version import package_version

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
_SCRIPTS = cast(
    dict[str, str], tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]["scripts"]
)
_WINDOWS_LAUNCHER = """
import os
import sys
import sysconfig
from importlib.metadata import EntryPoint

if sys.platform != "win32":
    sysconfig.get_config_vars()
    sys.platform = "win32"
    for flag in ("O_CLOEXEC", "O_DIRECTORY", "O_NOFOLLOW"):
        if hasattr(os, flag):
            delattr(os, flag)
    sys.modules["fcntl"] = None

script, target, *args = sys.argv[1:]
sys.argv[:] = [script, *args]
sys.exit(EntryPoint(script, target, "console_scripts").load()())
"""


def _run_on_windows(script: str, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-c", _WINDOWS_LAUNCHER, script, _SCRIPTS[script], *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=10,
    )


@pytest.mark.parametrize("script", _SCRIPTS)
def test_console_script__windows_help_and_version__exit_zero(script: str, tmp_path: Path) -> None:
    help_result = _run_on_windows(script, tmp_path, "--help")
    assert help_result.returncode == 0, help_result.stderr
    assert f"usage: {script}" in help_result.stdout
    assert "native Windows" in help_result.stdout
    assert help_result.stderr == ""

    version = _run_on_windows(script, tmp_path, "--version")
    assert version.returncode == 0, version.stderr
    assert version.stdout.strip() == f"{script} {package_version()}"
    assert version.stderr == ""
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("script", "arguments"),
    [
        *[(script, ()) for script in _SCRIPTS],
        ("project-standards", ("standards", "list")),
        ("project-standards", ("init", "--catalog", "5", "--apply")),
    ],
)
def test_console_script__windows_operation__refuses_without_writes(
    script: str, arguments: tuple[str, ...], tmp_path: Path
) -> None:
    result = _run_on_windows(script, tmp_path, *arguments)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "native Windows" in result.stderr
    assert "Traceback" not in result.stderr
    assert not list(tmp_path.iterdir())
