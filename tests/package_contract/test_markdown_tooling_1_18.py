"""Markdown Tooling 1.18: the local checks move from the instruction block to a script.

Issue #309: the 1.17 block spelled out both pipelines and every declared exclusion, so one
repository with 45 exclusions loaded a 14,160-byte block in every agent session. 1.18
renders the selection into `.standards/packages/markdown-tooling/check.mjs`, and the block
only names that script. Block length is proven in `test_managed_block_budget.py`.

Most rows run the rendered script with `node` in a real Git repository and a stand-in
`npx` that records what it was asked to do. The parity rows run the frozen 1.17 commands
through the same stand-in, so "checks the same files" is observed rather than restated.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import pytest

from project_standards.control_plane.codec import render_lock
from project_standards.control_plane.diagnostics import ActionKind
from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.executor import ApplyRequest, apply_reconciliation
from project_standards.control_plane.planner import PlannerRequest, plan_reconciliation
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    JsonObject,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)
from tests.control_plane.planner_helpers import resolution_request
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_FAMILY = _ROOT / "standards/markdown-tooling"
_PREDECESSOR = _FAMILY / "versions/1.17"
_SUCCESSOR = _FAMILY / "versions/1.18"
_PROJECTION = _ROOT / "src/project_standards/payloads/markdown-tooling/1.18"
_PREDECESSOR_DIGEST = "sha256:4234b3d40a583ff460a2f37bab37e466ad1d77ff40823afcbb43b1e0da787ea3"
_SUCCESSOR_CHANGES = frozenset(
    {
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "payload.toml",
        "providers/markdown_tooling.py",
        "schemas/migration-report.schema.json",
        "schemas/provider-input.schema.json",
    }
)
_SCRIPT = ".standards/packages/markdown-tooling/check.mjs"
_SCRIPT_RESOURCE = "resources/check.mjs"
_NO_LINT: JsonObject = {"lint": False, "ci": {"lint_caller": False}}
_NO_FORMAT: JsonObject = {"format": False, "ci": {"format_caller": False}}
_NEITHER: JsonObject = {
    "format": False,
    "lint": False,
    "ci": {"format_caller": False, "lint_caller": False},
}
_EXCLUSIONS: JsonObject = {
    "exclusions": [
        {"glob": "vendor/**", "applies_to": "both", "reason": "Vendored bytes."},
        {"glob": "**/generated.json", "applies_to": "format", "reason": "Generated."},
        {"glob": "docs/legacy/**", "applies_to": "lint", "reason": "Old structure."},
        # Every character JavaScript or a shell could read as syntax.
        {"glob": "odd/a${b}'\"\\\\[*].md", "applies_to": "both", "reason": "Quoting."},
    ]
}

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or shutil.which("git") is None,
    reason="the managed script needs Node and Git",
)


def _payload(root: Path = _SUCCESSOR) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _invoke(
    provider_id: str,
    operation: ProviderOperation,
    config: JsonObject,
    snapshots: JsonObject | None = None,
    root: Path = _SUCCESSOR,
) -> Any:
    payload = _payload(root)
    return invoke_provider(
        ProviderInvocation(
            repo=root,
            payload=payload,
            standard_id="markdown-tooling",
            version=payload.manifest.payload.version,
            provider_id=provider_id,
            operation=operation,
            effective_config=load_option_schema(root, payload.manifest).resolve_options(config),
            snapshots=snapshots or {},
        )
    )


def _script(config: JsonObject) -> bytes:
    result = _invoke("render-check-script", ProviderOperation.RENDER, config)
    return cast("bytes", result.content)


def _block(config: JsonObject, root: Path = _SUCCESSOR) -> str:
    result = _invoke(
        "render-semantic",
        ProviderOperation.RENDER,
        config,
        {"planned_contribution": {"adapter": "markdown-block", "scope": "block:markdown-tooling"}},
        root,
    )
    return cast("bytes", result.content).decode()


class _Consumer:
    """A Git repository with the rendered script and an `npx` that records its calls."""

    def __init__(self, tmp_path: Path, config: JsonObject) -> None:
        self.root = tmp_path / "consumer"
        self.log = tmp_path / "npx.jsonl"
        self._bin = tmp_path / "bin"
        self._bin.mkdir()
        stub = self._bin / "npx"
        # `NPX_STATUS` maps a tool to its exit status, and `--write` appends a line so a
        # rewrite is visible in the file.
        stub.write_text(
            "#!/usr/bin/env node\n"
            'const fs = require("node:fs")\n'
            "const args = process.argv.slice(2)\n"
            f"fs.appendFileSync({json.dumps(str(self.log))}, JSON.stringify(args) + '\\n')\n"
            'if (args.includes("--write"))\n'
            '  for (const f of args.slice(args.indexOf("--") + 1))\n'
            '    if (f.includes("ugly")) fs.appendFileSync(f, "rewritten\\n")\n'
            'const status = JSON.parse(process.env.NPX_STATUS ?? "{}")\n'
            'const outcome = status[args[0].split("@")[0]] ?? 0\n'
            'if (typeof outcome === "string") process.kill(process.pid, outcome)\n'
            "else process.exit(outcome)\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        self.root.mkdir()
        self.write(_SCRIPT, _script(config).decode())
        self.git("init", "-q")

    def write(self, relative: str, content: str = "text\n") -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def git(self, *arguments: str) -> None:
        subprocess.run(["git", *arguments], cwd=self.root, check=True, capture_output=True)

    def environment(self, status: Mapping[str, int | str] | None = None) -> dict[str, str]:
        environment = {name: value for name, value in os.environ.items() if name[:4] != "GIT_"}
        environment["PATH"] = f"{self._bin}{os.pathsep}{environment['PATH']}"
        environment["NPX_STATUS"] = json.dumps(status or {})
        environment["GIT_CEILING_DIRECTORIES"] = str(self.root.parent)
        return environment

    def run(
        self, *arguments: str, cwd: str = ".", status: Mapping[str, int | str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["node", str(self.root / _SCRIPT), *arguments],
            cwd=self.root / cwd,
            env=self.environment(status),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )

    def calls(self) -> list[list[str]]:
        """Return and clear the recorded `npx` argument lists."""
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.log.unlink()
        return [cast("list[str]", json.loads(line)) for line in lines]


def _selected(calls: Sequence[Sequence[str]], tool: str) -> list[str]:
    """Return the files one tool was given, whatever flags came before them."""
    files: list[str] = []
    for call in calls:
        if call[0].split("@")[0] != tool:
            continue
        separator = "--no-globs" if tool == "markdownlint-cli2" else "--"
        files.extend(call[call.index(separator) + 1 :])
    return sorted(files)


def _populate(consumer: _Consumer) -> None:
    """Track one file for each way selection has gone wrong before."""
    for relative in (
        "README.md",
        "docs/guide.md",
        "docs/legacy/old.md",
        "docs/with space.md",
        "docs/it's.md",
        "#leading-hash.md",
        "!leading-bang.md",
        "config/settings.json",
        "config/generated.json",
        "config/comments.jsonc",
        "ci/build.yml",
        "ci/build.yaml",
        "vendor/copy.md",
        "vendor/copy.json",
        "node_modules/tracked/README.md",
        "odd/a${b}'\"\\[x].md",
        "odd/a${b}'\"\\[y].md",
        "src/module.py",
    ):
        consumer.write(relative)
    (consumer.root / "docs/link.md").symlink_to("guide.md")
    consumer.write(".gitignore", "scratch/\n")
    consumer.git("add", "--all", "--force")
    consumer.write("scratch/ignored.md")
    consumer.write("docs/untracked.md")


def _has_gnu_tools() -> bool:
    """Report whether `sed -z` and `xargs -0 -r` work, which BSD versions do not."""
    pipeline = "printf 'a\\0b\\0' | sed -z 's|^|:|' | xargs -0 -r echo"
    result = subprocess.run(["sh", "-c", pipeline], capture_output=True, check=False)
    return result.stdout == b":a :b\n"


@pytest.mark.skipif(not _has_gnu_tools(), reason="the 1.17 commands need GNU sed and xargs")
@pytest.mark.parametrize(
    "config",
    [
        pytest.param({}, id="defaults"),
        pytest.param(_EXCLUSIONS, id="exclusions"),
        pytest.param({"lint_generated_exclusions": False}, id="generated-directories-linted"),
        pytest.param({"markdown_globs": ["docs/**/*.md"]}, id="narrow-globs"),
        pytest.param({"prettier_version": "3.8.3"}, id="pinned-prettier"),
        pytest.param(_NO_LINT, id="format-only"),
        pytest.param(_NO_FORMAT, id="lint-only"),
    ],
)
def test_markdown_tooling_1_18__check__selects_the_files_the_1_17_commands_selected(
    tmp_path: Path, config: JsonObject
) -> None:
    consumer = _Consumer(tmp_path, config)
    _populate(consumer)
    fences = re.findall(r"```bash\n(.*?)\n```", _block(config, _PREDECESSOR), re.S)
    commands = [command for command in fences if command.startswith("git ls-files")]
    assert commands
    for command in commands:
        subprocess.run(
            ["bash", "-c", command], cwd=consumer.root, env=consumer.environment(), check=True
        )
    before = consumer.calls()

    result = consumer.run()

    assert result.returncode == 0, result.stderr
    after = consumer.calls()
    assert {call[0] for call in after} == {call[0] for call in before}
    for tool in ("prettier", "markdownlint-cli2"):
        assert _selected(after, tool) == _selected(before, tool)


def test_markdown_tooling_1_18__check__gives_the_same_result_from_a_subdirectory(
    tmp_path: Path,
) -> None:
    consumer = _Consumer(tmp_path, {})
    _populate(consumer)

    outcomes: list[tuple[int, str, list[list[str]]]] = []
    for cwd in (".", "docs/legacy"):
        result = consumer.run(cwd=cwd, status={"prettier": 1})
        outcomes.append((result.returncode, result.stdout, consumer.calls()))

    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0] == 1


def test_markdown_tooling_1_18__git_cannot_list_files__fails_without_checking(
    tmp_path: Path,
) -> None:
    """The 1.17 pipelines returned the last stage's status, so they passed here."""
    consumer = _Consumer(tmp_path, {})
    consumer.write("README.md")
    shutil.rmtree(consumer.root / ".git")

    result = consumer.run()

    assert result.returncode == 2
    assert "nothing was checked" in result.stderr
    assert consumer.calls() == []


