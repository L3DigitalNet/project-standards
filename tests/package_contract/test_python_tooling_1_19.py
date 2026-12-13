"""Pin the Python Tooling 1.19 gate-selection fix and its adoption-guide correction.

Issue #274 is the behavioral half. Through 1.18 the rendered `check.yml` ran
`pytest -m 'not performance'` while the managed `addopts` carried
`--strict-markers` and the default `pytest.markers` was empty, so nothing
registered `performance` and every default adoption failed its first CI run with
pytest exit 4. The local gate could not see it, because `scripts/check.py`, the
VS Code `check` task, and the agent-instructions command list all ran plain
`pytest`. 1.19 registers the marker whenever the managed selection names it and
renders that one selection into every form of the gate.

The regression rows execute a real pytest against the rendered
`[tool.pytest.ini_options]` keys with the selection taken from the rendered
`scripts/check.py`, so they observe the exit code a consumer would see rather
than a string in the provider. 1.18 is the negative control: its bytes are
frozen, so the same harness must still exit 4 there or the harness proves nothing.

Issue #277 is documentation-only: the 1.19 guide stops saying an empty test-root
placeholder yields a passing gate. Its assertions are narrow on purpose and pin
only the facts the 1.18 guide got wrong.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from importlib import metadata
from itertools import pairwise
from pathlib import Path
from typing import cast

import pytest

from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.planner import PlannerRequest, plan_reconciliation
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    AdapterKind,
    JsonObject,
    JsonValue,
    ProviderEffect,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)
from tests.control_plane.planner_helpers import resolution_request
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = _ROOT / "standards/python-tooling"
_V118 = _FAMILY / "versions/1.18"
_V119 = _FAMILY / "versions/1.19"
_PROJECTION_119 = _ROOT / "src/project_standards/payloads/python-tooling/1.19"

_SELECTION = ("-m", "not performance")
_PYTEST_KEYS = ("minversion", "testpaths", "addopts", "markers")


_V118_AGGREGATE = "sha256:3b29467ece58b56839d99c6392a00b5b2d16a7331f95198de07154f1ea083efd"

# The predecessor is advertised and therefore immutable: a byte change anywhere in
# it is a released-payload mutation, not a diff to review.
_V118_FILES = {
    "README.md": "623e80cf9fe9e946a78a76a52e77f0a5acf255715783b658c103b0706ddbfe9f",
    "adopt.md": "00376a3a132379f9a50d81a1bc982419be0bc44267a2fbea5134ba73f932f528",
    "agent-summary.md": "c10fd55caa4141c64227ca39e631536612d329edcf3543a1734ed1b4577f8a58",
    "build-backend.md": "d0d2120f49df6ad6475d807a087933ad0d66b2b796c31ddb690e36874d53d089",
    "config.schema.json": "aea8a435c489fa0c1297032c2cbbd481d236002a9a6a94e5e14d06aeaa78470e",
    "payload.toml": "f3618ed5ac336b5e2e9bf8fee814b3f47ad3e3e9eb52c331529d25c6cd89c562",
    "providers/python_tooling.py": (
        "2dfca01dd7fff83ce55d31d33bd115cb73a99f46fda61df1ec6fa66d9336b43a"
    ),
    "resources/check.py": "04930fcc2fc4f9f82af40591a1ea68e8a791c9bc0c8732749439b34afe04091a",
    "resources/check.yml": "63c4c3ca416c09767f2bbe5638ed87fbdd59c784856056562daf9425d161d916",
    "resources/python-version": (
        "a876e0b10411037a012498b9fe18d9bc1df32ed8b722a13564dc944ddcfd9135"
    ),
    "schemas/config-transform-input.schema.json": (
        "8ae77df5f677d682a2e28144f312e9e32af7dd3dc60fa01582f1bf1187799200"
    ),
    "schemas/config-transform-report.schema.json": (
        "1d9175fbd7b119e494a933d182d6c3c1d505785de171d31921692e3803f6c402"
    ),
    "schemas/content.schema.json": (
        "760d819048c1f2a153e72227c940f36eed96deb5e2336e802f34caa37ccf14b3"
    ),
    "schemas/findings.schema.json": (
        "c838f02865d72e8d2aa4d6640e1fb50d03187122571752d1c75970f93ffb1066"
    ),
    "schemas/migration-report.schema.json": (
        "266f43c5816fb525713bf3314e95f1f9236293ac848d97da797fc90d35ccc116"
    ),
    "schemas/provider-input.schema.json": (
        "fb682dacfc07ae5edd73830419f2e8179341ae78e0d966cee8220062b470858e"
    ),
}

# Option shapes that move a knob some gate form reads: parallel coverage changes
# the coverage command sequence, the performance lane adds a CI-only step, and
# the checker choice changes the step before pytest.
_GATE_SHAPES: tuple[JsonObject, ...] = (
    {},
    {"coverage": {"parallel": True, "patch": ["subprocess"]}},
    {"ci": {"enabled": True, "performance": True}},
    {"ci": {"enabled": False}},
    {"type_checker": {"name": "pyright", "mode": "basic"}},
    {"source_layout": "explicit", "additional_source_roots": ["tools"]},
    {"vscode": {"task_prefix": "python: "}},
)

# The reported consumer shape (issue #274): ordinary tests only, no marker in
# sight. Strictness reaches pytest solely through the rendered `addopts`, so the
# reported exit 4 comes from the `-m` expression alone.
_ORDINARY_TESTS = """\
def test_ordinary() -> None:
    assert True
