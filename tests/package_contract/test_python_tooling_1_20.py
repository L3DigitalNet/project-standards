"""Python Tooling 1.20: the block names the check script, and the script can fix.

Issue #309: the 1.19 block listed the whole gate and both fix commands with every declared
root on each Ruff line, so 25 roots made a 5,680-byte block in every agent session. 1.20
names the script that already held those commands. Block length is proven in
`test_managed_block_budget.py`.

Two behaviors come with it. The fix used to format before it applied lint fixes, which
could leave a file failing `ruff format --check`; `--fix` formats last. And a consumer that
owns `scripts/check.py` gets the package's own copy, because the block cannot send agents
to a script the package does not control.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from project_standards.control_plane.codec import render_lock
from project_standards.control_plane.diagnostics import ActionKind
from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.executor import ApplyRequest, apply_reconciliation
from project_standards.control_plane.models import CentralLock
from project_standards.control_plane.planner import PlannerRequest, plan_reconciliation
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    AdapterKind,
    JsonObject,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)
from tests.control_plane.planner_helpers import resolution_request
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = _ROOT / "standards/python-tooling"
_PREDECESSOR = _FAMILY / "versions/1.19"
_SUCCESSOR = _FAMILY / "versions/1.20"
_PROJECTION = _ROOT / "src/project_standards/payloads/python-tooling/1.20"
_PREDECESSOR_DIGEST = "sha256:0f32019e2f1e922fdb51280768d60a73d7d1531a6a451fdcad37f69954b6bea6"
_SUCCESSOR_CHANGES = frozenset(
    {
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "payload.toml",
        "providers/python_tooling.py",
        "resources/check.py",
        "schemas/config-transform-input.schema.json",
        "schemas/config-transform-report.schema.json",
        "schemas/migration-report.schema.json",
        "schemas/provider-input.schema.json",
    }
)
_MANAGED = "scripts/check.py"
_PRIVATE = ".standards/packages/python-tooling/check.py"
_OWNED: JsonObject = {"script_ownership": "consumer-owned"}
_each_target = pytest.mark.parametrize(
    ("config", "target"), [({}, _MANAGED), (_OWNED, _PRIVATE)], ids=["managed", "consumer-owned"]
)


def _payload(root: Path = _SUCCESSOR) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _render(adapter: AdapterKind, target: str, scope: str, config: JsonObject) -> str:
    payload = _payload()
    result = invoke_provider(
        ProviderInvocation(
            repo=_SUCCESSOR,
            payload=payload,
            standard_id="python-tooling",
            version=payload.manifest.payload.version,
            provider_id="render-semantic",
            operation=ProviderOperation.RENDER,
            effective_config=load_option_schema(_SUCCESSOR, payload.manifest).resolve_options(
                config
            ),
            snapshots={
                "planned_contribution": {
                    "id": "test-unit",
                    "target": target,
                    "adapter": adapter.value,
                    "scope": scope,
                }
            },
        )
    )
    assert result.content is not None
    return result.content.decode("utf-8")


def _script(config: JsonObject, target: str) -> str:
    return _render(AdapterKind.WHOLE_FILE, target, "$file", config)


def _block(config: JsonObject) -> str:
    return _render(AdapterKind.MARKDOWN_BLOCK, "AGENTS.md", "block:python-tooling", config)


def _task(label: str, config: JsonObject) -> str:
    rendered = _render(
        AdapterKind.JSONC, ".vscode/tasks.json", f"keyed-set:/tasks#label={label}", config
    )
    return cast("str", json.loads(rendered)["tasks"][0]["command"])


def _commands(script: str, name: str) -> tuple[tuple[str, ...], ...]:
    for node in ast.parse(script).body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            return cast("tuple[tuple[str, ...], ...]", ast.literal_eval(node.value))
    raise AssertionError(f"the rendered script declares no {name}")


class _Consumer:
    """A project with the rendered script and a `uv` that runs this environment's tools."""

    def __init__(self, tmp_path: Path, config: JsonObject, target: str) -> None:
        self.root = tmp_path / "consumer"
        self.script = self.root / target
        self._bin = tmp_path / "bin"
        self._bin.mkdir()
        stub = self._bin / "uv"
        tools = Path(sys.executable).parent
        # `uv run TOOL ARGS` becomes this environment's own TOOL, unless `FAIL` holds a
        # shell command for that TOOL and its first argument.
        stub.write_text(
            "#!/bin/sh\nshift\ntool=$1\nshift\n"
            'case "$FAIL" in "$tool $1:"*) eval "${FAIL#*:}" ;; esac\n'
            f'exec "{tools}/$tool" "$@"\n',
            encoding="utf-8",
        )
        stub.chmod(0o755)
        self.write(target, _script(config, target))
        self.write("pyproject.toml", '[tool.ruff.lint]\nselect = ["E", "F", "I", "SIM"]\n')
        self.write("tests/test_nothing.py", "")

    def write(self, relative: str, content: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def run(
        self, *arguments: str, cwd: str = ".", fail: str = ""
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            **os.environ,
            "PATH": f"{self._bin}{os.pathsep}{os.environ['PATH']}",
            "FAIL": fail,
        }
        return subprocess.run(
            [sys.executable, str(self.script), *arguments],
            cwd=self.root / cwd,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )

    def ruff(self, *arguments: str) -> int:
        return subprocess.run(
            [str(Path(sys.executable).parent / "ruff"), *arguments, "src", "tests"],
            cwd=self.root,
            capture_output=True,
            check=False,
        ).returncode


# One column over the limit, so the formatter splits the call. The lint fix then drops the
# needless `f` prefix, the call fits on one line again, and the formatter wants it joined.
_JOINS_AFTER_LINT_FIX = f"""print(f"{"a" * 79}")\n"""


def test_python_tooling_1_20__fix__formats_what_the_lint_fix_changed(tmp_path: Path) -> None:
    consumer = _Consumer(tmp_path, {}, _MANAGED)
    source = consumer.write("src/module.py", _JOINS_AFTER_LINT_FIX)
    # Control: the order 1.19 rendered leaves this file failing the gate's first command.
    consumer.ruff("format")
    consumer.ruff("check", "--fix")
    assert consumer.ruff("format", "--check") == 1
    source.write_text(_JOINS_AFTER_LINT_FIX, encoding="utf-8")

    result = consumer.run("--fix")

    assert result.returncode == 0, result.stdout + result.stderr
    assert consumer.ruff("format", "--check") == 0
    assert "The gate has not run" in result.stdout


@_each_target
@pytest.mark.parametrize("cwd", [".", "tests"])
def test_python_tooling_1_20__fix__still_formats_when_findings_remain(
    tmp_path: Path, config: JsonObject, target: str, cwd: str
) -> None:
    consumer = _Consumer(tmp_path, config, target)
    source = consumer.write("src/module.py", "import os\nx = {  'a':1 }\nprint(undefined_name)\n")

    result = consumer.run("--fix", cwd=cwd)

    assert result.returncode == 1
    assert "undefined_name" in result.stdout
    assert "by hand" in result.stdout
    assert source.read_text(encoding="utf-8").startswith('x = {"a": 1}\n')
    assert consumer.ruff("format", "--check") == 0


@_each_target
@pytest.mark.parametrize(
    ("fail", "expected"),
    [("ruff format:exit 2", 2), ("ruff check:exit 2", 2), ("ruff format:kill -1 $$", 256 - 1)],
)
def test_python_tooling_1_20__fix__an_unfinished_command_outranks_findings(
    tmp_path: Path, config: JsonObject, target: str, fail: str, expected: int
) -> None:
    consumer = _Consumer(tmp_path, config, target)
    consumer.write("src/module.py", "print(undefined_name)\n")

    result = consumer.run("--fix", fail=fail)

    assert result.returncode == expected
    assert "did not finish" in result.stdout
    assert "by hand" not in result.stdout


@pytest.mark.parametrize("count", [1, 25])
def test_python_tooling_1_20__declared_roots__change_the_script_and_not_the_block(
    count: int,
) -> None:
    roots = [f"service-{index}/src" for index in range(count)]
    config = cast(
        "JsonObject",
        {
            "source_layout": "explicit",
            "additional_source_roots": roots,
            "pytest": {"test_paths": roots[:1]},
        },
    )

    lint_fix, _format = _commands(_script(config, _MANAGED), "FIX_COMMANDS")

    assert lint_fix == ("uv", "run", "ruff", "check", "--fix", *roots)
    assert _block(config) == _block({})


def test_python_tooling_1_20__printed_command__keeps_its_arguments_when_copied(
    capsys: pytest.CaptureFixture[str],
) -> None:
    namespace: dict[str, object] = {"__file__": _MANAGED}
    exec(compile(_script({}, _MANAGED), _MANAGED, "exec"), namespace)

    cast("Callable[[tuple[str, ...]], int]", namespace["run_command"])(
        ("true", "-m", "not performance")
    )

    assert capsys.readouterr().out == "\n$ true -m 'not performance'\n"


def test_python_tooling_1_20__fix__lints_before_it_formats() -> None:
    """The 1.19 order is the defect; the rendered order is what every consumer gets."""
    config: JsonObject = {"pytest": {"test_paths": ["tests", "extra/tests"]}}
    script = _script(config, _MANAGED)
    targets = ("src", "tests", "extra/tests")

    assert _commands(script, "FIX_COMMANDS") == (
        ("uv", "run", "ruff", "check", "--fix", *targets),
        ("uv", "run", "ruff", "format", *targets),
    )


@_each_target
def test_python_tooling_1_20__gate__runs_from_the_repository_root(
    tmp_path: Path, config: JsonObject, target: str
) -> None:
    consumer = _Consumer(tmp_path, config, target)
    consumer.write("src/module.py", "x = {  'a':1 }\n")

    results = [consumer.run(cwd=cwd) for cwd in (".", "tests")]

    assert [result.returncode for result in results] == [1, 1]
    assert results[0].stdout == results[1].stdout
    # The gate stops at its first failing command.
    assert results[0].stdout.count("$ uv run") == 1


@_each_target
@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["--help"], 0),
        (["--fix", "--help"], 0),
        (["--typo", "--help"], 2),
        (["--fix", "extra"], 2),
        (["--", "--fix"], 2),
    ],
)
def test_python_tooling_1_20__arguments__are_resolved_before_any_command(
    tmp_path: Path, config: JsonObject, target: str, arguments: list[str], expected: int
) -> None:
    consumer = _Consumer(tmp_path, config, target)

    result = consumer.run(*arguments)

    assert result.returncode == expected
    assert f"usage: {target} [-h] [--fix]" in result.stdout + result.stderr
    assert "$ uv run" not in result.stdout