def test_markdown_tooling_1_18__nothing_matches__passes_without_starting_a_tool(
    tmp_path: Path,
) -> None:
    consumer = _Consumer(tmp_path, {})
    consumer.write("src/module.py")
    consumer.git("add", "--all")

    assert consumer.run().returncode == 0
    assert consumer.calls() == []


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ({"prettier": 1}, 1),
        ({"markdownlint-cli2": 1}, 1),
        ({"prettier": 2, "markdownlint-cli2": 1}, 2),
        ({"prettier": 1, "markdownlint-cli2": 2}, 2),
        ({"prettier": 127}, 2),
        ({"prettier": "SIGKILL"}, 2),
        ({"markdownlint-cli2": "SIGTERM"}, 2),
    ],
)
def test_markdown_tooling_1_18__check__runs_both_tools_and_reports_the_worst_status(
    tmp_path: Path, statuses: dict[str, int | str], expected: int
) -> None:
    consumer = _Consumer(tmp_path, {})
    consumer.write("README.md")
    consumer.git("add", "--all")

    result = consumer.run(status=statuses)

    assert result.returncode == expected
    assert [call[0] for call in consumer.calls()] == ["prettier", "markdownlint-cli2"]
    # Guidance follows a finding (status 1), never a tool error the advice cannot fix.
    assert (f"{_SCRIPT} --fix" in result.stdout) is (statuses.get("prettier") == 1)
    assert ("by hand" in result.stdout) is (statuses.get("markdownlint-cli2") == 1)