"""

# One ordinary test plus one the default gate must deselect. The marked test fails
# on purpose, so a selection that stopped deselecting it turns the gate red.
_MIXED_TESTS = """\
import pytest


def test_ordinary() -> None:
    assert True


@pytest.mark.performance
def test_slow_path() -> None:
    raise AssertionError("the default gate must deselect performance tests")
"""

# Every test performance-marked: the main gate deselects all of them.
_PERFORMANCE_ONLY_TESTS = """\
import pytest


@pytest.mark.performance
def test_slow_path() -> None:
    assert True
"""


def _pytest_release() -> tuple[int, int]:
    major, minor = metadata.version("pytest").split(".")[:2]
    return int(major), int(minor)


# pytest 9.0.3, the version this repository locks, cannot reproduce the reported
# failure: it predates the `-m` expression check that raised exit 4 under pytest
# 9.2 in the issue, and it also drops an `--strict-markers` that arrives through
# `addopts` (the flag is applied only from the real command line). Both were
# confirmed against the installed source and by probe. The reproduction therefore
# runs only where pytest can observe the defect; the version-independent
# `every_selected_marker__is_registered` row carries the always-on control.
_REPRODUCES_274 = _pytest_release() >= (9, 2)


def _payload(root: Path) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _options(root: Path, configured: JsonObject | None = None) -> JsonObject:
    payload = _payload(root)
    return load_option_schema(root, payload.manifest).resolve_options(configured or {})


def _render(root: Path, adapter: AdapterKind, target: str, scope: str, config: JsonObject) -> str:
    payload = _payload(root)
    result = invoke_provider(
        ProviderInvocation(
            repo=root,
            payload=payload,
            standard_id="python-tooling",
            version=payload.manifest.payload.version,
            provider_id="render-semantic",
            operation=ProviderOperation.RENDER,
            effective_config=config,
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
    assert result.effect is ProviderEffect.CONTENT
    assert result.content is not None
    return result.content.decode("utf-8")


def _pytest_ini(root: Path, config: JsonObject) -> dict[str, object]:
    """Compose the package-owned `[tool.pytest.ini_options]` keys as reconcile would."""
    ini: dict[str, object] = {}
    for key in _PYTEST_KEYS:
        fragment = _render(
            root,
            AdapterKind.TOML,
            "pyproject.toml",
            f"key:/tool/pytest/ini_options/{key}",
            config,
        )
        ini.update(tomllib.loads(fragment)["tool"]["pytest"]["ini_options"])
    return ini


def _pytest_tail(command: Sequence[str]) -> tuple[str, ...]:
    """Return the arguments a gate command passes to pytest itself."""
    return tuple(command[list(command).index("pytest") + 1 :])


def _is_main_pytest_run(command: Sequence[str]) -> bool:
    """Select the coverage-wrapped pytest run, never the opt-in performance lane."""
    return "coverage" in command and "pytest" in command


def _script_commands(root: Path, config: JsonObject) -> tuple[tuple[str, ...], ...]:
    script = _render(root, AdapterKind.WHOLE_FILE, "scripts/check.py", "$file", config)
    # Read the literal with `ast` rather than executing the rendered module: the
    # COMMANDS tuple is plain data, and this keeps the row free of import effects.
    for node in ast.parse(script).body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "COMMANDS"
            and node.value is not None
        ):
            return cast("tuple[tuple[str, ...], ...]", ast.literal_eval(node.value))
    raise AssertionError("the rendered check.py declares no COMMANDS tuple")


def _script_selection(root: Path, config: JsonObject) -> tuple[str, ...]:
    (run,) = [command for command in _script_commands(root, config) if _is_main_pytest_run(command)]
    return _pytest_tail(run)


def _workflow_commands(root: Path, config: JsonObject) -> list[list[str]]:
    workflow = _render(root, AdapterKind.WHOLE_FILE, ".github/workflows/check.yml", "$file", config)
    return [
        shlex.split(line.removeprefix("        run: "))
        for line in workflow.splitlines()
        if line.startswith("        run: uv run ")
    ]


def _workflow_selection(root: Path, config: JsonObject) -> tuple[str, ...]:
    (run,) = [
        command for command in _workflow_commands(root, config) if _is_main_pytest_run(command)
    ]
    return _pytest_tail(run)


def _instructions_selection(root: Path, config: JsonObject) -> tuple[str, ...]:
    block = _render(root, AdapterKind.MARKDOWN_BLOCK, "AGENTS.md", "block:python-tooling", config)
    gate = block.split("```bash\n", 1)[1].split("```", 1)[0]
    (run,) = [
        shlex.split(line) for line in gate.splitlines() if _is_main_pytest_run(shlex.split(line))
    ]
    return _pytest_tail(run)


def _task_selection(root: Path, config: JsonObject) -> tuple[str, ...]:
    prefix = cast("dict[str, str]", config["vscode"])["task_prefix"]
    rendered = _render(
        root,
        AdapterKind.JSONC,
        ".vscode/tasks.json",
        f"keyed-set:/tasks#label={prefix}check",
        config,
    )
    command = cast("str", json.loads(rendered)["tasks"][0]["command"])
    (run,) = [
        shlex.split(part)
        for part in command.split(" && ")
        if _is_main_pytest_run(shlex.split(part))
    ]
    return _pytest_tail(run)


def _expression_names(expression: str) -> set[str]:
    """Return the marker names a `-m` expression references, as pytest resolves them."""
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expression)) - {"not", "and", "or"}


def _unregistered_selection_names(root: Path, config: JsonObject) -> set[str]:
    """Return every name a rendered gate selects on that the rendered `markers` omit.

    This is the check pytest 9.2 applies to a `-m` expression under
    `--strict-markers`, restated against the rendered bytes so it holds whatever
    pytest this repository happens to lock (see `_run_consumer_gate`).
    """
    registered = {
        line.split(":")[0].split("(")[0].strip()
        for line in cast("list[str]", _pytest_ini(root, config)["markers"])
    }
    commands = [
        *_workflow_commands(root, config),
        *(list(command) for command in _script_commands(root, config)),
    ]
    selected = {
        name
        for command in commands
        for flag, expression in pairwise(command)
        if flag == "-m" and expression != "pytest"
        for name in _expression_names(expression)
    }
    return selected - registered


def _run_consumer_gate(
    tmp_path: Path, ini: dict[str, object], selection: Sequence[str], tests: str
) -> subprocess.CompletedProcess[str]:
    """Run pytest the way the rendered gate does, inside a throwaway consumer.

    Nothing is added on the command line beyond the rendered selection, so every
    strictness setting comes from the rendered `[tool.pytest.ini_options]` keys.
    """
    repo = tmp_path / "consumer"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests/test_consumer.py").write_text(tests, encoding="utf-8")
    body = "".join(f"{key} = {json.dumps(value)}\n" for key, value in ini.items())
    (repo / "pyproject.toml").write_text(f"[tool.pytest.ini_options]\n{body}", encoding="utf-8")
    # Strip inherited pytest and coverage steering: this suite's own runner may
    # export PYTEST_ADDOPTS or a coverage process-start file, and either would
    # make the child observe this repository's configuration, not the consumer's.
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PYTEST_", "COVERAGE_"))
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *selection],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def test_python_tooling_1_19__default_adoption__passes_the_rendered_gate(tmp_path: Path) -> None:
    """Issue #274: the documented fresh-adoption defaults pass the rendered gate."""
    config = _options(_V119)
    assert cast("JsonObject", config["ci"])["performance"] is False
    assert cast("JsonObject", config["pytest"])["markers"] == []
    ini = _pytest_ini(_V119, config)
    assert "--strict-markers" in cast("list[str]", ini["addopts"])
    selection = _script_selection(_V119, config)

    ordinary = _run_consumer_gate(tmp_path / "ordinary", ini, selection, _ORDINARY_TESTS)
    assert ordinary.returncode == pytest.ExitCode.OK, ordinary.stdout + ordinary.stderr
    assert "1 passed" in ordinary.stdout

    mixed = _run_consumer_gate(tmp_path / "mixed", ini, selection, _MIXED_TESTS)
    assert mixed.returncode == pytest.ExitCode.OK, mixed.stdout + mixed.stderr
    assert "1 passed, 1 deselected" in mixed.stdout


