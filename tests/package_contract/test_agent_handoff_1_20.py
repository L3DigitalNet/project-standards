"""Agent Handoff 1.20: less text loaded at the start of every session.

Issue #309: the startup hook repeated a ten-line document list in every session, and the
instruction block sent agents to the 8.5 KB skill at startup although the hook had already
injected the state the skill would have them read. 1.20 prints the list on one line and
asks for the skill at startup only in manual mode. The Go source has its own tests; the
rows here run the committed binary, which is what a consumer installs.
"""

from __future__ import annotations

import json
import platform
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import load_payload_manifest
from tests.module_loading import load_module_from_path
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "agent-handoff"
_VERSION = "1.20"
_PREDECESSOR = "1.19"
_CATALOG = _ROOT / "catalogs" / "5.toml"


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(
        (_ROOT / "standards" / _STANDARD / "standard.toml").read_text(encoding="utf-8")
    )
    return {entry["version"]: entry for entry in raw["versions"]}


def _payload_dir() -> Path:
    return _ROOT / "standards" / _STANDARD / "versions" / _VERSION


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}


def test_agent_handoff_1_20_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _payload_dir().joinpath("payload.toml").is_file()


def test_agent_handoff_1_20_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_payload_dir().joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_agent_handoff_1_20_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_agent_handoff_1_20_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


_PREDECESSOR_DIR = _ROOT / "standards" / _STANDARD / "versions" / _PREDECESSOR
_PREDECESSOR_DIGEST = "sha256:137dbffb11b17e499de517e803ba74070b32a89fc8d8e9f7094b2139dc9cdd95"
_HOOK = "hooks/session-start/session-start"
_SKILL = "skills/agent-handoff/SKILL.md"
_SUCCESSOR_CHANGES = frozenset(
    {
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "payload.toml",
        "providers/agent_handoff.py",
        "resources/integration/agent-instructions.md",
        "schemas/migration-report.schema.json",
        "schemas/provider-input.schema.json",
        "provider-resources/managed/skill.md",
        _SKILL,
        _HOOK,
    }
)
_AUTOMATIC: dict[str, object] = {"startup": "automatic", "harnesses": ["claude-code", "codex"]}
_MANUAL: dict[str, object] = {"startup": "manual", "harnesses": []}
# Every document the 1.19 list named, spelled as an agent would have to open it.
_DOCUMENTS = (
    "docs/STATUS.md",
    "docs/TODO.md",
    "docs/handoff/deployed.md",
    "docs/handoff/architecture.md",
    "docs/handoff/conventions.md",
    "docs/handoff/credentials.md",
    "docs/handoff/specs-plans.md",
    "docs/handoff/bugs/",
    "docs/handoff/sessions/",
)

_requires_binary = pytest.mark.skipif(
    not (platform.system() == "Linux" and platform.machine() in {"x86_64", "amd64"}),
    reason="the payload ships a linux/amd64 launcher only",
)


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def _provider() -> object:
    return load_module_from_path(
        "agent_handoff_1_20", _payload_dir() / "providers/agent_handoff.py"
    )


def _block(config: dict[str, object]) -> str:
    return cast("str", _provider()._instructions(config))  # type: ignore[attr-defined]


def _injected(tmp_path: Path, payload: Path) -> str:
    """Install one payload's launcher in a repository and return the context it injects."""
    # One root per payload: rewriting a launcher that has only just exited can fail with
    # ETXTBSY.
    root = tmp_path / payload.name
    hook = root / ".agents/hooks/agent-handoff/session-start"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes((payload / _HOOK).read_bytes())
    hook.chmod(0o755)
    state = root / "docs/handoff/state.md"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("# Handoff State\n", encoding="utf-8")
    event = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(root)}
    result = subprocess.run(
        [str(hook)],
        input=json.dumps(event),
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return result.stdout


def _expand(line: str) -> set[str]:
    """Expand the `{a,b}` groups of the pointer line into the paths they stand for."""
    paths: set[str] = set()
    for word in line.split(": ", 1)[1].split(", "):
        head, brace, rest = word.split(" (")[0].partition("{")
        if not brace:
            paths.add(head)
            continue
        names, _, suffix = rest.partition("}")
        paths.update(f"{head}{name}{suffix}" for name in names.split(","))
    return paths


@_requires_binary
def test_agent_handoff_1_20__hook__names_every_document_on_one_short_line(tmp_path: Path) -> None:
    before = _injected(tmp_path, _PREDECESSOR_DIR)
    after = _injected(tmp_path, _payload_dir())

    line = next(line for line in after.splitlines() if line.startswith("Pointers "))
    assert len(line.encode()) <= 200
    assert _expand(line) == set(_DOCUMENTS)
    assert all(document in before for document in _DOCUMENTS)
    # The rest, state included, is what 1.19 injected.
    listed = before.partition("\nPointers (read only as needed):\n")
    ending = "</session_context>"
    assert after.replace(f"{line}\n\n", "") == f"{listed[0]}{ending}{listed[2].split(ending)[1]}"


def test_agent_handoff_1_20__block__asks_for_the_skill_at_startup_only_in_manual_mode() -> None:
    automatic, manual = _block(_AUTOMATIC), _block(_MANUAL)

    assert "startup" not in automatic
    assert "skill at closeout" in automatic
    # A hook that did not run, such as one Codex has not been told to trust, must not
    # leave the agent without the state.
    assert "read `docs/handoff/state.md`" in automatic
    assert "skill at session startup and closeout" in manual
    assert "SessionStart" not in manual


@pytest.mark.parametrize(
    ("installed", "selected", "valid"),
    [
        (_AUTOMATIC, _AUTOMATIC, True),
        (_MANUAL, _MANUAL, True),
        (_MANUAL, _AUTOMATIC, False),
        (_AUTOMATIC, _MANUAL, False),
    ],
)
def test_agent_handoff_1_20__verifier__expects_the_selected_startup_text(
    installed: dict[str, object], selected: dict[str, object], valid: bool
) -> None:
    state = _provider()._instruction_state(  # type: ignore[attr-defined]
        f"# Consumer\n\n{_block(installed)}".encode(), selected
    )

    assert state == (True, valid)


def test_agent_handoff_1_20__skill__no_longer_triggers_on_every_session_start() -> None:
    skill = (_payload_dir() / _SKILL).read_text(encoding="utf-8")
    description = next(line for line in skill.splitlines() if line.startswith("description: "))

    assert "starting or closing" not in description
    assert "no injected SessionStart state" in description
    managed = _payload_dir() / "provider-resources/managed/skill.md"
    assert managed.read_text(encoding="utf-8") == skill


def test_agent_handoff_1_20__successor__changes_only_the_declared_surfaces() -> None:
    before, after = _files(_PREDECESSOR_DIR), _files(_payload_dir())
    manifest = load_payload_manifest(_PREDECESSOR_DIR / "payload.toml")
    integrity = validate_payload_integrity(_PREDECESSOR_DIR, manifest)

    assert integrity.aggregate_digest.value == _PREDECESSOR_DIGEST
    assert after.keys() == before.keys()
    assert {
        relative
        for relative in before
        if after[relative].read_bytes() != before[relative].read_bytes()
    } == _SUCCESSOR_CHANGES