def test_markdown_tooling_1_18__fix__rewrites_only_what_prettier_checks(tmp_path: Path) -> None:
    consumer = _Consumer(tmp_path, _EXCLUSIONS)
    selected = ["docs/ugly.md", "ugly.json"]
    for relative in (*selected, "clean.md", "vendor/ugly.md"):
        consumer.write(relative)
    consumer.write("elsewhere/target.txt")
    (consumer.root / "ugly-link.md").symlink_to("elsewhere/target.txt")
    consumer.git("add", "--all")
    consumer.write("ugly-untracked.md")

    result = consumer.run("--fix")

    assert result.returncode == 0, result.stderr
    calls = consumer.calls()
    assert [call[:5] for call in calls] == [["prettier", "--write", "--log-level", "warn", "--"]]
    rewritten = {
        path.relative_to(consumer.root).as_posix()
        for path in consumer.root.rglob("*")
        if path.suffix in {".md", ".json", ".txt"}
        and "rewritten" in path.read_text(encoding="utf-8")
    }
    assert rewritten == set(selected)
    report = result.stdout.split("Review the diff", 1)[1]
    assert all(f"  {relative}\n" in report for relative in selected)
    assert "  clean.md\n" not in report


def test_markdown_tooling_1_18__fix__reports_no_change_and_a_tool_error(tmp_path: Path) -> None:
    consumer = _Consumer(tmp_path, {})
    consumer.write("clean.md")
    consumer.git("add", "--all")

    unchanged = consumer.run("--fix")
    failed = consumer.run("--fix", status={"prettier": 2})

    assert unchanged.returncode == 0
    assert "changed no files" in unchanged.stdout
    assert "Review the diff" not in unchanged.stdout
    assert failed.returncode == 2