def test_python_tooling_1_19__performance_only_suite__exits_5(tmp_path: Path) -> None:
    """The documented upgrade consequence: an all-deselected main gate collects nothing.

    pytest reports a run whose every item was deselected as NO_TESTS_COLLECTED, so
    a suite with only performance-marked tests fails the main gate with exit 5 and
    those tests run only in the opt-in CI lane or an explicit `-m performance`.
    """
    config = _options(_V119)

    result = _run_consumer_gate(
        tmp_path,
        _pytest_ini(_V119, config),
        _script_selection(_V119, config),
        _PERFORMANCE_ONLY_TESTS,
    )

    assert result.returncode == pytest.ExitCode.NO_TESTS_COLLECTED, result.stdout + result.stderr
    assert "1 deselected" in result.stdout


@pytest.mark.skipif(
    not _REPRODUCES_274,
    reason="installed pytest predates the `-m` expression check (needs 9.2+); see _REPRODUCES_274",
)
def test_python_tooling_1_19__reported_consumer_shape__fails_on_1_18_and_passes_on_1_19(
    tmp_path: Path,
) -> None:
    """Issue #274 exactly as reported: ordinary tests, strictness from `addopts` only.

    1.18's local script passed no `-m`, so its CI selection is the one taken for
    the predecessor; for 1.19 the selection comes from the rendered local script,
    which the gate-form row pins equal to CI.
    """
    v118 = _options(_V118)
    before = _run_consumer_gate(
        tmp_path / "1.18",
        _pytest_ini(_V118, v118),
        _workflow_selection(_V118, v118),
        _ORDINARY_TESTS,
    )
    assert before.returncode == pytest.ExitCode.USAGE_ERROR, before.stdout + before.stderr
    assert "Unknown marker(s) in '-m' expression: performance" in before.stdout + before.stderr

    v119 = _options(_V119)
    after = _run_consumer_gate(
        tmp_path / "1.19",
        _pytest_ini(_V119, v119),
        _script_selection(_V119, v119),
        _ORDINARY_TESTS,
    )
    assert after.returncode == pytest.ExitCode.OK, after.stdout + after.stderr