@_each_target
def test_python_tooling_1_20__block_and_fix_task__name_the_package_script(
    config: JsonObject, target: str
) -> None:
    command = f"uv run python {target}"
    block = _block(config)

    assert f"`{command}`" in block
    assert "`--fix`" in block
    assert _task("fix", config) == f"{command} --fix"


def test_python_tooling_1_20__fix_opt_out__drops_only_the_mention() -> None:
    options: JsonObject = {"agent_instructions": {"include_fix_commands": False}}

    assert "--fix" not in _block(options)
    assert _script(options, _MANAGED) == _script({}, _MANAGED)


def test_python_tooling_1_20__consumer_owned_script__runs_the_same_gate() -> None:
    managed, private = _script({}, _MANAGED), _script(_OWNED, _PRIVATE)

    for name in ("COMMANDS", "FIX_COMMANDS"):
        assert _commands(managed, name) == _commands(private, name)
    # The `check` task still belongs to the consumer's own script.
    assert _task("check", _OWNED) == f"uv run python {_MANAGED}"


@_each_target
@pytest.mark.parametrize("line_length", [79, 100, 120])
def test_python_tooling_1_20__script__passes_its_own_gate_at_every_line_length(
    tmp_path: Path, config: JsonObject, target: str, line_length: int
) -> None:
    ruff: JsonObject = {"line_length": line_length, "enforce_line_length": True}
    script = tmp_path / "check.py"
    script.write_text(_script({**config, "ruff": ruff}, target), encoding="utf-8")
    executable = str(Path(sys.executable).parent / "ruff")

    def ruff_status(*arguments: str) -> int:
        return subprocess.run(
            [executable, *arguments, "--isolated", f"--line-length={line_length}", str(script)],
            capture_output=True,
            check=False,
        ).returncode

    assert ruff_status("format", "--check") == 0
    assert ruff_status("check", "--select=E,F,I,B,UP,SIM,C4,PIE,PTH,RET,RUF") == 0