@pytest.mark.parametrize("replacement", ["directory", "link", "linked-parent"])
def test_markdown_tooling_1_18__fix__refuses_a_path_that_leads_to_other_files(
    tmp_path: Path, replacement: str
) -> None:
    """Prettier writes to every file inside a directory, tracked or not."""
    consumer = _Consumer(tmp_path, {})
    consumer.write("docs/guide.md")
    consumer.write("other.md")
    consumer.git("add", "--all")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "guide.md").write_text("text\n", encoding="utf-8")
    guide = consumer.root / "docs/guide.md"
    guide.unlink()
    if replacement == "directory":
        consumer.write("docs/guide.md/untracked.md")
    elif replacement == "link":
        guide.symlink_to(outside / "guide.md")
    else:
        guide.parent.rmdir()
        guide.parent.symlink_to(outside, target_is_directory=True)

    result = consumer.run("--fix")

    assert result.returncode == 2
    assert "docs/guide.md" in result.stderr
    assert "nothing was changed" in result.stderr
    assert consumer.calls() == []


def test_markdown_tooling_1_18__fix__skips_a_deleted_file_the_check_reports(
    tmp_path: Path,
) -> None:
    """Prettier would read the missing name as a glob and write to the untracked file."""
    consumer = _Consumer(tmp_path, {})
    consumer.write("docs/ugly-*.md")
    consumer.write("other-ugly.md")
    consumer.git("add", "--all")
    (consumer.root / "docs/ugly-*.md").unlink()
    consumer.write("docs/ugly-draft.md")

    result = consumer.run("--fix")
    fixed = consumer.calls()
    consumer.run()

    assert result.returncode == 0, result.stderr
    assert _selected(fixed, "prettier") == ["other-ugly.md"]
    assert _selected(consumer.calls(), "prettier") == ["docs/ugly-*.md", "other-ugly.md"]