def test_python_tooling_1_19__every_selected_marker__is_registered() -> None:
    """Version-independent form of the #274 check, across gate shapes and marker lists."""
    marker_shapes: tuple[JsonObject, ...] = (
        {"pytest": {"markers": ["slow: long-running"]}},
        {"pytest": {"markers": ["performance: consumer-described"]}},
    )
    for shape in (*_GATE_SHAPES, *marker_shapes):
        assert _unregistered_selection_names(_V119, _options(_V119, shape)) == set(), shape
    # CONTROL: the predecessor's default render selects a name it never registers.
    assert _unregistered_selection_names(_V118, _options(_V118)) == {"performance"}


def test_python_tooling_1_19__consumer_performance_marker__is_kept_and_not_duplicated(
    tmp_path: Path,
) -> None:
    """The 1.18 workaround and the `name(args):` form both register the name exactly once."""
    for index, declared in enumerate(
        (
            ["performance: slow end-to-end timings"],
            ["slow: long-running", "performance(budget): timed against a budget"],
        )
    ):
        config = _options(_V119, {"pytest": {"markers": list[JsonValue](declared)}})
        ini = _pytest_ini(_V119, config)

        # Verbatim and in the consumer's order: the description survives and no
        # package line is appended beside it.
        assert ini["markers"] == declared

        result = _run_consumer_gate(
            tmp_path / str(index), ini, _script_selection(_V119, config), _MIXED_TESTS
        )
        assert result.returncode == pytest.ExitCode.OK, result.stdout + result.stderr


