"""Render, validate, verify, drift-check, and refresh GitHub Workflow payload data.

Two of this package's consumer outputs cannot be pinned to a payload digest because
they are rendered from consumer configuration: the bounded Markdown block in the
agent-instruction files, and `.standards/packages/github-workflow/policy.toml`. This
module is the single authority for both shapes, so render and the three findings
operations agree by construction rather than by imitation.

The package deliberately declares no `scaffold` and no `migrate` provider (spec
FR-012): every delivered artifact is `managed`, so ordinary reconcile already owns
each byte, and the family has no legacy predecessor to import. Nothing here opens a
socket or imports a network client — reconcile, drift-check, and upgrade are offline
and deterministic (spec C-002, NFR-004).
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping
from typing import cast

# The two harness roots: Codex reads `.agents/skills/`, Claude Code reads only
# `.claude/skills/` (issue #170). Most skill files install into both as
# byte-identical copies, but which roots a given file reaches is per-unit — see
# `_SKILL_UNITS` below. `.agents/` stays first so its artifact ids keep their
# unsuffixed payload names.
_SKILL_ROOTS = (".agents/skills/github-workflow", ".claude/skills/github-workflow")

# The skill reads the policy from this exact path and the tool defaults to it
# (`internal/ghworkflow/cli` DefaultPolicyPath), so the three must move together.
_POLICY_TARGET = ".standards/packages/github-workflow/policy.toml"

# The file the removed `ledger` subcommand generated in consumer repositories through
# payload 1.4. It was never a payload artifact (spec DR-003 keeps it outside the digests
# and outside drift-check), which is exactly why nothing detects it after the upgrade:
# reconcile does not know the path and drift-check is not looking at it. The upgrade
# provider reports it instead of removing it — deleting a file the consumer may have
# committed deliberately is not a decision this package gets to make.
_LEDGER_TARGET = "docs/GH-WORKFLOWS.md"
_BLOCK_MARKER = "github-workflow"
_BLOCK_SCOPE = f"block:{_BLOCK_MARKER}"

_PRETTIER_START = "<!-- prettier-ignore-start -->"
_PRETTIER_END = "<!-- prettier-ignore-end -->"
_BLOCK_BEGIN = f"<!-- BEGIN project-standards:{_BLOCK_MARKER} -->"
_BLOCK_END = f"<!-- END project-standards:{_BLOCK_MARKER} -->"

_SUPPORTED_HARNESSES = frozenset({"claude-code", "codex"})

# Root scoping per unit. Almost every skill file is installed into both harness
# roots as byte-identical copies; `agents/openai.yaml` is Codex's own companion
# format that Claude Code has never read, so from 1.5 it is declared under `.agents/` only
# (issue #175). Scoping is a per-unit field rather than a check against the artifact
# id, because an id-string special case is invisible to the next unit that needs the
# same treatment and silently wrong if an id is ever renamed.
_BOTH_ROOTS: tuple[str, ...] = _SKILL_ROOTS
_AGENTS_ROOT_ONLY: tuple[str, ...] = (_SKILL_ROOTS[0],)

# One skill file per row, keyed by its path relative to a skill root: (payload
# artifact id, required mode, harness that must be selected for it to materialize,
# roots the payload installs it into).
# The mode is asserted only where the payload pins one — an ordinary artifact
# inherits the consumer umask, so demanding `0644` would report drift on a
# legitimate `0664` tree.
_SKILL_UNITS: tuple[tuple[str, str, str | None, str | None, tuple[str, ...]], ...] = (
    ("SKILL.md", "skill", None, None, _BOTH_ROOTS),
    ("agents/openai.yaml", "skill-openai", None, "codex", _AGENTS_ROOT_ONLY),
    ("bin/gh-workflow", "tool-binary", "0755", None, _BOTH_ROOTS),
    ("references/field-vocabulary.md", "reference-field-vocabulary", None, None, _BOTH_ROOTS),
    ("references/issue-structure.md", "reference-issue-structure", None, None, _BOTH_ROOTS),
    ("references/org-schema.yaml", "reference-org-schema", None, None, _BOTH_ROOTS),
    ("references/pr-standard.md", "reference-pr-standard", None, None, _BOTH_ROOTS),
    ("references/review-checklist.md", "reference-review-checklist", None, None, _BOTH_ROOTS),
    ("references/summary-format.md", "reference-summary-format", None, None, _BOTH_ROOTS),
)


def _artifact_id(base: str, root: str) -> str:
    """Return the payload artifact id for one skill unit under one root.

    Mirrors the payload's own naming: the `.agents/` copy keeps the original id and
    the `.claude/` copy carries a `-claude` suffix. Where a unit is installed into
    both roots the two copies share a source and a digest, so the ids are the only
    thing distinguishing them in a finding.
    """
    return base if root == _SKILL_ROOTS[0] else f"{base}-claude"


# Every whole-file artifact, keyed by its consumer target. Expanded from the unit
# table rather than restated per root: a second literal table is precisely how one
# tree silently loses drift coverage when a later version adds a skill file, and
# mode and harness gating must stay identical across a pair or the copies diverge in
# ways no single-tree check can see.
#
# Cross-file contract: expanding `_SKILL_UNITS` over each row's own roots must equal
# the skill `[[artifacts]]` set in this version's payload.toml. A root claimed here
# that the payload does not declare makes every reconcile of a correct consumer tree
# fail GHW-DRIFT on a file nothing ever installs, which is how the 1.5 `.claude/`
# openai.yaml row blocked the release. `tests/package_contract/
# test_provider_registry.py` pins the equality for every advertised payload at once,
# so the check survives a cut that copies this table forward unread (issue #196).
_ARTIFACTS: dict[str, tuple[str, str | None, str | None]] = {
    f"{root}/{relative}": (_artifact_id(identity, root), mode, gate)
    for relative, identity, mode, gate, roots in _SKILL_UNITS
    for root in roots
}

# Harness → (instruction file, payload contribution id) in the default mode, where Codex
# reads AGENTS.md and Claude Code reads CLAUDE.md; a harness the consumer did not select
# receives nothing. `_expected_blocks` applies the repository's `instruction_files` choice.
_BLOCKS: dict[str, tuple[str, str]] = {
    "claude-code": ("CLAUDE.md", "claude-instructions"),
    "codex": ("AGENTS.md", "agents-instructions"),
}


def _table(value: object, *, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return cast("Mapping[str, object]", value)


def _config(request: Mapping[str, object]) -> Mapping[str, object]:
    return _table(request.get("config"), name="config")


def _snapshots(request: Mapping[str, object]) -> Mapping[str, object]:
    return _table(request.get("snapshots"), name="snapshots")


def _version(request: Mapping[str, object]) -> str:
    version = request.get("version")
    if not isinstance(version, str) or not version:
        raise ValueError("request omitted the package version")
    return version


def _harnesses(config: Mapping[str, object]) -> frozenset[str]:
    raw = config.get("harnesses")
    if not isinstance(raw, (list, tuple)):
        raise ValueError("config.harnesses must be a string array")
    values = cast("list[object] | tuple[object, ...]", raw)
    if not all(isinstance(item, str) for item in values):
        raise ValueError("config.harnesses must be a string array")
    selected = frozenset(cast("list[str] | tuple[str, ...]", values))
    if not selected or not selected.issubset(_SUPPORTED_HARNESSES):
        raise ValueError("config.harnesses contains an unsupported harness")
    return selected


def _organization(config: Mapping[str, object]) -> str:
    """Return the configured login, refusing anything outside GitHub's alphabet.

    This is a containment boundary, not a convenience check. The value is
    interpolated into a TOML string and into Markdown prose, and the tool later
    interpolates it into an API request path; the tool's own reader refuses quotes,
    backslashes, and non-login characters, so a value that would produce a policy
    file the tool cannot parse is rejected here, while rendering, rather than
    written and discovered at audit time.

    The grammar must match `ghapi.ValidateLogin` in the shipped Go binary exactly,
    because that function is what refuses the rendered file. Through 1.8 this check
    was the weaker of the two: it omitted the doubled-hyphen rule, so `a--b` rendered
    a `policy.toml` the packaged tool then refused on every `Load`, and reconcile
    reported success on a configuration no subcommand could use.
    """
    value = config.get("organization")
    if not isinstance(value, str) or not value:
        raise ValueError("config.organization must be a nonempty string")
    if len(value) > 39 or value.startswith("-") or value.endswith("-") or "--" in value:
        raise ValueError("config.organization is not a valid GitHub login")
    if not all(
        character.isascii() and (character.isalnum() or character == "-") for character in value
    ):
        raise ValueError("config.organization is not a valid GitHub login")
    return value


def _digest(content: bytes) -> str:
    return f"sha256:{hashlib.sha256(content).hexdigest()}"


def _block_body(organization: str) -> str:
    """Return the block's inner content: the routing table and the binding rules.

    This is the only package-owned text a delegated worker is guaranteed to see,
    because harnesses inject AGENTS.md and CLAUDE.md into every session including
    subagents. The 2026-08 session-corpus review measured 48% of observed mutations
    happening in delegated workers, 14 of 15 of which loaded no guidance at all and
    routed from rules embedded in their briefs. That is why the routing table lives
    here and not only in SKILL.md: routing is what survives delegation, and the
    invariants alone did not stop workers reinventing raw `gh` calls.

    From 1.7 the block carries the complete high-frequency contract (FR-007): the
    routing table, operator-sufficient authority, the admission rule, the three-way
    governing-work declaration, terminal pairing, the standing prohibitions, and the
    finding-disposition rule. What stays out is still deliberate — flag tables, field
    vocabularies, issue-body headings, exit codes, the T0 predicate itself, and the
    summary and receipt layouts — because every session in a consuming repository pays
    for this text whether or not GitHub work is in scope, and each omitted item is
    either recoverable from the binary's own refusals or needed only after a judgment
    call that has already sent the agent to SKILL.md.

    1.9 replaces the two-class admission bullet with the four `Workflow-Admission`
    classes, the handoff path set, and the mixed-commit rule (ADR 0031 D2, issue #218).
    The block is the only surface a delegated worker is guaranteed to read, so the
    exempt paths are enumerated here rather than left to pr-standard.md.

    The byte length varies with the organization login, so a test asserts a ceiling
    rather than an equality, and NFR-003 holds that ceiling at 2,400 bytes. Paying for
    the admission classes inside it displaced content rather than raising it: the
    former `Wait for CI` row is gone, since it was the one route that mutates nothing
    and costs at most one extra call when forgotten, and SKILL.md's routing table still
    carries it. 1.12 names `land` in the merge row and drops the subcommand count, which
    had gone stale twice (issue #299); the package tests compare the subcommands named
    here with SKILL.md's table and the binary's help. Measured 2,398 B at a 39-character
    login (GitHub's maximum), so prose added here without removing prose will exceed the
    ceiling.
    """
    return (
        "<!-- markdownlint-disable MD025 -->\n"
        "# GitHub Workflow\n"
        "\n"
        f"This repository's work belongs to the `{organization}` organization. Route "
        "every GitHub work-state action through this table; every row is a "
        "`gh-workflow` subcommand unless it says raw `gh`. Load the `github-workflow` "
        "skill for triage, a schema audit, T0 or relationship judgment, or rare "
        "recovery.\n"
        "\n"
        "| Action | Command |\n"
        "| --- | --- |\n"
        "| Create a typed issue | `new --type T --title S [--field Name=Value]` |\n"
        "| Set fields or Issue Type | `set --issue N [--type T] [--field Name=Value]` |\n"
        "| Close or reopen an issue | `close --issue N --as done\\|dropped` / `reopen "
        "--issue N --workflow V` |\n"
        "| Check or read an issue or PR | `check`/`receipt --issue N` or `--pr N`; "
        "`check --pr N --through PHASE` |\n"
        "| Summary / schema audit | `summary` / `audit` |\n"
        "| Open a draft PR | raw `gh pr create --draft --body-file PATH` |\n"
        "| Ready, then merge | `ready --pr N` / `merge --pr N [--method M] [--auto]`; "
        "both: `land --pr N` |\n"
        "| Close an open Final unmerged | `close --pr N --as OUTCOME --reason S` |\n"
        "| Classify admission | `admission --branch B [--offline]` |\n"
        "\n"
        "All accept `--output human|json`; the binary is at "
        "`.agents/skills/github-workflow/bin/gh-workflow` and its `.claude/` twin; "
        "its refusals name valid values. These rules bind even if the skill was "
        "never loaded:\n"
        "\n"
        "- An operator instruction is sufficient authority for the action it names. You "
        "author acceptance criteria and admit work to `Ready`; open state never implies "
        "it.\n"
        "- Every commit on a governed branch carries one `Workflow-Admission` trailer: "
        "`T0` (trivial prose repair, no "
        "protected surface), `PR #N` (written by `merge`), `handoff` (touches only "
        "`docs/handoff/**`, `docs/STATUS.md`, `docs/TODO.md`), or `release`. A commit "
        "mixing handoff and other paths is not handoff: like all other work it starts "
        "as a draft PR declaring `Final: #N`, `Supporting: #N`, or `Standalone` under "
        "`## Governing work`.\n"
        "- Keep terminal state paired: `Done` closes as completed, `Dropped` as not "
        "planned; reopen returns a nonterminal `Workflow` value.\n"
        "- Never create shadow state labels, mutate organization schema, or bypass "
        "live enforcement.\n"
        "- A related finding you can address this session needs no issue: fix it here "
        "when this repository owns it, file it against the owning upstream "
        "repository, ask the operator only if it needs its own session.\n"
        "\n"
        "<!-- markdownlint-enable MD025 -->\n"
    )


def _block_document(organization: str) -> str:
    """Wrap the block body in the exact envelope the Markdown adapter parses.

    The control plane does not hand a bare fragment to the adapter: it calls
    `inspect()` on whatever a render provider returns and requires the declared scope
    to be found inside it, so the provider must emit a complete document — Prettier
    range markers, managed begin/end markers, and the blank lines between them. The
    adapter re-emits this same envelope when it writes the consumer file, so any
    drift in this shape becomes an unparseable managed block rather than a diff.
    """
    return (
        f"{_PRETTIER_START}\n"
        "\n"
        f"{_BLOCK_BEGIN}\n"
        f"{_block_body(organization)}"
        f"{_BLOCK_END}\n"
        "\n"
        f"{_PRETTIER_END}\n"
    )


# The admission options ADR 0031 D1 adds, with the defaults `config.schema.json`
# declares. Every one is a scalar because the tool parses `policy.toml` with a bounded
# reader that accepts only comments, table headers, and double-quoted assignments; a
# list or an inline table here would need the Go parser changed in the same cut.
#
# The empty defaults are meaningful, not placeholders: no `integration_branch` is the
# two-branch topology, and no `admission_floor` classifies the whole history.
_ADMISSION_OPTIONS: tuple[tuple[str, str], ...] = (
    ("integration_branch", ""),
    ("release_subject_prefix", ""),
    ("admission_floor", ""),
    ("handoff_admission", "agent-handoff"),
)


# The longest admission value the policy template will carry. It is a shape guard, not
# a git limit: `config.schema.json` pins the same bound, and this copy holds when a
# caller hands the provider an effective config the schema never saw.
_MAX_ADMISSION_LENGTH = 255


def _admission_values(config: Mapping[str, object]) -> dict[str, str]:
    """Return each admission option as the string the policy template interpolates.

    Refuses anything but bounded, printable, single-line text. The rendered
    `policy.toml` is a double-quoted TOML assignment, so a quote or a backslash would
    make it parse as something else, and a newline or a control character would make it
    not parse at all — a defect the consumer would meet on every `Load` of the file,
    long after the render that wrote it. Refusing here fails the render instead.
    """
    values: dict[str, str] = {}
    for name, default in _ADMISSION_OPTIONS:
        raw = config.get(name, default)
        if not isinstance(raw, str):
            raise ValueError(f"config.{name} must be a string")
        if '"' in raw or "\\" in raw:
            raise ValueError(f"config.{name} may not contain a quote or a backslash")
        # `str.isprintable()` is False for every control character, including the
        # newline and carriage return that would split the assignment, and True for the
        # space a `release_subject_prefix` legitimately contains.
        if not raw.isprintable():
            raise ValueError(f"config.{name} must be printable single-line text")
        if len(raw) > _MAX_ADMISSION_LENGTH:
            raise ValueError(f"config.{name} may not exceed {_MAX_ADMISSION_LENGTH} characters")
        values[name] = raw
    if values["handoff_admission"] not in {"agent-handoff", "none"}:
        raise ValueError("config.handoff_admission must be `agent-handoff` or `none`")
    return values


def _policy_document(
    resources: Mapping[str, bytes], config: Mapping[str, object], version: str
) -> str:
    """Fill the pinned policy template; the payload owns every other byte (DR-002)."""
    template = resources.get("policy-template")
    if template is None:
        raise ValueError("render requires the policy template resource")
    rendered = (
        template.decode("utf-8")
        .replace("@organization@", _organization(config))
        .replace("@package_version@", version)
    )
    for name, value in _admission_values(config).items():
        rendered = rendered.replace(f"@{name}@", value)
    return rendered


def run_render_semantic(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> dict[str, str]:
    """Render one bounded contribution from consumer configuration."""
    config = _config(request)
    planned = _table(_snapshots(request).get("planned_contribution"), name="planned contribution")
    target = planned.get("target")
    adapter = planned.get("adapter")
    scope = planned.get("scope")
    organization = _organization(config)
    if adapter == "markdown-block" and scope == _BLOCK_SCOPE:
        return {"content": _block_document(organization)}
    if adapter == "whole-file" and target == _POLICY_TARGET:
        return {"content": _policy_document(resources, config, _version(request))}
    raise ValueError("unsupported GitHub Workflow semantic contribution")


def _finding(
    code: str,
    path: str,
    identity: str,
    message: str,
    hint: str,
) -> dict[str, object]:
    """Build one findings-schema entry.

    Every rule this package owns reports an exact-byte or presence mismatch against
    an immutable payload, so there is no advisory tier to express and no severity
    parameter to pass. Nothing here locates a line or a locus either: the remedy is
    always to reconcile the whole unit, never to edit one position in it.
    """
    return {
        "code": code,
        "severity": "error",
        "path": path,
        "identity": identity,
        "message": message,
        "hint": hint,
        "line": None,
        "locus": None,
    }


_RECONCILE_HINT = "reconcile the selected GitHub Workflow package"
_PROFILE_HINT = "reconcile after changing the selected harnesses"


def _entry(snapshots: Mapping[str, object], path: str) -> Mapping[str, object]:
    state = snapshots.get(path)
    if not isinstance(state, Mapping):
        return {}
    return _table(cast("Mapping[str, object]", state), name=path)


def _content(entry: Mapping[str, object]) -> bytes | None:
    """Decode a snapshot's captured bytes, when the caller captured any.

    Callers differ on purpose: post-apply verification and the command snapshot both
    carry `content_base64`, while the planner's snapshot carries digests only. Every
    check that needs real bytes therefore degrades to a digest comparison rather than
    inventing content it was not given.
    """
    encoded = entry.get("content_base64")
    if entry.get("kind") != "regular" or not isinstance(encoded, str):
        return None
    try:
        return base64.b64decode(encoded, validate=True)
    except ValueError:
        return None


def _units(snapshots: Mapping[str, object]) -> dict[tuple[str, str], Mapping[str, object]]:
    """Index the caller's lock-bound managed units by (target, scope).

    These are the digests the control plane recorded when it published the package,
    so they are the only expected-byte authority available to a provider: a payload
    path may be declared once, as an artifact source or as a resource but never both,
    so the delivered skill, references, and binary are unreachable as provider
    resources and cannot be re-hashed here.
    """
    raw = snapshots.get("managed_units")
    if not isinstance(raw, (list, tuple)):
        return {}
    indexed: dict[tuple[str, str], Mapping[str, object]] = {}
    for item in cast("list[object] | tuple[object, ...]", raw):
        if not isinstance(item, Mapping):
            continue
        unit = cast("Mapping[str, object]", item)
        target = unit.get("target")
        scope = unit.get("scope")
        if isinstance(target, str) and isinstance(scope, str):
            indexed[(target, scope)] = unit
    return indexed


def _whole_file_findings(
    path: str,
    identity: str,
    entry: Mapping[str, object],
    mode: str | None,
    units: Mapping[tuple[str, str], Mapping[str, object]],
) -> list[dict[str, object]]:
    if entry.get("kind") != "regular":
        return [
            _finding(
                "GHW-DRIFT",
                path,
                identity,
                "managed GitHub Workflow artifact is missing or is not a regular file",
                _RECONCILE_HINT,
            )
        ]
    if mode is not None and entry.get("mode") != mode:
        return [
            _finding(
                "GHW-DRIFT",
                path,
                identity,
                "managed GitHub Workflow artifact does not carry its pinned mode",
                _RECONCILE_HINT,
            )
        ]
    unit = units.get((path, "$file"))
    expected = unit.get("content_digest") if unit is not None else None
    if isinstance(expected, str) and entry.get("content_digest") != expected:
        return [
            _finding(
                "GHW-DRIFT",
                path,
                identity,
                "managed GitHub Workflow bytes differ from the published package",
                _RECONCILE_HINT,
            )
        ]
    return []


def _rendered_findings(
    path: str,
    identity: str,
    entry: Mapping[str, object],
    expected: bytes,
) -> list[dict[str, object]]:
    """Compare one rendered whole-file target against a fresh render of itself."""
    if entry.get("kind") != "regular":
        return [
            _finding(
                "GHW-DRIFT",
                path,
                identity,
                "rendered GitHub Workflow artifact is missing or is not a regular file",
                _RECONCILE_HINT,
            )
        ]
    observed = _content(entry)
    digest = entry.get("content_digest")
    if observed is not None:
        matches = observed == expected
    elif isinstance(digest, str):
        matches = digest == _digest(expected)
    else:
        # The caller captured neither bytes nor a digest for a file it says is
        # regular. Nothing here can distinguish drift from an incomplete snapshot,
        # so stay silent rather than manufacture a finding.
        return []
    if matches:
        return []
    return [
        _finding(
            "GHW-DRIFT",
            path,
            identity,
            "rendered GitHub Workflow artifact does not match the configured package",
            _RECONCILE_HINT,
        )
    ]


def _observed_block(content: bytes) -> str | None:
    """Return the managed block's inner text, or `None` when the file carries none.

    Deliberately a bounded marker scan rather than a Markdown parse: the provider
    only ever answers "is this package's block present and current", and the adapter
    already rejects malformed or duplicated envelopes before a file reaches here.
    """
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    lines = text.replace("\r\n", "\n").split("\n")
    try:
        begin = lines.index(_BLOCK_BEGIN)
        end = lines.index(_BLOCK_END, begin + 1)
    except ValueError:
        return None
    return "".join(f"{line}\n" for line in lines[begin + 1 : end])


def _expected_blocks(
    snapshots: Mapping[str, object], harnesses: frozenset[str]
) -> tuple[tuple[str, str, bool], ...]:
    """Return each instruction file, its contribution id, and whether it holds the block.

    The control plane sends `instruction_files` only when the repository chose
    `agents-md` (ADR 0032). Every harness then reads AGENTS.md, so that file is expected
    whichever harness is selected and a block left in CLAUDE.md is stale.
    """
    agents_only = snapshots.get("instruction_files") == "agents-md"
    return tuple(
        (path, identity, path == "AGENTS.md" if agents_only else harness in harnesses)
        for harness, (path, identity) in _BLOCKS.items()
    )


def _block_findings(
    request: Mapping[str, object],
    harnesses: frozenset[str],
    organization: str,
) -> list[dict[str, object]]:
    snapshots = _snapshots(request)
    units = _units(snapshots)
    expected = _block_body(organization)
    findings: list[dict[str, object]] = []
    for path, identity, selected in _expected_blocks(snapshots, harnesses):
        entry = _entry(snapshots, path)
        observed = _content(entry)
        present = None if observed is None else _observed_block(observed)
        if not selected:
            # A block in an unselected file is stale ownership, not tampering: the
            # consumer dropped the harness, or moved to AGENTS.md alone, and reconcile
            # has not run since.
            if present is not None:
                findings.append(
                    _finding(
                        "GHW-PROFILE-DRIFT",
                        path,
                        identity,
                        "GitHub Workflow block exists in an instruction file the configuration does not select",
                        _PROFILE_HINT,
                    )
                )
            continue
        if observed is None:
            unit = units.get((path, _BLOCK_SCOPE))
            recorded = unit.get("semantic_digest") if unit is not None else None
            if isinstance(recorded, str) and recorded != _digest(expected.encode("utf-8")):
                findings.append(
                    _finding(
                        "GHW-DRIFT",
                        path,
                        identity,
                        "recorded GitHub Workflow block does not match the configured package",
                        _RECONCILE_HINT,
                    )
                )
            continue
        if present != expected:
            findings.append(
                _finding(
                    "GHW-DRIFT",
                    path,
                    identity,
                    "GitHub Workflow block is missing or differs from the configured package",
                    _RECONCILE_HINT,
                )
            )
    return findings


def _findings(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> list[dict[str, object]]:
    """Report every delivered artifact and contribution that is not as published."""
    config = _config(request)
    snapshots = _snapshots(request)
    harnesses = _harnesses(config)
    organization = _organization(config)
    units = _units(snapshots)
    findings: list[dict[str, object]] = []

    for path, (identity, mode, gate) in _ARTIFACTS.items():
        entry = _entry(snapshots, path)
        if gate is not None and gate not in harnesses:
            if entry.get("kind") == "regular":
                findings.append(
                    _finding(
                        "GHW-PROFILE-DRIFT",
                        path,
                        identity,
                        "GitHub Workflow artifact exists for an unselected harness",
                        _PROFILE_HINT,
                    )
                )
            continue
        findings.extend(_whole_file_findings(path, identity, entry, mode, units))

    findings.extend(
        _rendered_findings(
            _POLICY_TARGET,
            "policy",
            _entry(snapshots, _POLICY_TARGET),
            _policy_document(resources, _config(request), _version(request)).encode("utf-8"),
        )
    )
    findings.extend(_block_findings(request, harnesses, organization))
    return findings


def run_validate(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> dict[str, object]:
    """Validate delivered artifacts, rendered policy, and the managed blocks."""
    return {"findings": _findings(request, resources)}


def run_verify(request: Mapping[str, object], resources: Mapping[str, bytes]) -> dict[str, object]:
    """Verify post-apply that every declared unit was published as planned."""
    return {"findings": _findings(request, resources)}


def run_drift_check(
    request: Mapping[str, object], resources: Mapping[str, bytes]
) -> dict[str, object]:
    """Report standard-owned artifact and contribution drift."""
    return {"findings": _findings(request, resources)}


def run_upgrade(request: Mapping[str, object], resources: Mapping[str, bytes]) -> dict[str, object]:
    """Return a typed refresh plan for the rendered consumer policy.

    Upgrade is bounded to `policy.toml` because it is the only delivered file whose
    correct bytes depend on something reconcile cannot copy: the package version and
    the consumer's configured organization. Every other artifact is a verbatim
    payload byte-copy that ordinary reconcile already refreshes, and the managed
    block lives inside a consumer-owned file that no whole-file action may rewrite.
    """
    authoring = _table(_snapshots(request).get("authoring"), name="authoring")
    target = authoring.get("target")
    precondition = authoring.get("precondition_digest")
    mode = authoring.get("mode")
    if target != _POLICY_TARGET:
        raise ValueError("upgrade target is not the rendered GitHub Workflow policy")
    if authoring.get("kind") != "regular" or authoring.get("overwrite") is not True:
        raise ValueError("upgrade requires explicit verified overwrite authorization")
    if not isinstance(precondition, str) or mode is not None:
        raise ValueError("authoring snapshot omitted precondition or pinned an unexpected mode")
    content = _policy_document(resources, _config(request), _version(request)).encode("utf-8")
    action: dict[str, object] = {
        "kind": "update",
        "target": _POLICY_TARGET,
        "adapter": "whole-file",
        "scope": "$file",
        "summary": f"render GitHub Workflow policy to {_POLICY_TARGET}",
        "precondition_digest": precondition,
        "content_base64": base64.b64encode(content).decode("ascii"),
        "content_digest": _digest(content),
        "mode": None,
    }
    return {
        "schema_version": "1.0",
        "standard_id": "github-workflow",
        "version": _version(request),
        "actions": [action],
        "diagnostics": _residual_ledger_diagnostics(_snapshots(request)),
    }


def _residual_ledger_diagnostics(snapshots: Mapping[str, object]) -> list[dict[str, object]]:
    """Report the removed ledger's orphaned file, but only on the evidence of it.

    Through 1.6 this advisory was emitted unconditionally, because the upgrade
    snapshot covers the package's declared targets and `docs/GH-WORKFLOWS.md` was
    never one (spec DR-003), so the provider usually cannot see whether the consumer
    has a copy. That was defensible while 1.5 was the upgrade everyone was taking; at
    1.7 the removal is two versions old and the unconditional warning fires on every
    1.6 → 1.7 upgrade in a repository that never ran `ledger`, which is noise that
    trains operators to skim diagnostics. FR-025 therefore scopes it to its source:
    the notice appears only when the caller actually captured the path as a regular
    file, and the upgrade returns no diagnostics otherwise.

    The guidance a consumer still on 1.4 or earlier needs did not disappear with the
    unconditional notice — `adopt.md` carries the one manual deletion step, which is
    where a consumer performing that jump is already reading.
    """
    if _entry(snapshots, _LEDGER_TARGET).get("kind") != "regular":
        return []
    return [
        {
            "code": "github-workflow.ledger-removed",
            "severity": "warning",
            "path": _LEDGER_TARGET,
            "message": (
                f"{_LEDGER_TARGET} was generated by the `ledger` subcommand, which version "
                "1.5 removed. Nothing regenerates or owns it now: delete it, or keep it "
                "knowing it is a frozen snapshot. Also drop any tooling exclusion configured "
                "for that path. Upgrade never deletes consumer content."
            ),
            "refusal": False,
        }
    ]