def test_markdown_tooling_1_18__fix__works_through_a_linked_repository_path(
    tmp_path: Path,
) -> None:
    consumer = _Consumer(tmp_path, {})
    consumer.write("ugly.md")
    consumer.git("add", "--all")
    alias = tmp_path / "alias"
    alias.symlink_to(consumer.root, target_is_directory=True)

    result = subprocess.run(
        ["node", "--preserve-symlinks-main", str(alias / _SCRIPT), "--fix"],
        env=consumer.environment(),
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "  ugly.md\n" in result.stdout


def test_markdown_tooling_1_18__fix__asks_for_a_review_when_a_later_batch_fails(
    tmp_path: Path,
) -> None:
    consumer = _Consumer(tmp_path, {})
    consumer.write("a-ugly.md")
    for index in range(700):
        consumer.write(f"{'deep-directory-name/' * 8}{index:04d}.md")
    consumer.git("add", "--all")
    # The first call removes the stub, so the second batch cannot start.
    stub = tmp_path / "bin/npx"
    stub.write_text(
        stub.read_text(encoding="utf-8").replace(
            "const args", "fs.unlinkSync(__filename)\nconst args"
        ),
        encoding="utf-8",
    )
    for tool in ("node", "git"):
        (stub.parent / tool).symlink_to(cast("str", shutil.which(tool)))
    environment = {**consumer.environment(), "PATH": str(stub.parent)}

    result = subprocess.run(
        ["node", str(consumer.root / _SCRIPT), "--fix"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "npx could not start" in result.stderr
    assert "Review the diff" in result.stdout
    assert "  a-ugly.md\n" in result.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="macOS refuses names that are not UTF-8")
def test_markdown_tooling_1_18__name_that_is_not_utf8__stops_before_any_tool(
    tmp_path: Path,
) -> None:
    """Decoding would turn the name into that of another, untracked file."""
    consumer = _Consumer(tmp_path, {})
    consumer.write("README.md")
    consumer.write(os.fsdecode(b"\xff.md"))

    untracked = consumer.run()
    consumer.calls()
    consumer.git("add", "--all")
    consumer.write("\ufffd.md")
    result = consumer.run("--fix")

    assert untracked.returncode == 0
    assert result.returncode == 2
    assert "not valid UTF-8: \xff.md" in result.stderr
    assert consumer.calls() == []


@pytest.mark.skipif(sys.platform != "linux", reason="macOS refuses names that are not UTF-8")
def test_markdown_tooling_1_18__skipped_link_that_is_not_utf8__does_not_stop_prettier(
    tmp_path: Path,
) -> None:
    consumer = _Consumer(tmp_path, _NO_LINT)
    consumer.write("README.md")
    (consumer.root / os.fsdecode(b"\xff.md")).symlink_to("README.md")
    consumer.git("add", "--all")

    assert consumer.run().returncode == 0
    assert _selected(consumer.calls(), "prettier") == ["README.md"]


def test_markdown_tooling_1_18__block__is_the_same_for_any_configured_file_type() -> None:
    config: JsonObject = {"config_globs": ["config/**/*.json", "tools/**/*.mjs", "**/*.css"]}

    assert "or any other file it covers" in _block({})
    assert _block(config) == _block({})


def test_markdown_tooling_1_18__unindexed_files__are_listed_without_changing_the_result(
    tmp_path: Path,
) -> None:
    consumer = _Consumer(tmp_path, _EXCLUSIONS)
    consumer.write("README.md")
    consumer.git("add", "--all")
    clean = consumer.run()
    for index in range(23):
        consumer.write(f"new-{index:02d}.md")
    consumer.write("vendor/excluded.md")
    consumer.write("notes.txt")

    result = consumer.run()

    assert "Skipped" not in clean.stdout
    assert result.returncode == clean.returncode == 0
    skipped = result.stdout.split("Skipped", 1)[1]
    assert re.findall(r"^  (new-\d\d\.md)$", skipped, re.M) == [
        f"new-{index:02d}.md" for index in range(20)
    ]
    assert "... and 3 more" in skipped
    assert "excluded.md" not in skipped
    assert "notes.txt" not in skipped


def test_markdown_tooling_1_18__many_files__stay_under_the_shell_string_limit(
    tmp_path: Path,
) -> None:
    """npx hands the shell one string, and Linux refuses one of 128 KiB or more."""
    consumer = _Consumer(tmp_path, {})
    names = [f"{'deep-directory-name/' * 8}{index:04d}.md" for index in range(1000)]
    for name in names:
        consumer.write(name)
    consumer.git("add", "--all")

    result = consumer.run(status={"markdownlint-cli2": 1})

    assert result.returncode == 1
    calls = consumer.calls()
    assert len([call for call in calls if call[0] == "prettier"]) > 1
    # Quoting adds two characters to an argument, and a space separates each pair.
    assert max(sum(len(word) + 3 for word in call) for call in calls) < 128 * 1024
    assert _selected(calls, "prettier") == names
    assert _selected(calls, "markdownlint-cli2") == [f":{name}" for name in names]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [(["--help"], 0), (["--fix", "-h"], 0), (["--typo", "--help"], 2), (["--", "--fix"], 2)],
)
def test_markdown_tooling_1_18__arguments__are_resolved_before_any_tool(
    tmp_path: Path, arguments: list[str], expected: int
) -> None:
    consumer = _Consumer(tmp_path, {})
    consumer.write("README.md")
    consumer.git("add", "--all")

    result = consumer.run(*arguments)

    assert result.returncode == expected
    assert "usage:" in result.stdout + result.stderr
    assert consumer.calls() == []


def test_markdown_tooling_1_18__fix_without_formatting__is_refused(tmp_path: Path) -> None:
    consumer = _Consumer(tmp_path, _NO_FORMAT)
    consumer.write("README.md")
    consumer.git("add", "--all")

    result = consumer.run("--fix")

    assert result.returncode == 2
    assert "disables" in result.stderr
    assert consumer.calls() == []


def test_markdown_tooling_1_18__block__names_only_what_the_selected_checks_offer() -> None:
    both, format_only, lint_only, neither = (
        _block(config) for config in ({}, _NO_LINT, _NO_FORMAT, _NEITHER)
    )

    for block in (both, format_only, lint_only):
        assert f"`node {_SCRIPT}`" in block
    assert "`--fix`" in both
    assert "`--fix`" in format_only
    assert "`--fix`" not in lint_only
    assert "Prettier or markdownlint" in both
    assert "markdownlint" not in format_only.split("# Markdown", 1)[1].split("<!--", 1)[0]
    assert _SCRIPT not in neither


@pytest.mark.skipif(
    not (_ROOT / "node_modules/.bin/prettier").exists(), reason="needs the installed Node tools"
)
def test_markdown_tooling_1_18__installed_tools__check_fix_and_check_again(tmp_path: Path) -> None:
    """Run the documented sequence once with the real tools behind the real `npx`."""
    repo = tmp_path / "consumer"
    (repo / _SCRIPT).parent.mkdir(parents=True)
    (repo / _SCRIPT).write_bytes(_script({}))
    (repo / "node_modules").symlink_to(_ROOT / "node_modules")
    for name in ("markdownlint.json", "prettierrc.json"):
        shutil.copyfile(_SUCCESSOR / "resources" / name, repo / f".{name}")
    (repo / "README.md").write_text("# Title\n\n*  loose   bullet\n", encoding="utf-8")
    environment = {name: value for name, value in os.environ.items() if name[:4] != "GIT_"}

    def run(*command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command, cwd=repo, env=environment, capture_output=True, text=True, check=False
        )

    assert run("git", "init", "-q").returncode == 0
    assert run("git", "add", "README.md", ".markdownlint.json", ".prettierrc.json").returncode == 0

    dirty = run("node", _SCRIPT)
    fixed = run("node", _SCRIPT, "--fix")
    clean = run("node", _SCRIPT)

    assert dirty.returncode == 1, dirty.stdout + dirty.stderr
    assert f"{_SCRIPT} --fix" in dirty.stdout
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert "  README.md\n" in fixed.stdout
    assert clean.returncode == 0, clean.stdout + clean.stderr
    # markdownlint-cli2 repeats every path it was given; an agent pays for that line.
    assert "Finding:" not in clean.stdout


@pytest.mark.skipif(
    not (_ROOT / "node_modules/.bin/prettier").exists(), reason="needs the installed Node tools"
)
@pytest.mark.parametrize("entries", [0, 45])
def test_markdown_tooling_1_18__script__is_stable_under_the_managed_prettier_config(
    tmp_path: Path, entries: int
) -> None:
    """A consumer may format `**/*.mjs`; the managed file must not fail its own gate."""
    exclusions = cast("list[JsonObject]", _EXCLUSIONS["exclusions"]) if entries else []
    config: JsonObject = {
        "exclusions": [
            *exclusions,
            *(
                {"glob": f"vendor/tree-{index}/**", "applies_to": "both", "reason": "Vendored."}
                for index in range(entries)
            ),
        ]
    }
    (tmp_path / "check.mjs").write_bytes(_script(config))
    shutil.copyfile(_SUCCESSOR / "resources/prettierrc.json", tmp_path / ".prettierrc.json")

    result = subprocess.run(
        [str(_ROOT / "node_modules/.bin/prettier"), "--check", "check.mjs"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def _plan(repo: Path, config: JsonObject, previous_lock: Any = None) -> PlannerRequest:
    payloads = (_payload(),)
    return PlannerRequest(
        repo,
        resolution_request(
            payloads,
            configs={"markdown-tooling": config},
            previous_lock=previous_lock,
            selected_versions={"markdown-tooling": "1.18"},
        ),
        payloads,
    )


@pytest.mark.parametrize(
    ("config", "installed"),
    [({}, True), (_NO_LINT, True), (_NO_FORMAT, True), (_NEITHER, False)],
    ids=["both", "format-only", "lint-only", "neither"],
)
def test_markdown_tooling_1_18__reconcile__installs_the_script_for_any_enabled_check(
    tmp_path: Path, config: JsonObject, installed: bool
) -> None:
    repo = tmp_path / "repo"
    (repo / ".standards").mkdir(parents=True)
    request = _plan(repo, config)
    (repo / ".standards/lock.toml").write_bytes(render_lock(request.resolution.previous_lock))
    plan = plan_reconciliation(request)
    assert plan.applicable, plan.findings

    result = apply_reconciliation(ApplyRequest(request, plan))

    assert result.success, result.error_code
    assert result.verification_findings == ()
    assert (repo / _SCRIPT).exists() is installed
    recheck = plan_reconciliation(_plan(repo, config, plan.next_lock))
    assert {unit.kind for unit in recheck.units} == {ActionKind.NOOP}


@pytest.mark.parametrize(
    ("config", "provider_id"),
    [({}, "verify-format"), (_NO_FORMAT, "verify-lint")],
    ids=["both", "lint-only"],
)
def test_markdown_tooling_1_18__edited_script__is_drift_in_one_verifier(
    config: JsonObject, provider_id: str
) -> None:
    def script_findings(content: bytes) -> list[str]:
        snapshots: JsonObject = {
            _SCRIPT: {
                "kind": "regular",
                "content_digest": f"sha256:{hashlib.sha256(content).hexdigest()}",
            }
        }
        return [
            provider
            for provider in ("verify-format", "verify-lint")
            for finding in _invoke(provider, ProviderOperation.VERIFY, config, snapshots).findings
            if finding.path == _SCRIPT
        ]

    assert script_findings(_script(config)) == []
    assert script_findings(_script(config) + b"// edited\n") == [provider_id]


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def test_markdown_tooling_1_18__successor__changes_only_the_declared_surfaces() -> None:
    before, after = _files(_PREDECESSOR), _files(_SUCCESSOR)

    assert _payload(_PREDECESSOR).integrity.aggregate_digest.value == _PREDECESSOR_DIGEST
    assert after.keys() - before.keys() == {_SCRIPT_RESOURCE}
    assert before.keys() <= after.keys()
    assert {
        relative
        for relative in before
        if after[relative].read_bytes() != before[relative].read_bytes()
    } == _SUCCESSOR_CHANGES
    assert not re.search(
        r"(?<![\d.])1[.-]17(?!\d)",
        re.sub(r"#.*", "", (_SUCCESSOR / "payload.toml").read_text(encoding="utf-8")).replace(
            'id = "markdown-tooling-1-17-to-1-18"\nfrom = "package:1.17"', ""
        ),
    )


def test_markdown_tooling_1_18__every_route__carries_the_blocks_and_the_script() -> None:
    manifest = _payload().manifest
    routes = {item.from_endpoint.value: item for item in manifest.migrations}

    assert "package:1.17" in routes
    for route in routes.values():
        assert route.to_endpoint.value == "package:1.18"
        assert {
            "contribution:agents-instructions",
            "contribution:check-script",
            "contribution:claude-instructions",
        } <= set(route.affected)


def test_markdown_tooling_1_18__index_catalog_and_projection__name_one_payload() -> None:
    aggregate = _payload().integrity.aggregate_digest.value
    index = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    rows = {
        item["version"]: item
        for item in cast("list[dict[str, str]]", catalog["packages"])
        if item["id"] == "markdown-tooling"
    }

    assert {item["version"]: item["digest"] for item in index["versions"]}["1.18"] == aggregate
    assert rows["1.18"]["digest"] == aggregate
    assert rows["1.18"]["role"] == "default"
    assert rows["1.17"]["role"] == "retained"
    projected = {
        path.relative_to(_PROJECTION).as_posix()
        for path in payload_tree(_PROJECTION)
        if path.is_symlink()
    }
    assert projected == _files(_SUCCESSOR).keys()
