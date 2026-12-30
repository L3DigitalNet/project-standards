"""Render, inspect, author, verify, and migrate immutable Agent Handoff payload data."""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import posixpath
import re
import tomllib
from collections.abc import Iterator, Mapping
from typing import cast
from urllib.parse import unquote


def _table(value: object, *, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return cast("Mapping[str, object]", value)


def _string_list(value: object, *, name: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a string array")
    values = cast("list[object] | tuple[object, ...]", value)
    if not all(isinstance(item, str) for item in values):
        raise ValueError(f"{name} must be a string array")
    return tuple(cast("list[str] | tuple[str, ...]", values))


def _config(request: Mapping[str, object]) -> Mapping[str, object]:
    return _table(request.get("config"), name="config")


def _snapshots(request: Mapping[str, object]) -> Mapping[str, object]:
    return _table(request.get("snapshots"), name="snapshots")


def _harnesses(config: Mapping[str, object]) -> frozenset[str]:
    raw = config.get("harnesses")
    if not isinstance(raw, (list, tuple)):
        raise ValueError("config.harnesses must be a string array")
    raw_values = cast("list[object] | tuple[object, ...]", raw)
    if not all(isinstance(item, str) for item in raw_values):
        raise ValueError("config.harnesses must be a string array")
    values = frozenset(cast("list[str] | tuple[str, ...]", raw))
    if not values.issubset({"claude-code", "codex"}):
        raise ValueError("config.harnesses contains an unsupported harness")
    return values


def _active(config: Mapping[str, object], harness: str) -> bool:
    return config.get("startup") == "automatic" and harness in _harnesses(config)


HOOK_FILENAME = "session-start"
HOOK_TARGET = f".agents/hooks/agent-handoff/{HOOK_FILENAME}"


def _session_start_command(hook: str) -> str:
    """Return the launcher command for the compiled SessionStart hook.

    1.10 replaced the Python hook with a native executable, and this function
    lost its reason to be complicated. Through 1.9 it emitted an interpreter
    probe — try `python3`, fall back to `uv run`, else fail — because the hook
    was a script and the harness could not be told which interpreter to use. A
    consumer whose first `python3` was a policy rejection shim got exit 1 before
    the hook ran, and no managed registration could fix it (issue #138).

    What remains is a quoted path. The command still goes through the harness's
    shell form, which is what expands `${CLAUDE_PROJECT_DIR}` and evaluates the
    Codex `git rev-parse` substitution; `/bin/sh` is not a runtime dependency in
    the sense that mattered, since the failure class was interpreter *selection*,
    not shell availability. Nothing on PATH is consulted to start the hook.
    """
    return f'"{hook}"'


def _instructions(config: Mapping[str, object]) -> str:
    """Render the managed instruction block for the selected startup profile.

    Every session loads this text, so it holds only what an agent needs before the
    skill is open (issue #309). With automatic startup the hook has already injected
    the state, so sending the agent to the skill at startup would load 8.5 KB for
    nothing. The fallback sentence covers a hook that did not run: Codex skips a new
    or changed hook until the user trusts it.
    """
    if config.get("startup") == "automatic":
        body = (
            "SessionStart injects the handoff state; do not reread it. If a session starts "
            "without it, read `docs/handoff/state.md`. Use the repo-local `agent-handoff` "
            "skill at closeout and when recording durable facts. "
        )
    else:
        body = "Use the repo-local `agent-handoff` skill at session startup and closeout. "
    return (
        "<!-- prettier-ignore-start -->\n\n"
        "<!-- BEGIN project-standards:agent-handoff -->\n"
        "<!-- markdownlint-disable MD025 -->\n"
        "# Agent Handoff\n\n"
        f"{body}"
        "Keep project knowledge inside this repository and store credential references "
        "only, never values.\n"
        "<!-- markdownlint-enable MD025 -->\n"
        "<!-- END project-standards:agent-handoff -->\n\n"
        "<!-- prettier-ignore-end -->\n"
    )


def _claude(config: Mapping[str, object]) -> dict[str, object]:
    """Render the Claude Code registration in shell form (issues #122, #124).

    `args` is a spawn-mode selector in this schema, not a value: present — even
    empty — it routes the entry to `posix_spawn` with `command` as a literal
    executable, and absent it hands `command` to a shell. 1.1 through 1.7 carried
    `args: []` harmlessly because `command` was a bare script path; 1.8 made the
    two fields contradict and the hook never ran.

    1.10's command is a single quoted path, which would survive exec form — but
    the path is written with `${CLAUDE_PROJECT_DIR}`, and only shell form expands
    it. Omitting `args` therefore remains deliberate, for a different reason than
    in 1.8/1.9: not to run a wrapper script, but to get variable expansion.

    Rejected: exec form with the project directory resolved at render time. It
    would hardcode one consumer's absolute path into a managed artifact whose
    bytes are shared across checkouts, and the digest would differ per machine.
    """
    if not _active(config, "claude-code"):
        return {
            "hooks": {"SessionStart": [{"matcher": "startup|resume|clear|compact", "hooks": []}]}
        }
    return {
        "hooks": {
            "SessionStart": [
                {
                    "matcher": "startup|resume|clear|compact",
                    "hooks": [
                        {
                            "type": "command",
                            "command": _session_start_command(
                                "${CLAUDE_PROJECT_DIR}/.agents/hooks/agent-handoff/session-start"
                            ),
                            "timeout": 10,
                            "statusMessage": "Loading agent handoff state...",
                        }
                    ],
                }
            ]
        }
    }


def _codex(config: Mapping[str, object]) -> str:
    command = _session_start_command(
        "$(git rev-parse --show-toplevel)/.agents/hooks/agent-handoff/session-start"
    )
    return (
        "[[hooks.SessionStart]]\n"
        'matcher = "startup|resume|clear|compact"\n'
        "[[hooks.SessionStart.hooks]]\n"
        'type = "command"\n'
        f"command = {json.dumps(command)}\n"
        "timeout = 10\n"
        'statusMessage = "Loading agent handoff state..."\n'
    )


def run_render_semantic(
    request: Mapping[str, object], _resources: Mapping[str, bytes]
) -> dict[str, str]:
    """Render one bounded integration from the selected startup profile."""
    config = _config(request)
    planned = _table(
        _table(_snapshots(request).get("planned_contribution"), name="planned contribution"),
        name="planned contribution",
    )
    target = planned.get("target")
    adapter = planned.get("adapter")
    scope = planned.get("scope")
    if adapter == "markdown-block" and scope == "block:agent-handoff":
        return {"content": _instructions(config)}
    if adapter == "jsonc" and target == ".claude/settings.json":
        return {"content": json.dumps(_claude(config), separators=(",", ":"))}
    if (
        adapter == "toml"
        and target == ".codex/config.toml"
        and scope == "keyed-set:/hooks/SessionStart#matcher=startup|resume|clear|compact"
    ):
        return {"content": _codex(config)}
    raise ValueError("unsupported Agent Handoff semantic contribution")


def _finding(
    code: str,
    path: str,
    identity: str,
    message: str,
    hint: str,
    *,
    severity: str = "error",
    locus: str | None = None,
    line: int | None = None,
) -> dict[str, object]:
    """Build one findings-schema entry; `line` is 1-based when the rule locates one."""
    return {
        "code": code,
        "severity": severity,
        "path": path,
        "identity": identity,
        "message": message,
        "hint": hint,
        "line": line,
        "locus": locus,
    }


def _digest(content: bytes) -> str:
    return f"sha256:{hashlib.sha256(content).hexdigest()}"


# The two harness roots: Codex reads `.agents/skills/`, Claude Code reads only
# `.claude/skills/` (issue #170). Most skill files install into both as
# byte-identical copies, but which roots a given file reaches, and which harness
# selection it needs, are per-unit facts — see `_SKILL_UNITS` below.
_SKILL_ROOTS = (".agents/skills/agent-handoff", ".claude/skills/agent-handoff")

# Root scoping per unit. `SKILL.md` is installed into both roots from one source;
# `agents/openai.yaml` is Codex's own companion format that Claude Code has never
# read, so 1.15 declares it under `.agents/` only and only for a Codex-selecting
# consumer (issue #175). Scoping is a per-unit field rather than a check against the
# resource id, because an id-string special case is invisible to the next unit that
# needs the same treatment and silently wrong if an id is ever renamed.
_BOTH_ROOTS: tuple[str, ...] = _SKILL_ROOTS
_AGENTS_ROOT_ONLY: tuple[str, ...] = (_SKILL_ROOTS[0],)

# One skill file per row, keyed by its path relative to a skill root: (payload
# provider-resource id holding the expected bytes, harness that must be selected for
# the file to materialize, roots the payload installs it into). The resource id is
# shared across a unit's copies — every copy compares against the same packaged
# bytes, which is what makes an accidental divergence between the trees a reported
# finding rather than an invisible one.
#
# Restating the paths per root was rejected: the payload already pairs each target
# against one source and one digest, and a second literal table is exactly how one
# root silently loses drift coverage when a later version adds a skill file.
_SKILL_UNITS: tuple[tuple[str, str, str | None, tuple[str, ...]], ...] = (
    ("SKILL.md", "skill", None, _BOTH_ROOTS),
    ("agents/openai.yaml", "skill-openai", "codex", _AGENTS_ROOT_ONLY),
)

# Cross-file contract: expanding `_SKILL_UNITS` over each row's own roots must equal
# the skill `[[artifacts]]` set in this version's payload.toml, and each row's gate
# must match that artifact's `when_any` harness predicate. A target demanded here
# that the payload never installs fails every reconcile of a correct consumer with
# AH-DRIFT and then CP-VERIFY, which is how the 1.15 `.claude/` openai.yaml copy
# blocked the release. `tests/package_contract/test_provider_registry.py` pins the
# equality; `tests/agent_handoff/test_selected_routing.py` proves it end to end.
_SKILL_TARGETS = {
    f"{root}/{relative}": resource_id
    for relative, resource_id, _gate, roots in _SKILL_UNITS
    for root in roots
}

# Targets that exist only for a selected harness, keyed the same way. A target absent
# from this map is unconditional.
_SKILL_HARNESS_GATES = {
    f"{root}/{relative}": gate
    for relative, _resource_id, gate, roots in _SKILL_UNITS
    if gate is not None
    for root in roots
}

_MANAGED = {
    HOOK_TARGET: "hook",
    **_SKILL_TARGETS,
    ".standards/packages/agent-handoff/policy.toml": "policy",
}

_SCAFFOLD_TARGETS = {
    "docs/STATUS.md": "template-status",
    "docs/TODO.md": "template-todo",
    "docs/handoff/architecture.md": "template-architecture",
    "docs/handoff/bugs/.gitkeep": "template-bugs-keep",
    "docs/handoff/conventions.md": "template-conventions",
    "docs/handoff/credentials.md": "template-credentials",
    "docs/handoff/deployed.md": "template-deployed",
    "docs/handoff/sessions/.gitkeep": "template-sessions-keep",
    "docs/handoff/specs-plans.md": "template-specs-plans",
    "docs/handoff/state.md": "template-state",
}

# Every installed copy is independently refreshable: an operator who repairs one
# tree must be able to repair the other, and `run_upgrade` refuses any target
# absent from this map.
_UPGRADE_TARGETS = {target: (resource_id, "0644") for target, resource_id in _SKILL_TARGETS.items()}

_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]*)\)")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})")
_FENCE_CLOSE_RE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[ \t]*$")
_INLINE_CODE_RE = re.compile(r"(`+)(.*?)\1")