def test_python_tooling_1_19__other_consumer_markers__gain_the_package_marker_last() -> None:
    """A name that merely contains `performance` is not a declaration of it."""
    declared = ["slow: long-running", "performance_budget: not the deselected marker"]
    config = _options(_V119, {"pytest": {"markers": list[JsonValue](declared)}})

    markers = cast("list[str]", _pytest_ini(_V119, config)["markers"])

    assert markers[:-1] == declared
    assert markers[-1].split(":")[0] == "performance"


def test_python_tooling_1_19__every_gate_form__runs_the_ci_selection() -> None:
    """Issue #274: local and CI gates must agree, or a local pass cannot predict CI."""
    for shape in _GATE_SHAPES:
        config = _options(_V119, shape)
        ci = _workflow_selection(_V119, config)

        assert ci == _SELECTION, shape
        assert _script_selection(_V119, config) == ci, shape
        assert _instructions_selection(_V119, config) == ci, shape
        assert _task_selection(_V119, config) == ci, shape


def test_python_tooling_1_19__performance_lane__stays_ci_only() -> None:
    """The opt-in lane is the one documented difference between the local and CI gates."""
    lane = ["uv", "run", "pytest", "-m", "performance"]
    enabled = _options(_V119, {"ci": {"enabled": True, "performance": True}})

    assert lane in _workflow_commands(_V119, enabled)
    assert lane not in _workflow_commands(_V119, _options(_V119))
    assert tuple(lane) not in _script_commands(_V119, enabled)


def test_python_tooling_1_19__static_resources__match_the_default_render() -> None:
    """The provider serves these bytes for a default adoption only on exact equality."""
    config = _options(_V119)
    for target, resource in (
        ("scripts/check.py", "resources/check.py"),
        (".github/workflows/check.yml", "resources/check.yml"),
    ):
        rendered = _render(_V119, AdapterKind.WHOLE_FILE, target, "$file", config)
        assert rendered == (_V119 / resource).read_text(encoding="utf-8"), target
    # Only the local script moved: CI already ran the selection in 1.18.
    assert (_V119 / "resources/check.yml").read_bytes() == (
        _V118 / "resources/check.yml"
    ).read_bytes()


def test_python_tooling_1_19__option_surface__is_unchanged() -> None:
    """The fix needs no new option, so a 1.18 configuration resolves identically."""
    assert _options(_V119) == _options(_V118)
    assert (_V119 / "config.schema.json").read_bytes() == (
        _V118 / "config.schema.json"
    ).read_bytes()