def _request(
    repo: Path, version: Path, config: JsonObject, lock: CentralLock | None = None
) -> PlannerRequest:
    payloads = (_payload(version),)
    return PlannerRequest(
        repo,
        resolution_request(
            payloads,
            configs={"python-tooling": config},
            previous_lock=lock,
            selected_versions={"python-tooling": version.name},
        ),
        payloads,
    )


def _apply(repo: Path, request: PlannerRequest) -> CentralLock:
    plan = plan_reconciliation(request)
    assert plan.applicable, plan.findings
    result = apply_reconciliation(ApplyRequest(request, plan))
    assert result.success, result.error_code
    assert result.verification_findings == ()
    return plan.next_lock


@pytest.fixture
def adopted(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".standards").mkdir(parents=True)
    for root in ("src", "tests"):
        (repo / root).mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    return repo


def test_python_tooling_1_20__owned_script__keeps_a_package_copy_only_while_owned(
    adopted: Path,
) -> None:
    """Upgrade an owned script from 1.19, then hand the path back to the package.

    One test walks both steps because each reconcile renders every unit of the package.
    """
    own = adopted / _MANAGED
    own.parent.mkdir()
    own.write_text("raise SystemExit(0)\n", encoding="utf-8")
    first = _request(adopted, _PREDECESSOR, _OWNED)
    (adopted / ".standards/lock.toml").write_bytes(render_lock(first.resolution.previous_lock))
    lock = _apply(adopted, first)
    assert not (adopted / _PRIVATE).exists()

    lock = _apply(adopted, _request(adopted, _SUCCESSOR, _OWNED, lock))

    assert own.read_text(encoding="utf-8") == "raise SystemExit(0)\n"
    assert (adopted / _PRIVATE).read_text(encoding="utf-8") == _script(_OWNED, _PRIVATE)
    assert _PRIVATE in (adopted / "AGENTS.md").read_text(encoding="utf-8")

    own.unlink()
    lock = _apply(adopted, _request(adopted, _SUCCESSOR, {}, lock))

    assert not (adopted / _PRIVATE).exists()
    assert own.read_text(encoding="utf-8") == _script({}, _MANAGED)
    recheck = plan_reconciliation(_request(adopted, _SUCCESSOR, {}, lock))
    assert {unit.kind for unit in recheck.units} == {ActionKind.NOOP}


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def test_python_tooling_1_20__successor__changes_only_the_declared_surfaces() -> None:
    before, after = _files(_PREDECESSOR), _files(_SUCCESSOR)

    assert _payload(_PREDECESSOR).integrity.aggregate_digest.value == _PREDECESSOR_DIGEST
    assert after.keys() == before.keys()
    assert {
        relative
        for relative in before
        if after[relative].read_bytes() != before[relative].read_bytes()
    } == _SUCCESSOR_CHANGES
    assert (_SUCCESSOR / "resources/check.py").read_text(encoding="utf-8") == _script({}, _MANAGED)


def test_python_tooling_1_20__manifest__adds_one_unit_and_no_edge() -> None:
    before, after = _payload(_PREDECESSOR).manifest, _payload().manifest

    assert {item.id for item in after.contributions} - {
        item.id for item in before.contributions
    } == {"package-check-script"}
    assert {item.from_endpoint.value for item in after.migrations} == {
        item.from_endpoint.value for item in before.migrations
    }
    assert {item.to_endpoint.value for item in after.migrations} == {"package:1.20"}


def test_python_tooling_1_20__index_catalog_and_projection__name_one_payload() -> None:
    aggregate = _payload().integrity.aggregate_digest.value
    index = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    rows = {
        item["version"]: item
        for item in cast("list[dict[str, str]]", catalog["packages"])
        if item["id"] == "python-tooling"
    }

    assert {item["version"]: item["digest"] for item in index["versions"]}["1.20"] == aggregate
    assert rows["1.20"]["digest"] == aggregate
    assert rows["1.20"]["role"] == "default"
    assert rows["1.19"]["role"] == "retained"
    projected = {
        path.relative_to(_PROJECTION).as_posix()
        for path in payload_tree(_PROJECTION)
        if path.is_symlink()
    }
    assert projected == _files(_SUCCESSOR).keys()