def _normalized_link_targets(text: str) -> Iterator[str]:
    """Yield normalized destinations without applying caller-specific filtering."""
    for raw_target in _LINK_RE.findall(text):
        cleaned = raw_target.strip()
        angle_end = cleaned.find(">", 1) if cleaned.startswith("<") else -1
        if angle_end >= 0:
            target = cleaned[1:angle_end]
        else:
            parts = cleaned.split(maxsplit=1)
            target = parts[0] if parts else ""

        # Fragment-only links remain distinct from malformed empty destinations
        # so validation can preserve its existing skip-versus-finding policy.
        if target.startswith("#"):
            yield target
        else:
            yield unquote(target.split("#", maxsplit=1)[0])


def _sanitize_jsonc(source: str) -> str:
    """Return strict-JSON-compatible text without changing string contents.

    Comments and trailing commas are replaced with spaces so parse diagnostics
    retain the source line and column positions. An unterminated block comment
    raises ``JSONDecodeError`` like other malformed JSONC input.
    """
    cleaned = list(source)
    in_string = False
    escaped = False
    index = 0

    while index < len(source):
        character = source[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            index += 1
            continue

        if character == '"':
            in_string = True
            index += 1
            continue
        if not source.startswith("//", index) and not source.startswith("/*", index):
            index += 1
            continue

        comment_start = index
        if source.startswith("//", index):
            comment_end = index + 2
            while comment_end < len(source) and source[comment_end] not in "\r\n":
                comment_end += 1
        else:
            closing = source.find("*/", index + 2)
            if closing == -1:
                raise json.JSONDecodeError("Unterminated block comment", source, comment_start)
            comment_end = closing + 2

        # Whitespace replacement preserves offsets and cannot fuse tokens that
        # were separated by a comment into a different valid JSON token.
        for comment_index in range(comment_start, comment_end):
            if cleaned[comment_index] not in "\r\n":
                cleaned[comment_index] = " "
        index = comment_end

    in_string = False
    escaped = False
    for index, character in enumerate(cleaned):
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
            continue
        if character != ",":
            continue

        previous = index - 1
        while previous >= 0 and cleaned[previous] in " \t\r\n":
            previous -= 1
        following = index + 1
        while following < len(cleaned) and cleaned[following] in " \t\r\n":
            following += 1
        if (
            previous >= 0
            and cleaned[previous] not in "{[,:"
            and following < len(cleaned)
            and cleaned[following] in "}]"
        ):
            cleaned[index] = " "

    return "".join(cleaned)


def _masked_structural_view(text: str) -> str:
    """Mask fenced code while preserving character and newline offsets."""
    out: list[str] = []
    fence: str | None = None
    for line in text.splitlines(keepends=True):
        masked = fence is not None
        if fence is not None:
            if line.endswith("\r\n"):
                close_line = line[:-2]
            elif line.endswith(("\r", "\n")):
                close_line = line[:-1]
            else:
                close_line = line
            close = _FENCE_CLOSE_RE.match(close_line)
            if (
                close
                and close.group("fence")[0] == fence[0]
                and len(close.group("fence")) >= len(fence)
            ):
                fence = None
        elif opener := _FENCE_RE.match(line):
            fence = opener.group("fence")
            masked = True
        out.append("".join(char if char in "\r\n" else " " for char in line) if masked else line)
    return "".join(out)


def _managed_findings(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> list[dict[str, object]]:
    snapshots = _snapshots(request)
    config = _config(request)
    findings: list[dict[str, object]] = []
    for path, resource_id in _MANAGED.items():
        state = snapshots.get(path)
        observed: Mapping[str, object] = (
            _table(cast("Mapping[str, object]", state), name=path)
            if isinstance(state, Mapping)
            else {}
        )
        gate = _SKILL_HARNESS_GATES.get(path)
        if gate is not None and gate not in _harnesses(config):
            # The payload gates this target on a harness the consumer did not select,
            # so no reconcile installs it and demanding its bytes would fail a correct
            # tree. A file left behind by an earlier profile still has to be reported:
            # silence here would let a stale Codex companion survive a switch away
            # from Codex with every check green.
            if observed.get("kind") != "missing" and observed:
                findings.append(
                    _finding(
                        "AH-PROFILE-DRIFT",
                        path,
                        resource_id,
                        "managed skill file exists for an unselected harness",
                        "reconcile the selected Agent Handoff profile",
                    )
                )
            continue
        if resource_id == "hook" and config.get("startup") != "automatic":
            if observed.get("kind") != "missing" and observed:
                findings.append(
                    _finding(
                        "AH-PROFILE-DRIFT",
                        path,
                        resource_id,
                        "automatic startup hook exists for an inactive profile",
                        "reconcile the selected Agent Handoff profile",
                    )
                )
            continue
        if resource_id == "hook":
            # 1.10 ships the launcher as a compiled binary delivered straight from the
            # payload, so — unlike every other managed target here — there is no second
            # copy of its bytes among `resources` to compare against. Content integrity
            # is the control plane's job: the artifact's `digest` in payload.toml is
            # what reconcile and drift-check enforce. What stays provider-owned is the
            # part the control plane does not model, namely that an active profile's
            # launcher is present and executable.
            if observed.get("kind") != "regular" or observed.get("mode") != "0755":
                findings.append(
                    _finding(
                        "AH-DRIFT",
                        path,
                        resource_id,
                        "the managed SessionStart launcher is missing or not executable",
                        "reconcile the selected Agent Handoff package",
                    )
                )
            continue
        expected = resources.get(resource_id)
        if expected is None or (
            observed.get("kind") != "regular" or observed.get("content_digest") != _digest(expected)
        ):
            findings.append(
                _finding(
                    "AH-DRIFT",
                    path,
                    resource_id,
                    "managed Agent Handoff bytes differ from the selected payload",
                    "reconcile the selected Agent Handoff package",
                )
            )
    return findings


def _snapshot_content(snapshots: Mapping[str, object], path: str) -> bytes | None:
    raw = snapshots.get(path)
    if not isinstance(raw, Mapping):
        return None
    state = cast("Mapping[str, object]", raw)
    encoded = state.get("content_base64")
    if state.get("kind") != "regular" or not isinstance(encoded, str):
        return None
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError:
        return None


_MANAGED_BEGIN_RE = re.compile(r"^<!-- BEGIN project-standards:([^ ]+) -->$")
_MANAGED_END_RE = re.compile(r"^<!-- END project-standards:([^ ]+) -->$")
_MANAGED_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_PRETTIER_START = "<!-- prettier-ignore-start -->"
_PRETTIER_END = "<!-- prettier-ignore-end -->"
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _markdown_lines(text: str) -> tuple[tuple[str, int, int, bool], ...]:
    """Return physical Markdown lines with bounds and top-level status."""
    result: list[tuple[str, int, int, bool]] = []
    offset = 0
    fence: str | None = None
    segments = text.split("\n")
    for index, segment in enumerate(segments):
        physical = segment if index == len(segments) - 1 else f"{segment}\n"
        if not physical:
            break
        code = physical.rstrip("\r\n")
        match = _FENCE_RE.match(code)
        top_level = fence is None
        if match is not None:
            marker = match.group("fence")
            if fence is None:
                fence = marker[0]
                top_level = False
            elif marker[0] == fence:
                fence = None
                top_level = False
        result.append((code, offset, offset + len(physical), top_level))
        offset += len(physical)
    return tuple(result)


def _managed_envelopes(
    content: bytes,
) -> tuple[str, tuple[tuple[str, int, int, int, int], ...]] | None:
    """Parse exact formatter-stable managed envelopes, failing closed on ambiguity."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = _markdown_lines(text)
    blocks: list[tuple[str, int, int, int, int]] = []
    consumed: set[int] = set()
    index = 0
    while index < len(lines):
        line, start, _, top_level = lines[index]
        begin = _MANAGED_BEGIN_RE.fullmatch(line) if top_level else None
        end = _MANAGED_END_RE.fullmatch(line) if top_level else None
        contains_syntax = (
            ("<!--" in line and "project-standards:" in line)
            or _PRETTIER_START in line
            or _PRETTIER_END in line
        )
        if (
            top_level
            and contains_syntax
            and line not in {_PRETTIER_START, _PRETTIER_END}
            and begin is None
            and end is None
        ):
            return None
        if not top_level or line != _PRETTIER_START:
            index += 1
            continue
        if index > 0 and lines[index - 1][0].strip():
            return None
        if index + 2 >= len(lines) or lines[index + 1][0].strip():
            return None
        begin = _MANAGED_BEGIN_RE.fullmatch(lines[index + 2][0])
        if begin is None or not lines[index + 2][3]:
            return None
        block_id = begin.group(1)
        if _MANAGED_ID_RE.fullmatch(block_id) is None:
            return None
        end_index = index + 3
        while end_index < len(lines):
            candidate, _, _, candidate_top_level = lines[end_index]
            if candidate_top_level and _MANAGED_BEGIN_RE.fullmatch(candidate) is not None:
                return None
            ending = _MANAGED_END_RE.fullmatch(candidate) if candidate_top_level else None
            if ending is not None:
                if ending.group(1) != block_id:
                    return None
                break
            if candidate_top_level and candidate in {_PRETTIER_START, _PRETTIER_END}:
                return None
            end_index += 1
        if end_index >= len(lines):
            return None
        if end_index + 2 >= len(lines) or lines[end_index + 1][0].strip():
            return None
        if lines[end_index + 2][0] != _PRETTIER_END or not lines[end_index + 2][3]:
            return None
        consumed.update({index, index + 2, end_index, end_index + 2})
        blocks.append(
            (
                block_id,
                lines[index + 2][2],
                lines[end_index][1],
                start,
                lines[end_index + 2][2],
            )
        )
        index = end_index + 3
    for line_index, (line, _, _, top_level) in enumerate(lines):
        if not top_level or line_index in consumed:
            continue
        if (
            line in {_PRETTIER_START, _PRETTIER_END}
            or _MANAGED_BEGIN_RE.fullmatch(line) is not None
            or _MANAGED_END_RE.fullmatch(line) is not None
        ):
            return None
    identifiers = [block[0] for block in blocks]
    if len(identifiers) != len(set(identifiers)):
        return None
    return text, tuple(blocks)


def _authenticated_envelope_bytes(
    snapshots: Mapping[str, object], path: str, content: bytes
) -> int:
    """Count only exact envelopes authenticated by unique Markdown lock units."""
    parsed = _managed_envelopes(content)
    raw_units = snapshots.get("managed_markdown_units")
    if parsed is None or not isinstance(raw_units, (list, tuple)):
        return 0
    locked: set[tuple[str, str, str]] = set()
    identities: set[tuple[str, str]] = set()
    for raw_unit in cast("list[object] | tuple[object, ...]", raw_units):
        if not isinstance(raw_unit, Mapping):
            return 0
        unit = cast("Mapping[str, object]", raw_unit)
        target = unit.get("target")
        adapter = unit.get("adapter")
        scope = unit.get("scope")
        digest = unit.get("semantic_digest")
        if (
            not isinstance(target, str)
            or adapter != "markdown-block"
            or not isinstance(scope, str)
            or not scope.startswith("block:")
            or _MANAGED_ID_RE.fullmatch(scope.removeprefix("block:")) is None
            or not isinstance(digest, str)
            or _DIGEST_RE.fullmatch(digest) is None
        ):
            return 0
        identity = (target, scope)
        if identity in identities:
            return 0
        identities.add(identity)
        locked.add((target, scope, digest))

    text, blocks = parsed
    authenticated = 0
    for block_id, body_start, body_end, envelope_start, envelope_end in blocks:
        body = text[body_start:body_end].encode("utf-8").replace(b"\r\n", b"\n")
        if (path, f"block:{block_id}", _digest(body)) not in locked:
            continue
        authenticated += len(text[envelope_start:envelope_end].encode("utf-8"))
    return authenticated


def _policy(resources: Mapping[str, bytes]) -> Mapping[str, object]:
    raw = resources.get("policy")
    if raw is None:
        raise ValueError("validation provider is missing its immutable policy")
    try:
        return _table(tomllib.loads(raw.decode("utf-8")), name="policy")
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError("validation policy is invalid") from exc


def _layout_findings(
    snapshots: Mapping[str, object], policy: Mapping[str, object]
) -> list[dict[str, object]]:
    paths = _table(policy.get("paths"), name="policy.paths")
    required = _string_list(paths.get("required"), name="policy required paths")
    findings: list[dict[str, object]] = []
    for path in required:
        raw = snapshots.get(path)
        observed: Mapping[str, object] = (
            cast("Mapping[str, object]", raw) if isinstance(raw, Mapping) else {}
        )
        expected_kind = "directory" if path.endswith(("/sessions", "/bugs")) else "regular"
        if observed.get("kind") == expected_kind:
            continue
        code = {
            "docs/STATUS.md": "AH-LAYOUT-STATUS-MISSING",
            "docs/TODO.md": "AH-LAYOUT-TODO-MISSING",
            "docs/handoff/state.md": "AH-LAYOUT-STATE-MISSING",
        }.get(path, "AH-LAYOUT-PATH-MISSING")
        findings.append(
            _finding(
                code,
                path,
                "layout",
                "required Agent Handoff path is missing",
                "reconcile or scaffold the required path",
            )
        )
    return findings


_BULLET = re.compile(r"^\s*[-*+]\s+(?:\[[ xX]\]\s+)?\S")


def _sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line.removeprefix("## ").strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return sections


def _bullets(lines: list[str]) -> list[str]:
    return [line.strip() for line in lines if _BULLET.match(line)]


def _table_lines(lines: list[str]) -> list[str]:
    result: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if cells and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            continue
        result.append(stripped)
    return result


def _entry_size(lines: list[str]) -> int:
    """Measure a section entry, discarding blank and fence-masked lines.

    Fenced examples are exempt from every other shape rule, so charging their
    characters to the entry budget would penalize a rule that shows its command.
    `_masked_structural_view` preserves line length, so masked lines arrive here
    as whitespace and are dropped alongside genuinely blank ones. Dropping them
    also drops their separator newlines, so a long masked example cannot consume
    the budget one newline at a time.
    """
    return len("\n".join(line for line in lines if line.strip()))


def _paragraphs(lines: list[str]) -> list[str]:
    result: list[str] = []
    in_fence = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if (
            not stripped
            or in_fence
            or stripped.startswith(("#", "|", "<!--"))
            or stripped.endswith("-->")
            or _BULLET.match(line)
        ):
            continue
        result.append(stripped)
    return result


def _integer(rules: Mapping[str, object], key: str) -> int | None:
    value = rules.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"policy {key} must be a positive integer")
    return value


def _shape_messages(
    text: str,
    rules: Mapping[str, object],
    defaults: Mapping[str, object],
    blocked_phrases: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    messages: list[str] = []
    advisory: list[str] = []
    structural = _masked_structural_view(text)
    sections = _sections(structural)
    headings = [line[3:].strip() for line in structural.splitlines() if line.startswith("## ")]
    required = _string_list(rules.get("required_sections", []), name="required sections")
    order = _string_list(rules.get("required_order", []), name="required order")
    allowed = _string_list(rules.get("allowed_sections", []), name="allowed sections")
    for section in required:
        if section not in sections:
            messages.append(f"missing required section: {section}")
    if order:
        positions = [headings.index(section) for section in order if section in headings]
        if len(positions) != len(order) or positions != sorted(positions):
            messages.append("required section order is invalid")
    if allowed:
        messages.extend(
            f"invalid section: {section}" for section in sections if section not in allowed
        )

    bullet_limit = _integer(rules, "max_bullet_chars") or _integer(defaults, "max_bullet_chars")
    paragraph_limit = _integer(rules, "max_paragraph_chars") or _integer(
        defaults, "max_paragraph_chars"
    )
    max_bullets = _integer(rules, "max_bullets_per_section")
    for section, lines in sections.items():
        bullets = _bullets(lines)
        if max_bullets is not None and len(bullets) > max_bullets:
            messages.append(f"section {section} exceeds its bullet count")
        if bullet_limit is not None and any(len(bullet) > bullet_limit for bullet in bullets):
            messages.append(f"section {section} contains an overlong bullet")
        if rules.get("forbid_paragraphs") is True and _paragraphs(lines):
            messages.append(f"paragraph not allowed in section {section}")
    if paragraph_limit is not None and any(
        len(paragraph) > paragraph_limit for paragraph in _paragraphs(structural.splitlines())
    ):
        messages.append("document contains an overlong paragraph")

    target_bytes = _integer(rules, "target_bytes")
    if target_bytes is not None and len(text.encode()) > target_bytes:
        advisory.append("target bytes exceeded")
    hard_cap = _integer(rules, "hard_byte_cap")
    if hard_cap is not None and len(text.encode()) > hard_cap:
        messages.append("hard byte cap exceeded")
    target_lines = _integer(rules, "target_lines")
    if target_lines is not None and len(text.splitlines()) > target_lines:
        advisory.append("target lines exceeded")
    if rules.get("require_quick_reference") is True and not any(
        section.casefold() == "quick reference" for section in sections
    ):
        messages.append("missing Quick Reference")
    if rules.get("require_tables_or_bullets") is True:
        lines = structural.splitlines()
        if not _bullets(lines) and not _table_lines(lines):
            messages.append("document requires tables or bullets")
    if rules.get("forbid_changelog") is True and re.search(
        r"(?im)^#{1,6}\s+changelog\b", structural
    ):
        messages.append("changelog section is not allowed")
    if rules.get("forbid_narrative_history") is True and re.search(
        r"(?im)^#{1,6}\s+(?:history|changelog)\b", structural
    ):
        messages.append("narrative history section is not allowed")

    summary_limit = _integer(rules, "max_rule_summary_chars")
    if summary_limit is not None:
        for line in _table_lines(structural.splitlines()):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) >= 2 and cells[0].isdigit() and len(cells[1]) > summary_limit:
                messages.append("rule summary is too long")
    entry_limit = _integer(rules, "max_entry_chars")
    if entry_limit is not None:
        for section, lines in sections.items():
            if section == "Quick Reference":
                continue
            size = _entry_size(lines)
            if size > entry_limit:
                # Sizes and limits are bounded measures and may be reported; the
                # section name is consumer-authored text and must not appear.
                messages.append(f"section entry has {size} chars; max {entry_limit}")
    row_limit = _integer(rules, "row_max_chars")
    headline_limit = _integer(rules, "headline_max_words")
    if row_limit is not None or headline_limit is not None:
        # Row and headline caps describe table rows only; prose below the table is
        # governed by the paragraph and bullet rules. Scanning every line made the
        # session-log caps unsatisfiable for an append-only record.
        for stripped in _table_lines(structural.splitlines()):
            if row_limit is not None and len(stripped) > row_limit:
                messages.append("row is too long")
            if headline_limit is not None:
                cells = [cell.strip() for cell in stripped.strip("|").split("|")]
                headline = cells[1] if stripped.startswith("|") and len(cells) >= 2 else stripped
                if len(headline.split()) > headline_limit:
                    messages.append("headline is too long")
    lowered = text.casefold()
    messages.extend(
        f"blocked phrase: {phrase}" for phrase in blocked_phrases if phrase.casefold() in lowered
    )
    return messages, advisory


def _shape_findings(
    snapshots: Mapping[str, object], policy: Mapping[str, object]
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    budgets = _table(policy.get("budgets"), name="policy.budgets")
    for path, raw_budget in budgets.items():
        if not isinstance(raw_budget, Mapping) or path == "hook-output":
            continue
        content = _snapshot_content(snapshots, path)
        if content is None:
            continue
        budget = cast("Mapping[str, object]", raw_budget)
        cap = _integer(budget, "cap")
        target = _integer(budget, "target")
        fatal = budget.get("fatal") is True
        measured = len(content) - _authenticated_envelope_bytes(snapshots, path, content)
        if cap is not None and measured > cap:
            findings.append(
                _finding(
                    "AH-SIZE-CAP",
                    path,
                    "size",
                    f"document exceeds {cap} byte hard cap by {measured - cap} bytes",
                    "move durable detail to a lazy handoff document",
                    severity="error" if fatal else "warning",
                    locus="byte budget",
                )
            )
        elif target is not None and measured > target:
            findings.append(
                _finding(
                    "AH-SIZE-TARGET",
                    path,
                    "size",
                    f"document exceeds {target} byte target",
                    "condense eager content when practical",
                    severity="warning",
                    locus="byte budget",
                )
            )

    shape = _table(policy.get("shape"), name="policy.shape")
    defaults = _table(shape.get("defaults"), name="policy.shape.defaults")
    blocked = _table(shape.get("blocked_phrases"), name="policy.shape.blocked_phrases")
    phrases = _string_list(blocked.get("phrases"), name="blocked phrases")
    documents = _table(shape.get("documents"), name="policy.shape.documents")
    for pattern, raw_rules in documents.items():
        if not isinstance(raw_rules, Mapping):
            raise ValueError("policy document rules must be objects")
        rules = cast("Mapping[str, object]", raw_rules)
        targets = [path for path in snapshots if fnmatch.fnmatchcase(path, pattern)]
        if not targets and rules.get("required") is True:
            findings.append(
                _finding(
                    "AH-SHAPE-MISSING",
                    pattern,
                    "shape",
                    "required shaped document is missing",
                    "reconcile or scaffold the required document",
                    severity="error" if rules.get("severity") == "fatal" else "warning",
                )
            )
        for path in sorted(targets):
            content = _snapshot_content(snapshots, path)
            if content is None:
                continue
            try:
                text = content.decode("utf-8")
            except UnicodeDecodeError:
                messages, advisory = ["document is not valid UTF-8"], []
            else:
                messages, advisory = _shape_messages(text, rules, defaults, phrases)
            severity = "error" if rules.get("severity") == "fatal" else "warning"
            findings.extend(
                _finding(
                    "AH-SHAPE",
                    path,
                    "shape",
                    message,
                    "condense the document or move detail to a lazy handoff file",
                    severity=severity,
                )
                for message in messages
            )
            findings.extend(
                _finding(
                    "AH-SHAPE",
                    path,
                    "shape",
                    message,
                    "condense the document when practical",
                    severity="warning",
                )
                for message in advisory
            )
    return findings


def _credential_findings(
    snapshots: Mapping[str, object], policy: Mapping[str, object]
) -> list[dict[str, object]]:
    credentials = _table(policy.get("credentials"), name="policy.credentials")
    headers = credentials.get("private_key_headers", [])
    patterns = credentials.get("access_key_patterns", [])
    labels = credentials.get("blocked_assignment_labels", [])
    prefixes = credentials.get("allowed_reference_prefixes", [])
    allowed = credentials.get("allowed_reference_values", [])
    if not all(
        isinstance(values, list) for values in (headers, patterns, labels, prefixes, allowed)
    ):
        raise ValueError("credential policy arrays are invalid")
    findings: list[dict[str, object]] = []
    assignment = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s*[:=]\s*(.+?)\s*$")
    blocked = {
        cast(str, item).casefold().replace("-", "_") for item in cast("list[object]", labels)
    }
    for path in sorted(snapshots):
        if not path.startswith("docs/"):
            continue
        content = _snapshot_content(snapshots, path)
        if content is None:
            continue
        text = content.decode("utf-8", errors="replace")
        # fix(#94): scan line by line and report each hit with its coordinate.
        # 1.6 collapsed a whole document into one line-less finding, so an operator
        # was told the document held credential-shaped material with nothing to look
        # at; the reporter of #94 blamed the wrong line and worked around a defect
        # that was not there. The header and access-key rules move into this loop
        # for the same reason -- their patterns are single-line, so per-line
        # matching is equivalent detection with a usable location.
        for number, line in enumerate(text.splitlines(), start=1):
            message = _credential_rule(
                line,
                assignment=assignment,
                blocked=blocked,
                headers=cast("list[object]", headers),
                patterns=cast("list[object]", patterns),
                prefixes=cast("list[object]", prefixes),
                allowed=cast("list[object]", allowed),
            )
            if message is None:
                continue
            findings.append(
                _finding(
                    "AH-SECRET-LITERAL",
                    path,
                    "credentials",
                    message,
                    "replace the value with a credential reference",
                    locus="credentials",
                    line=number,
                )
            )
    return findings


# fix(#94): a right-hand side that ACQUIRES a credential at runtime stores none.
# Only `$( ... )` was tolerated before, and then incidentally -- "$" is an allowed
# reference prefix -- so the backtick form was reported as literal material even
# though it is the same shell construct. Backticks are also how Markdown writes an
# inline code span, which is how an author naturally quotes a reference in prose;
# the engine's `_is_reference` already strips them, so the provider not stripping
# them was a second, silent divergence.
#
# Two boundaries keep the exemption from becoming a laundering path:
#   * a span with a single token is a quoted VALUE, not a command, so `abc123`
#     falls through to the reference policy below and stays flagged;
#   * a command-shaped span counts only when one of its tokens itself passes the
#     reference policy. A genuine retrieval names its source
#     (`bao kv get ... secret/apps/x`, `credential-helper read env:CRED`);
#     `printf '%s' 'literal'` and `echo literal` name nothing, so they are a
#     secret written as a command argument and must stay flagged.
_COMMAND_SUBSTITUTION = re.compile(r"\A(?:\$\((?P<paren>.*)\)|`(?P<span>.*)`)\Z", re.DOTALL)


def _names_a_reference(value: str, *, prefixes: list[object], allowed: list[object]) -> bool:
    """Return whether one token or value is a credential reference under the policy."""
    normalized = value.strip().strip("\"'`")
    return normalized in allowed or any(
        normalized.startswith(cast(str, prefix)) for prefix in prefixes
    )


def _acquires_at_runtime(value: str, *, prefixes: list[object], allowed: list[object]) -> bool:
    """Return whether a quote-stripped assignment value retrieves a named credential."""
    match = _COMMAND_SUBSTITUTION.fullmatch(value)
    if match is None:
        return False
    if match.group("paren") is not None:
        return True
    tokens = cast(str, match.group("span")).split()
    if len(tokens) < 2:
        # Single token: not a command invocation. The caller applies the
        # reference policy to it, unchanged.
        return False
    return any(_names_a_reference(token, prefixes=prefixes, allowed=allowed) for token in tokens)


def _credential_rule(
    line: str,
    *,
    assignment: re.Pattern[str],
    blocked: set[str],
    headers: list[object],
    patterns: list[object],
    prefixes: list[object],
    allowed: list[object],
) -> str | None:
    """Classify one line, returning finding prose that never echoes matched bytes.

    First match wins so a line yields at most one finding. Returning `None` means
    the line is clean: either no rule applies, or the value is a reference or a
    runtime acquisition rather than stored material.
    """
    if any(cast(str, header) in line for header in headers):
        return "line contains a private-key header"
    if any(re.search(cast(str, pattern), line) is not None for pattern in patterns):
        return "line contains an access-key pattern"
    match = assignment.match(line)
    if match is None or match.group(1).casefold().replace("-", "_") not in blocked:
        return None
    value = match.group(2).strip().strip("'\"")
    if _acquires_at_runtime(value, prefixes=prefixes, allowed=allowed):
        return None
    # A code span quotes the value; the reference policy decides what it quotes.
    if _names_a_reference(value, prefixes=prefixes, allowed=allowed):
        return None
    return "line assigns credential-shaped literal material to a blocked label"


def _reference_text(text: str) -> str:
    visible: list[str] = []
    fence_character: str | None = None
    fence_length = 0
    for line in text.splitlines(keepends=True):
        marker = _FENCE_RE.match(line)
        if fence_character is not None:
            if marker is not None:
                fence = marker.group("fence")
                if fence[0] == fence_character and len(fence) >= fence_length:
                    fence_character = None
                    fence_length = 0
            visible.append("\n" if line.endswith("\n") else "")
            continue
        if marker is not None:
            fence = marker.group("fence")
            fence_character = fence[0]
            fence_length = len(fence)
            visible.append("\n" if line.endswith("\n") else "")
            continue
        if line.startswith(("    ", "\t")):
            visible.append("\n" if line.endswith("\n") else "")
            continue
        visible.append(_INLINE_CODE_RE.sub("", line))
    return "".join(visible)


def _reference_findings(
    snapshots: Mapping[str, object], policy: Mapping[str, object]
) -> list[dict[str, object]]:
    paths = _table(policy.get("paths"), name="policy.paths")
    required = _string_list(paths.get("required"), name="policy required paths")
    sources = {path for path in required if path.endswith(".md")}
    sources.update(
        path
        for path in snapshots
        if re.fullmatch(r"docs/handoff/(?:sessions|bugs)/[^/]+\.md", path)
    )
    findings: list[dict[str, object]] = []
    for source in sorted(sources):
        content = _snapshot_content(snapshots, source)
        if content is None:
            continue
        text = content.decode("utf-8", errors="replace")
        for target in _normalized_link_targets(_reference_text(text)):
            if "://" in target or target.startswith(("mailto:", "#")):
                continue
            exists = False
            if target:
                candidates = (
                    posixpath.normpath(target),
                    posixpath.normpath(posixpath.join(posixpath.dirname(source), target)),
                )
                for candidate in candidates:
                    if candidate.startswith(("../", "/")) or candidate in {"..", "."}:
                        continue
                    state = snapshots.get(candidate)
                    observed = (
                        cast("Mapping[str, object]", state) if isinstance(state, Mapping) else None
                    )
                    if observed is not None and observed.get("kind") in {
                        "regular",
                        "directory",
                    }:
                        exists = True
                        break
            if not exists:
                findings.append(
                    _finding(
                        "AH-REFERENCE-MISSING",
                        source,
                        "Markdown link",
                        "local Markdown link target is missing or outside the repository",
                        "repair the link or add the contained repository target",
                        locus=f"Markdown link: {target}",
                    )
                )
    return findings


def _has_active_session_group(value: object) -> bool:
    if not isinstance(value, (list, tuple)):
        return False
    for raw in cast("list[object] | tuple[object, ...]", value):
        if not isinstance(raw, Mapping):
            continue
        group = cast("Mapping[str, object]", raw)
        hooks = group.get("hooks")
        if not isinstance(hooks, (list, tuple)):
            continue
        hook_items = cast("list[object] | tuple[object, ...]", hooks)
        if len(hook_items) != 1:
            continue
        hook_raw = hook_items[0]
        if not isinstance(hook_raw, Mapping):
            continue
        hook = cast("Mapping[str, object]", hook_raw)
        command = hook.get("command")
        if (
            group.get("matcher") == "startup|resume|clear|compact"
            and hook.get("type") == "command"
            and isinstance(command, str)
            and HOOK_TARGET in command
            and hook.get("timeout") == 10
            and hook.get("statusMessage") == "Loading agent handoff state..."
        ):
            return True
    return False


def _session_group_state(content: bytes | None, *, kind: str) -> tuple[bool, bool]:
    if content is None:
        return False, False
    marker = b"startup|resume|clear|compact"
    try:
        if kind == "claude":
            parsed = _table(
                cast(
                    object,
                    json.loads(_sanitize_jsonc(content.decode("utf-8-sig"))),
                ),
                name="Claude settings",
            )
            hooks = _table(parsed.get("hooks"), name="Claude hooks")
        else:
            parsed = _table(tomllib.loads(content.decode("utf-8")), name="Codex config")
            hooks = _table(parsed.get("hooks"), name="Codex hooks")
        groups = hooks.get("SessionStart")
    except TypeError, ValueError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return marker in content, False
    if not isinstance(groups, (list, tuple)):
        return marker in content, False
    items = cast("list[object] | tuple[object, ...]", groups)
    owned: list[Mapping[str, object]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        group = cast("Mapping[str, object]", item)
        if group.get("matcher") == "startup|resume|clear|compact":
            owned.append(group)
    return bool(owned), len(owned) == 1 and _has_active_session_group(items)


def _instruction_state(content: bytes | None, config: Mapping[str, object]) -> tuple[bool, bool]:
    if content is None:
        return False, False
    begin = b"<!-- BEGIN project-standards:agent-handoff -->"
    end = b"<!-- END project-standards:agent-handoff -->"
    present = begin in content or end in content
    expected = _instructions(config).encode("utf-8")
    valid = (
        content.count(begin) == 1
        and content.count(end) == 1
        and content.find(begin) < content.find(end)
        and expected in content
    )
    return present, valid


def _integration_findings(
    request: Mapping[str, object], snapshots: Mapping[str, object]
) -> list[dict[str, object]]:
    config = _config(request)
    harnesses = _harnesses(config)
    # The control plane sends this key only when the repository set
    # `instruction_files = "agents-md"`. Every harness then reads AGENTS.md, so any
    # selected harness makes it active and a block left in CLAUDE.md is stale
    # (ADR 0032). The hook registrations below follow the harness in both modes.
    agents_only = snapshots.get("instruction_files") == "agents-md"
    units = (
        (
            "AGENTS.md",
            "block:agent-handoff",
            "AH-INSTRUCTIONS-INVALID",
            config.get("startup") == "manual"
            or "codex" in harnesses
            or (agents_only and bool(harnesses)),
            "markdown",
        ),
        (
            "CLAUDE.md",
            "block:agent-handoff",
            "AH-INSTRUCTIONS-INVALID",
            "claude-code" in harnesses and not agents_only,
            "markdown",
        ),
        (
            ".claude/settings.json",
            "keyed-set:/hooks/SessionStart#matcher=startup|resume|clear|compact",
            "AH-CLAUDE-CONFIG-INVALID",
            "claude-code" in harnesses,
            "claude",
        ),
        (
            ".codex/config.toml",
            "keyed-set:/hooks/SessionStart#matcher=startup|resume|clear|compact",
            "AH-CODEX-CONFIG-INVALID",
            "codex" in harnesses,
            "codex",
        ),
    )
    locked = snapshots.get("managed_units", ())
    locked_items = (
        cast("list[object] | tuple[object, ...]", locked)
        if isinstance(locked, (list, tuple))
        else ()
    )
    locked_keys = {
        (unit.get("target"), unit.get("scope"))
        for item in locked_items
        if isinstance(item, Mapping)
        for unit in (cast("Mapping[str, object]", item),)
    }
    findings: list[dict[str, object]] = []
    for path, scope, code, active, kind in units:
        content = _snapshot_content(snapshots, path)
        present, valid = (
            _instruction_state(content, config)
            if kind == "markdown"
            else _session_group_state(content, kind=kind)
        )
        if not active and present:
            findings.append(
                _finding(
                    "AH-PROFILE-DRIFT",
                    path,
                    scope,
                    "inactive Agent Handoff profile unit remains installed",
                    "reconcile the selected Agent Handoff profile",
                )
            )
        elif active and (not valid or (path, scope) not in locked_keys):
            findings.append(
                _finding(
                    code,
                    path,
                    scope,
                    "selected Agent Handoff integration is missing or malformed",
                    "reconcile the selected Agent Handoff package",
                )
            )
    return findings


def run_validate(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> dict[str, object]:
    """Validate repository layout, policy, managed bytes, and selected integrations."""
    snapshots = _snapshots(request)
    policy = _policy(resources)
    findings = _managed_findings(request, resources)
    findings.extend(_layout_findings(snapshots, policy))
    shape = _shape_findings(snapshots, policy)
    if _config(request).get("contract_version") == "1.0":
        # Contract 1.0 predates fatal document-shape enforcement. Preserve its
        # diagnostics as advisory until the consumer explicitly selects 1.1.
        shape = [
            {**finding, "severity": "warning"} if finding.get("code") == "AH-SHAPE" else finding
            for finding in shape
        ]
    findings.extend(shape)
    findings.extend(_reference_findings(snapshots, policy))
    findings.extend(_credential_findings(snapshots, policy))
    findings.extend(_integration_findings(request, snapshots))
    return {"findings": findings}


def run_verify(request: Mapping[str, object], resources: Mapping[str, bytes]) -> dict[str, object]:
    """Verify post-apply managed bytes and lock-bound semantic integrations."""
    snapshots = _snapshots(request)
    findings = _managed_findings(request, resources)
    findings.extend(_integration_findings(request, snapshots))
    return {"findings": findings}


def run_drift_check(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> dict[str, object]:
    """Report standard-owned artifact and semantic integration drift."""
    return run_verify(request, resources)


def _thaw(value: object) -> object:
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        return {str(key): _thaw(item) for key, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        sequence = cast("list[object] | tuple[object, ...]", value)
        return [_thaw(item) for item in sequence]
    return value


def run_extract(request: Mapping[str, object], _resources: Mapping[str, bytes]) -> dict[str, str]:
    """Return deterministic read-only legacy evidence supplied by the caller snapshot."""
    evidence = _snapshots(request).get("legacy_evidence", {})
    return {"content": json.dumps(_thaw(evidence), sort_keys=True, separators=(",", ":")) + "\n"}


def _mutation(
    request: Mapping[str, object], authoring: Mapping[str, object], content: bytes
) -> dict[str, object]:
    target = authoring.get("target")
    kind = authoring.get("kind")
    precondition = authoring.get("precondition_digest")
    mode = authoring.get("mode")
    if not isinstance(target, str) or kind not in {"missing", "regular"}:
        raise ValueError("authoring snapshot omitted a safe target state")
    if not isinstance(precondition, str) or not (isinstance(mode, str) or mode is None):
        raise ValueError("authoring snapshot omitted precondition or mode")
    action: dict[str, object] = {
        "kind": "create" if kind == "missing" else "update",
        "target": target,
        "adapter": "whole-file",
        "scope": "$file",
        "summary": f"write Agent Handoff content to {target}",
        "precondition_digest": precondition,
        "content_base64": base64.b64encode(content).decode("ascii"),
        "content_digest": _digest(content),
        "mode": mode,
    }
    return {
        "schema_version": "1.0",
        "standard_id": "agent-handoff",
        "version": str(request.get("version")),
        "actions": [action],
    }


def _authoring_content(
    request: Mapping[str, object],
    resources: Mapping[str, bytes],
    allowed: Mapping[str, str],
) -> tuple[Mapping[str, object], bytes]:
    authoring = _table(_snapshots(request).get("authoring"), name="authoring")
    target = authoring.get("target")
    resource_id = authoring.get("resource_id")
    if not isinstance(target, str) or allowed.get(target) != resource_id:
        raise ValueError("authoring target is not bound to the selected payload resource")
    if not isinstance(resource_id, str) or resource_id not in resources:
        raise ValueError("authoring snapshot selected an unavailable payload resource")
    return authoring, resources[resource_id]


def run_scaffold(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> dict[str, object]:
    """Return a typed create-only knowledge scaffold plan for one authorized target."""
    authoring, content = _authoring_content(request, resources, _SCAFFOLD_TARGETS)
    if (
        authoring.get("kind") != "missing"
        or authoring.get("overwrite") is not False
        or authoring.get("mode") is not None
    ):
        raise ValueError("knowledge scaffolds are create-only")
    return _mutation(request, authoring, content)


def run_upgrade(request: Mapping[str, object], resources: Mapping[str, bytes]) -> dict[str, object]:
    """Return a typed refresh plan for one verified standard-owned target."""
    allowed = {target: resource for target, (resource, _mode) in _UPGRADE_TARGETS.items()}
    authoring, content = _authoring_content(request, resources, allowed)
    target = cast(str, authoring.get("target"))
    expected_mode = _UPGRADE_TARGETS[target][1]
    if authoring.get("kind") != "regular" or authoring.get("overwrite") is not True:
        raise ValueError("upgrade requires explicit verified overwrite authorization")
    if authoring.get("mode") != expected_mode:
        raise ValueError("upgrade mode does not match the selected managed target")
    return _mutation(request, authoring, content)


_CLAIMS = {
    "legacy-instructions": ("managed", "remove"),
    "legacy-codex-hook": ("managed", "remove"),
    "legacy-project-config": ("managed", "preserve"),
    "legacy-package-lock": ("package-lock", "import-lock"),
}


def run_migrate(
    request: Mapping[str, object], _resources: Mapping[str, bytes]
) -> dict[str, object]:
    """Import exact V4 profile and ownership evidence into central desired state."""
    snapshots = _snapshots(request)
    legacy = _table(snapshots.get("legacy_config"), name="legacy config")
    namespace = _table(legacy.get("agent_handoff"), name="legacy agent_handoff config")
    config: dict[str, object] = {}
    recognized: list[str] = []
    mapping = {
        "version": "contract_version",
        "startup": "startup",
        "harnesses": "harnesses",
    }
    for old, current in mapping.items():
        if old in namespace:
            value = namespace[old]
            config[current] = (
                list(cast("list[object] | tuple[object, ...]", value))
                if isinstance(value, (list, tuple))
                else value
            )
            recognized.append(f"/agent_handoff/{old}")

    signatures = _table(snapshots.get("legacy_signatures"), name="legacy signatures")
    claims: list[dict[str, object]] = []
    findings: list[dict[str, object]] = []
    for signature_id, (ownership, disposition) in _CLAIMS.items():
        raw = signatures.get(signature_id)
        if not isinstance(raw, Mapping):
            continue
        for target, state in cast("Mapping[str, object]", raw).items():
            if not isinstance(state, Mapping):
                continue
            observed_state = cast("Mapping[str, object]", state)
            digest = observed_state.get("digest")
            if not isinstance(digest, str):
                continue
            if observed_state.get("known") is not True:
                findings.append(
                    {
                        "code": "AH-LEGACY-MODIFIED",
                        "severity": "error",
                        "path": target,
                        "identity": signature_id,
                    }
                )
                continue
            claims.append(
                {
                    "signature_id": signature_id,
                    "target": target,
                    "observed_digest": digest,
                    "ownership": ownership,
                    "disposition": disposition,
                }
            )
    claims.sort(key=lambda item: (str(item["signature_id"]).encode(), str(item["target"]).encode()))
    findings.sort(key=lambda item: (str(item["path"]).encode(), str(item["identity"]).encode()))
    return {
        "schema_version": "1.0",
        "package": {
            "standard_id": "agent-handoff",
            "version": str(request.get("version")),
            "selector": "latest",
            "config": config,
            "recognized_settings": recognized,
        },
        "claims": claims,
        "findings": findings,
    }
