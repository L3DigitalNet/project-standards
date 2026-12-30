"""Run the selected Python verification gate and stop at the first failure."""

import shlex
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

PROGRAM = "scripts/check.py"
ROOT = Path(__file__).resolve().parents[1]

USAGE = f"""usage: {PROGRAM} [-h] [--fix]

Run the verification gate commands in order and stop at the first failure.

options:
  -h, --help  show this message and exit
  --fix       apply the Ruff fixes and formatting instead of running the gate
"""

COMMANDS: tuple[tuple[str, ...], ...] = (
    (
        "uv",
        "run",
        "ruff",
        "format",
        "--check",
        "src",
        "tests",
    ),
    (
        "uv",
        "run",
        "ruff",
        "check",
        "src",
        "tests",
    ),
    (
        "uv",
        "run",
        "basedpyright",
    ),
    (
        "uv",
        "run",
        "coverage",
        "run",
        "-m",
        "pytest",
        "-m",
        "not performance",
    ),
    (
        "uv",
        "run",
        "coverage",
        "report",
    ),
    (
        "uv",
        "run",
        "pip-audit",
    ),
)

FIX_COMMANDS: tuple[tuple[str, ...], ...] = (
    (
        "uv",
        "run",
        "ruff",
        "check",
        "--fix",
        "src",
        "tests",
    ),
    (
        "uv",
        "run",
        "ruff",
        "format",
        "src",
        "tests",
    ),
)


def run_command(command: Sequence[str]) -> int:
    """Run one command from the repository root and preserve its exit code."""
    print(f"\n$ {shlex.join(command)}", flush=True)
    return subprocess.run(command, check=False, cwd=ROOT).returncode


def fix() -> int:
    """Apply every Ruff fix, then report the worst failure.

    Both commands always run: findings Ruff cannot fix make the first one
    exit 1, and the files it did change still need formatting. Any other
    failure means a command did not finish, so it outranks findings.
    """
    return_codes = [run_command(command) for command in FIX_COMMANDS]
    failure = max(return_codes, key=lambda code: (code not in {0, 1}, code))
    if failure == 1:
        print("\nRuff could not fix everything. Fix the rest by hand.")
    elif failure:
        print("\nRuff did not finish. Read its error above.")
    print("\nThe gate has not run. Run this script again without --fix.")
    return failure


def main(argv: Sequence[str]) -> int:
    """Resolve arguments first, then stop at the first gate failure.

    Only `-h`/`--help` and `--fix` are accepted, and an unrecognized argument
    outranks them: `check.py --typo --help` must fail rather than print usage
    and exit 0, or a mistyped CI invocation silently skips the whole gate. A
    `--` ends option parsing, so it and everything after it are positionals
    this script never accepts. No gate command runs on any of these paths.
    """
    arguments = list(argv)
    separator = arguments.index("--") if "--" in arguments else len(arguments)
    unrecognized = next(
        (
            argument
            for index, argument in enumerate(arguments)
            if index >= separator or argument not in {"-h", "--help", "--fix"}
        ),
        None,
    )
    if unrecognized is not None:
        # Pre-split with a magic trailing comma: `ruff.line_length` accepts
        # values down to 79, and this call is wider than that when joined.
        # Issue #115's original 1.10 report had no per-root argv at all, so a
        # low line_length was the only way this script could fail its own
        # formatter stage.
        print(
            f"{PROGRAM}: error: unrecognized argument: {unrecognized}",
            file=sys.stderr,
        )
        print(USAGE, end="", file=sys.stderr)
        return 2
    if "-h" in arguments or "--help" in arguments:
        print(USAGE, end="")
        return 0
    if arguments:
        return fix()
    for command in COMMANDS:
        if return_code := run_command(command):
            return return_code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