def test_python_tooling_1_19__non_bmp_marker_text__renders_parseable_toml() -> None:
    """`json.dumps` spells an emoji as a surrogate pair, which TOML rejects outright.

    The description is the only marker text a consumer writes freely, so it is the
    realistic carrier. ASCII and BMP text must keep 1.18's exact bytes, or every
    consumer with an accented description would see a reconcile diff.
    """
    scope = "key:/tool/pytest/ini_options/markers"
    rocket = ["slow: rocket \U0001f680 timings", "performance: caf\u00e9 \u2713"]
    config = _options(_V119, {"pytest": {"markers": list[JsonValue](rocket)}})

    fragment = _render(_V119, AdapterKind.TOML, "pyproject.toml", scope, config)

    assert tomllib.loads(fragment)["tool"]["pytest"]["ini_options"]["markers"] == rocket
    assert "\\U0001F680" in fragment

    bmp = ["slow: caf\u00e9 \u2713", "performance: timings"]
    config = _options(_V119, {"pytest": {"markers": list[JsonValue](bmp)}})
    predecessor = _options(_V118, {"pytest": {"markers": list[JsonValue](bmp)}})
    assert _render(_V119, AdapterKind.TOML, "pyproject.toml", scope, config) == _render(
        _V118, AdapterKind.TOML, "pyproject.toml", scope, predecessor
    )


def test_python_tooling_1_19__missing_root_hint__does_not_promise_a_passing_gate(
    tmp_path: Path,
) -> None:
    """Issue #277: the finding's own hint repeated the guide's placeholder claim."""
    repo = tmp_path / "consumer"
    repo.mkdir()
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n',
        encoding="utf-8",
    )
    payload = _payload(_V119)

    plan = plan_reconciliation(
        PlannerRequest(
            repo, resolution_request((payload,), configs={"python-tooling": {}}), (payload,)
        )
    )

    hints = [
        finding.hint
        for finding in plan.findings
        if finding.code == "PT-DECLARED-ROOT-MISSING" and finding.path == "tests"
    ]
    assert len(hints) == 1, plan.findings
    assert "placeholder is enough" not in hints[0]
    assert "at least one collected test" in hints[0]
    assert "pytest exits 5" in hints[0]


def test_python_tooling_1_19__adoption_guide__states_the_collected_test_requirement() -> None:
    """Issue #277: a placeholder satisfies the root check, not the gate."""
    adopt = (_V119 / "adopt.md").read_text(encoding="utf-8")
    predecessor = (_V118 / "adopt.md").read_text(encoding="utf-8")

    # The claim 1.18 made, and the claim 1.19 must not repeat.
    assert "an empty placeholder is enough" in predecessor
    assert "an empty placeholder is enough" not in adopt
    assert "does not make the gate pass" in adopt
    assert "at least one collected test" in adopt
    assert "exits `5`" in adopt
    # Both honest exits for a repository with no Python yet, and the dishonest one
    # the guide must rule out.
    assert "add a first real test" in adopt
    assert "defer enabling this package" in adopt
    assert "placeholder test that asserts nothing" in adopt
    assert "issues/277" in adopt


def test_python_tooling_1_19__versioned_guidance__records_the_selection_change() -> None:
    adopt = (_V119 / "adopt.md").read_text(encoding="utf-8")
    readme = (_V119 / "README.md").read_text(encoding="utf-8")

    for document in (adopt, readme):
        assert "issues/274" in document
        assert "-m 'not performance'" in document
    assert "Unknown marker(s) in '-m' expression: performance" in adopt
    assert "issues/277" in readme
    # The upgrade consequence of selecting locally like CI, and the ownership
    # limit on the "local predicts CI" promise.
    assert "#### Upgrading from 1.18" in adopt
    assert "run in neither managed gate" in adopt
    assert "Performance-marked tests no longer run in the main local gate" in adopt
    assert 'script_ownership = "consumer-owned"' in adopt
    summary = (_V119 / "agent-summary.md").read_text(encoding="utf-8")
    assert "at least one test not marked `performance`" in summary


def test_python_tooling_1_19__predecessor_tree_and_activation_stay_exact() -> None:
    actual = {
        path.relative_to(_V118).as_posix(): (
            stat.S_IMODE(path.stat().st_mode),
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in payload_tree(_V118)
        if path.is_file()
    }
    assert actual == {path: (0o644, digest) for path, digest in _V118_FILES.items()}
    assert _payload(_V118).integrity.aggregate_digest.value == _V118_AGGREGATE

    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    entries = {
        item["version"]: item
        for item in cast("list[dict[str, str]]", catalog["packages"])
        if item["id"] == "python-tooling"
    }
    assert entries["1.18"]["role"] == "retained"
    assert entries["1.19"]["role"] == "default"
    # The catalog digest and the family index digest are two independent
    # declarations of one aggregate; a cut that moves only one of them is the
    # drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert entries["1.19"]["digest"] == _payload(_V119).integrity.aggregate_digest.value


def test_python_tooling_1_19__machine_readable_payload__carries_no_1_18_reference() -> None:
    """Guard the copied-payload failure mode: constants left pointing at 1.18.

    Migration ids spell the version with a hyphen (`-to-1-18`), which a
    dotted-version sweep alone would miss. TOML comments are stripped because they
    legitimately record which predecessors owe no migration edge.
    """
    stale = {
        path.relative_to(_V119).as_posix()
        for path in payload_tree(_V119)
        if path.is_file()
        and path.suffix in {".json", ".toml", ".yml"}
        and re.search(
            r"(?<![\d.])1[.-]18(?!\d)",
            re.sub(r"#.*", "", path.read_text(encoding="utf-8")),
        )
    }
    assert stale == set()

    provider = (_V119 / "providers/python_tooling.py").read_text(encoding="utf-8")
    assert '"version": "1.19"' in provider
    assert '"version": "1.18"' not in provider


def test_python_tooling_1_19__migration_edges__retarget_without_a_new_edge() -> None:
    """1.12 through 1.18 owe no edge: every unit identity and policy is unchanged."""
    manifest = load_payload_manifest(_V119 / "payload.toml")

    assert {migration.from_endpoint.value for migration in manifest.migrations} == {
        *(f"package:1.{minor}" for minor in range(1, 12)),
        "legacy:v4-python-tooling",
    }
    for migration in manifest.migrations:
        assert migration.to_endpoint.value == "package:1.19"
    # Same contribution set as 1.18: the fix rewrites bytes inside existing units.
    predecessor = load_payload_manifest(_V118 / "payload.toml")
    assert {item.id for item in manifest.contributions} == {
        item.id for item in predecessor.contributions
    }


def test_python_tooling_1_19__projection_and_index__are_complete() -> None:
    source_files = {
        path.relative_to(_V119).as_posix() for path in payload_tree(_V119) if path.is_file()
    }
    projected_files = {
        path.relative_to(_PROJECTION_119).as_posix()
        for path in payload_tree(_PROJECTION_119)
        if path.is_symlink()
    }
    assert projected_files == source_files
    assert all(
        (_PROJECTION_119 / relative).resolve() == (_V119 / relative).resolve()
        for relative in source_files
    )

    standard = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    versions = {
        item["version"]: item for item in cast("list[dict[str, str]]", standard["versions"])
    }
    assert versions["1.19"]["payload"] == "versions/1.19/payload.toml"
    assert versions["1.19"]["digest"] == _payload(_V119).integrity.aggregate_digest.value
    assert "python-tooling@1.19" in (_ROOT / "standards/catalog.md").read_text(encoding="utf-8")


def test_python_tooling_1_19__mutable_navigation__names_the_new_authority() -> None:
    for name in ("README.md", "adopt.md", "agent-summary.md"):
        content = (_FAMILY / name).read_text(encoding="utf-8")
        assert f"versions/1.19/{name}" in content
        assert "versions/1.18/" not in content
