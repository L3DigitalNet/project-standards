"""Author a successor payload version as an edited copy of its predecessor.

Released payload bytes are immutable at every release level: `packages
check-release` classifies any change under an already-advertised
`standards/<family>/versions/<v>/` as forbidden. A fix or a feature is therefore
always cut as a *new* version directory copied from the predecessor, with four
declaration sites moved in lockstep — the copied `payload.toml`, the family
index, the catalog major, and the generated projection and catalog. This module
performs exactly the mechanical half of that procedure; the content edits and
the family landing pages stay with the author.

Two deliberate non-goals, both because a wrong automatic answer here is worse
than no answer:

Stale embedded version references are REPORTED, never rewritten. A successor
copy inherits every string naming the predecessor — provider-input constants,
migration ids and `from` endpoints, schema enums, documentation permalinks — and
only some of them must move. A permalink into the predecessor's own published
documentation, or a migration whose `from` endpoint names the version a consumer
is leaving, is correct history that a blanket substitution would silently
corrupt. The single exception is a migration's `to` endpoint, which the payload
contract requires to name the containing version and which
`_rewrite_payload_manifest` therefore re-points; it is reported as an applied
edit, not left for the author.

Family landing pages (`standards/<family>/README.md`, `agent-summary.md`,
`adopt.md`) are untouched. They are prose mirrors whose "what changed" sections
cannot be generated, and a half-written mirror reads as finished work.

The digest chain runs in one direction and the order below is load-bearing: the
per-resource digests are written into `payload.toml` first, because the
aggregate hashes `payload.toml`'s own bytes along with every declared file. The
aggregate is then computed by `validate_payload_integrity`, the same function
the repository validators use, so a manifest this module writes and a manifest a
human writes are verified by one implementation.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from project_standards.package_contract._write import atomic_write
from project_standards.package_contract.catalog import (
    CatalogRole,
    load_catalog_source,
)
from project_standards.package_contract.diagnostics import PackageContractError
from project_standards.package_contract.family import load_family_manifest
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.paths import PackageVersion, Sha256Digest
from project_standards.package_contract.payload import load_payload_manifest

# One `key = "value"` or `key = 'value'` line. Both TOML single-line string
# forms are matched because the strict loaders accept both: a predecessor whose
# catalog entry reads `role = 'default'` loads fine, and a double-quote-only
# pattern would skip its demotion and leave the catalog with two defaults, which
# `validate_catalog_source` then rejects. Catalog demotion replaces only the
# `value` span, so the quote style, indent, spacing, and any trailing comment
# survive.
_SCALAR = re.compile(
    r"^(?P<indent>[ \t]*)(?P<key>[A-Za-z_][A-Za-z0-9_-]*)\s*=\s*"
    r"(?P<quote>[\"'])(?P<value>(?:(?!(?P=quote)).)*)(?P=quote)"
)
_TABLE_HEADER = re.compile(r"^\s*\[")
# A `[[packages]]` header, optionally followed by a comment. Matching only the
# bare header text let `[[packages]] # note` go unrecognized, which merged that
# entry into the previous block — so a demotion could rewrite a neighbouring
# family's role.
_PACKAGES_HEADER = re.compile(r"^\s*\[\[\s*packages\s*\]\]\s*(?:#.*)?$")
_DIGEST_TABLES = {"[[resources]]": "path", "[[artifacts]]": "source"}
_TEST_FUNCTION = re.compile(r"^def (test_[A-Za-z0-9_]+)\(", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class VersionOccurrence:
    """One line inside the new payload tree that still names the predecessor."""

    path: str
    line: int
    text: str


@dataclass(frozen=True, slots=True)
class CutPlan:
    """Every path and role decision the cut will apply, resolved before any write."""

    root: Path
    standard_id: str
    predecessor: PackageVersion
    successor: PackageVersion
    source_dir: Path
    target_dir: Path
    family_index: Path
    catalog_path: Path
    successor_role: CatalogRole
    predecessor_role: CatalogRole
    predecessor_role_after: CatalogRole
    predecessor_test: Path | None
    scaffold_target: Path | None


@dataclass(frozen=True, slots=True)
class CutResult:
    """What the applied cut wrote, plus the review work it hands back to the author."""

    plan: CutPlan
    aggregate_digest: Sha256Digest
    file_count: int
    occurrences: tuple[VersionOccurrence, ...]
    undecodable: tuple[str, ...]
    repointed_migrations: tuple[str, ...]
    scaffold_written: Path | None


def _family_dir(root: Path, standard_id: str) -> Path:
    directory = root / "standards" / standard_id
    if directory.is_symlink() or not directory.is_dir():
        raise PackageContractError(f"standard family is not a directory: standards/{standard_id}")
    return directory


def _catalog_for(root: Path, standard_id: str, predecessor: PackageVersion) -> Path:
    """Return the one catalog major that advertises the predecessor.

    A family is expected to live in exactly one catalog major. Two majors
    advertising it is a state this writer refuses rather than guesses at: the
    successor would have to be added to both, and which of them takes the new
    default is a release decision, not a mechanical one.
    """
    catalogs = root / "catalogs"
    matches = [
        path
        for path in sorted(catalogs.glob("*.toml"))
        if any(
            entry.id == standard_id and entry.version.value == predecessor.value
            for entry in load_catalog_source(path).packages
        )
    ]
    if not matches:
        raise PackageContractError(f"no catalog major advertises {standard_id}@{predecessor.value}")
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise PackageContractError(
            f"{standard_id}@{predecessor.value} is advertised by several catalog majors: {names}"
        )
    return matches[0]


def _catalog_role(catalog_path: Path, standard_id: str, version: PackageVersion) -> CatalogRole:
    for entry in load_catalog_source(catalog_path).packages:
        if entry.id == standard_id and entry.version.value == version.value:
            return entry.role
    raise PackageContractError(
        f"{standard_id}@{version.value} is not advertised by {catalog_path.name}"
    )


def _test_module_name(standard_id: str, version: PackageVersion) -> str:
    return f"test_{standard_id.replace('-', '_')}_{version.value.replace('.', '_')}.py"


def plan_cut(
    root: Path,
    standard_id: str,
    successor: str,
    *,
    predecessor: str | None = None,
    scaffold_test: bool = False,
) -> CutPlan:
    """Resolve and validate every decision a cut makes, without writing anything.

    Refuses a successor whose version directory already exists, which is the one
    guard that keeps this command from overwriting work in progress or, worse,
    mutating already-released bytes.
    """
    try:
        successor_version = PackageVersion(successor)
    except ValueError as exc:
        raise PackageContractError(
            f"successor version is not canonical MAJOR.MINOR: {successor}"
        ) from exc

    family_dir = _family_dir(root, standard_id)
    manifest = load_family_manifest(family_dir / "standard.toml")
    declared = {entry.version.value: entry.version for entry in manifest.versions}

    if successor_version.value in declared:
        raise PackageContractError(
            f"{standard_id}@{successor_version.value} is already declared in the family index"
        )

    if predecessor is None:
        predecessor_version = max(declared.values(), key=lambda version: version.sort_key)
    elif predecessor in declared:
        predecessor_version = declared[predecessor]
    else:
        raise PackageContractError(
            f"{standard_id}@{predecessor} is not declared in the family index"
        )

    if successor_version.sort_key <= predecessor_version.sort_key:
        raise PackageContractError(
            f"successor {successor_version.value} does not follow "
            f"predecessor {predecessor_version.value}"
        )

    source_dir = family_dir / "versions" / predecessor_version.value
    target_dir = family_dir / "versions" / successor_version.value
    if source_dir.is_symlink() or not source_dir.is_dir():
        raise PackageContractError(f"predecessor payload directory is missing: {source_dir}")
    if target_dir.exists() or target_dir.is_symlink():
        raise PackageContractError(f"successor payload directory already exists: {target_dir}")

    catalog_path = _catalog_for(root, standard_id, predecessor_version)
    if any(
        entry.id == standard_id and entry.version.value == successor_version.value
        for entry in load_catalog_source(catalog_path).packages
    ):
        raise PackageContractError(
            f"{standard_id}@{successor_version.value} is already advertised by {catalog_path.name}"
        )
    predecessor_role = _catalog_role(catalog_path, standard_id, predecessor_version)
    # The successor inherits the predecessor's role, and only a `default`
    # predecessor is demoted. That keeps reference-only and internal families —
    # which have no default at all — from acquiring one as a side effect of a cut.
    successor_role = predecessor_role
    predecessor_role_after = (
        CatalogRole.RETAINED if predecessor_role is CatalogRole.DEFAULT else predecessor_role
    )

    tests_dir = root / "tests" / "package_contract"
    predecessor_test = tests_dir / _test_module_name(standard_id, predecessor_version)
    scaffold_target = tests_dir / _test_module_name(standard_id, successor_version)
    # `is_symlink()` as well as `exists()`: a dangling symlink reports
    # `exists() == False`, and `atomic_write` would then silently replace a link
    # this command did not create.
    if scaffold_test and (scaffold_target.exists() or scaffold_target.is_symlink()):
        raise PackageContractError(f"scaffold target already exists: {scaffold_target}")

    return CutPlan(
        root=root,
        standard_id=standard_id,
        predecessor=predecessor_version,
        successor=successor_version,
        source_dir=source_dir,
        target_dir=target_dir,
        family_index=family_dir / "standard.toml",
        catalog_path=catalog_path,
        successor_role=successor_role,
        predecessor_role=predecessor_role,
        predecessor_role_after=predecessor_role_after,
        predecessor_test=predecessor_test if predecessor_test.is_file() else None,
        scaffold_target=scaffold_target if scaffold_test else None,
    )


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _rewrite_payload_manifest(plan: CutPlan) -> tuple[str, ...]:
    """Stamp the successor version, re-digest every declared file, re-point migrations.

    Returns the migration ids whose `to` endpoint was moved onto the successor.

    Edits the manifest as text rather than re-serializing the parsed model: the
    checked-in manifests carry comments and a hand-chosen layout that a
    round-trip through the strict model would erase, and a cut whose diff is the
    whole file hides the content edits a reviewer is looking for.

    Migration `to` endpoints are the one embedded version reference this module
    does rewrite, because the payload contract admits exactly one value: every
    migration must connect to its containing payload version, so a copied
    `to = "package:<predecessor>"` produces a manifest that does not load at all.
    `from` endpoints are left alone — they name the versions a consumer is
    migrating away from, which the cut does not change — and so are migration
    ids, which routinely spell a version but are opaque to the contract; both
    surface in the predecessor-reference report instead.
    """
    manifest_path = plan.target_dir / "payload.toml"
    lines = manifest_path.read_text(encoding="utf-8").splitlines()
    header = ""
    file_key: str | None = None
    migration_id: str | None = None
    pending_digest: int | None = None
    replacements: dict[int, str] = {}
    repointed: list[str] = []

    def resolve(block_end: int) -> None:
        if pending_digest is None:
            return
        if file_key is None:
            raise PackageContractError(
                f"payload manifest declares a digest with no source path near line {block_end}"
            )
        target = plan.target_dir / file_key
        if not target.is_file():
            raise PackageContractError(f"declared payload file is missing: {file_key}")
        declaration = _SCALAR.match(lines[pending_digest])
        if declaration is None:  # pragma: no cover - the index came from this same match
            raise PackageContractError("payload manifest digest line could not be re-read")
        replacements[pending_digest] = (
            f'{declaration.group("indent")}digest = "{_sha256_of(target)}"'
        )

    for index, line in enumerate(lines):
        if _TABLE_HEADER.match(line):
            resolve(index)
            header, file_key, pending_digest = line.strip(), None, None
            migration_id = None
            continue
        match = _SCALAR.match(line)
        if match is None:
            continue
        key, value = match.group("key"), match.group("value")
        if header == "[payload]" and key == "version":
            replacements[index] = f'{match.group("indent")}version = "{plan.successor.value}"'
        elif header == "[[migrations]]":
            if key == "id":
                migration_id = value
            elif key == "to" and value == f"package:{plan.predecessor.value}":
                replacements[index] = (
                    f'{match.group("indent")}to = "package:{plan.successor.value}"'
                )
                repointed.append(migration_id or f"line {index + 1}")
        elif header in _DIGEST_TABLES:
            if key == _DIGEST_TABLES[header]:
                file_key = value
            elif key == "digest":
                pending_digest = index
    resolve(len(lines))

    for index, text in replacements.items():
        lines[index] = text
    atomic_write(manifest_path, ("\n".join(lines) + "\n").encode("utf-8"))

    written = load_payload_manifest(manifest_path)
    if written.payload.version.value != plan.successor.value:
        raise PackageContractError(
            "payload manifest did not take the successor version; "
            "its [payload] table may declare version unconventionally"
        )
    return tuple(repointed)


def _append_version_entry(plan: CutPlan, digest: Sha256Digest) -> None:
    text = plan.family_index.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    entry = (
        "\n[[versions]]\n"
        f'version = "{plan.successor.value}"\n'
        f'payload = "versions/{plan.successor.value}/payload.toml"\n'
        f'digest = "{digest.value}"\n'
    )
    atomic_write(plan.family_index, (text + entry).encode("utf-8"))


def _catalog_package_key(entry: object) -> tuple[str, str]:
    if not isinstance(entry, dict):
        raise PackageContractError("catalog [[packages]] entry is not a table")
    table = cast("dict[str, object]", entry)
    return str(table.get("id")), str(table.get("version"))


def _verify_catalog_edit(plan: CutPlan, before: str, after: str, digest: Sha256Digest) -> None:
    """Refuse an edited catalog that does not mean exactly what the cut intends.

    The textual edit below preserves layout but cannot see TOML semantics: a
    quoted key (`"role" = "default"`) escapes the line matcher, and an
    unrecognized header would merge two entries. Rather than chase every TOML
    spelling, the edited text is parsed and compared with the original: the
    only permitted differences are the predecessor's role moving to its planned
    value and the successor entry appearing, and every other entry — in every
    family — must be unchanged.
    """
    try:
        old = tomllib.loads(before)
        new = tomllib.loads(after)
    except tomllib.TOMLDecodeError as exc:
        raise PackageContractError(
            f"{plan.catalog_path.name}: the edited catalog is not valid TOML: {exc}"
        ) from exc
    successor = (plan.standard_id, plan.successor.value)
    predecessor = (plan.standard_id, plan.predecessor.value)
    old_packages = cast("list[object]", old.pop("packages", []))
    new_packages = cast("list[object]", new.pop("packages", []))
    expected: dict[tuple[str, str], object] = {}
    for entry in old_packages:
        key = _catalog_package_key(entry)
        table = dict(cast("dict[str, object]", entry))
        if key == predecessor:
            table["role"] = plan.predecessor_role_after.value
        expected[key] = table
    expected[successor] = {
        "id": plan.standard_id,
        "version": plan.successor.value,
        "digest": digest.value,
        "role": plan.successor_role.value,
    }
    actual = {_catalog_package_key(entry): entry for entry in new_packages}
    if old != new or len(new_packages) != len(old_packages) + 1 or actual != expected:
        changed = sorted(
            f"{key[0]}@{key[1]}"
            for key in set(expected) | set(actual)
            if expected.get(key) != actual.get(key)
        )
        raise PackageContractError(
            f"{plan.catalog_path.name}: refusing a textual edit whose parsed result differs "
            f"from the planned cut (unexpected entries: {', '.join(changed) or 'top-level keys'}); "
            "the catalog likely uses a layout the editor does not recognize, such as a "
            "quoted key — edit it by hand"
        )


def _insert_catalog_entry(plan: CutPlan, digest: Sha256Digest) -> bytes:
    """Return the catalog bytes with the successor added after the family's last entry.

    Locality is the point: several families can be cut in one release train, and
    an entry appended to the end of the catalog would put every one of those cuts
    in the same diff hunk.

    The edit is textual and layout-preserving: demotion rewrites only the role
    value's characters, and the inserted entry copies the indentation of the
    family's last entry, so an indented or commented catalog keeps its shape.
    `_verify_catalog_edit` then proves the result means what the plan says, and
    refuses — before anything is written — when it does not. The caller writes
    the returned bytes.
    """
    before = plan.catalog_path.read_text(encoding="utf-8")
    lines = before.splitlines()
    starts = [index for index, line in enumerate(lines) if _PACKAGES_HEADER.match(line)]
    headers = [index for index, line in enumerate(lines) if _TABLE_HEADER.match(line)]
    # A block ends at the next table header of any kind, not only the next
    # `[[packages]]`, so trailing tables never count as part of an entry.
    blocks: list[tuple[int, int]] = [
        (start, next((header for header in headers if header > start), len(lines)))
        for start in starts
    ]

    def field(block: tuple[int, int], key: str) -> str | None:
        for index in range(block[0], block[1]):
            match = _SCALAR.match(lines[index])
            if match is not None and match.group("key") == key:
                return match.group("value")
        return None

    family_blocks = [block for block in blocks if field(block, "id") == plan.standard_id]
    if not family_blocks:
        raise PackageContractError(f"{plan.catalog_path.name} declares no {plan.standard_id} entry")

    if plan.predecessor_role_after is not plan.predecessor_role:
        for block in family_blocks:
            if field(block, "version") != plan.predecessor.value:
                continue
            for index in range(block[0], block[1]):
                line = lines[index]
                match = _SCALAR.match(line)
                if match is not None and match.group("key") == "role":
                    lines[index] = (
                        line[: match.start("value")]
                        + plan.predecessor_role_after.value
                        + line[match.end("value") :]
                    )

    last = family_blocks[-1]
    header_indent = lines[last[0]][: len(lines[last[0]]) - len(lines[last[0]].lstrip())]
    id_line = next(
        (
            match
            for index in range(last[0], last[1])
            if (match := _SCALAR.match(lines[index])) is not None and match.group("key") == "id"
        ),
        None,
    )
    key_indent = id_line.group("indent") if id_line is not None else header_indent
    insertion = last[1]
    entry = [
        f"{header_indent}[[packages]]",
        f'{key_indent}id = "{plan.standard_id}"',
        f'{key_indent}version = "{plan.successor.value}"',
        f'{key_indent}digest = "{digest.value}"',
        f'{key_indent}role = "{plan.successor_role.value}"',
        "",
    ]
    if insertion >= len(lines):
        entry = ["", *entry[:-1]]
    lines[insertion:insertion] = entry
    after = "\n".join(lines) + "\n"
    _verify_catalog_edit(plan, before, after, digest)
    return after.encode("utf-8")


def _predecessor_occurrences(
    plan: CutPlan,
) -> tuple[tuple[VersionOccurrence, ...], tuple[str, ...]]:
    """Report, never rewrite, every line in the new tree naming the predecessor.

    The lookarounds keep `1.8` from matching inside `1.80` or `v1.8.1` while
    still matching the path segments (`versions/1.8/`) and bare mentions that
    carry most of the real staleness.

    Only a file that is not UTF-8 lands in the "undecodable" list. A read or
    permission error raises `PackageContractError` instead: the tree was copied
    moments ago by this same process, so an unreadable file is an I/O failure
    that must abort and roll back the cut, not a binary file to wave through.
    """
    pattern = re.compile(rf"(?<![\w.]){re.escape(plan.predecessor.value)}(?![\w.])")
    occurrences: list[VersionOccurrence] = []
    undecodable: list[str] = []
    for path in sorted(plan.target_dir.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(plan.target_dir).as_posix()
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            undecodable.append(relative)
            continue
        except OSError as exc:
            raise PackageContractError(
                f"cannot read {relative} while scanning for predecessor references: {exc}"
            ) from exc
        for number, line in enumerate(content.splitlines(), start=1):
            if pattern.search(line):
                occurrences.append(
                    VersionOccurrence(path=relative, line=number, text=line.strip()[:160])
                )
    return tuple(occurrences), tuple(undecodable)


def _scaffold_source(plan: CutPlan) -> str:
    behaviors = (
        _TEST_FUNCTION.findall(plan.predecessor_test.read_text(encoding="utf-8"))
        if plan.predecessor_test is not None
        else []
    )
    predecessor_name = (
        plan.predecessor_test.name if plan.predecessor_test is not None else "(none found)"
    )
    todo = "\n".join(f"#   - {name}" for name in behaviors) or "#   (none found)"
    module = plan.standard_id.replace("-", "_")
    return f'''"""Contract tests for {plan.standard_id}@{plan.successor.value}.

Scaffolded by `project-standards standards cut-successor` from
{predecessor_name}. The assertions below are the mechanical half of a cut — the
registration, role, and digest facts that hold for every successor. The behavior
assertions that make the cut worth shipping are still to be written; see the
TODO block at the end of this module.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "{plan.standard_id}"
_VERSION = "{plan.successor.value}"
_PREDECESSOR = "{plan.predecessor.value}"
_CATALOG = _ROOT / "catalogs" / "{plan.catalog_path.name}"


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(
        (_ROOT / "standards" / _STANDARD / "standard.toml").read_text(encoding="utf-8")
    )
    return {{entry["version"]: entry for entry in raw["versions"]}}


def _payload_dir() -> Path:
    return _ROOT / "standards" / _STANDARD / "versions" / _VERSION


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {{entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}}


def test_{module}_{plan.successor.value.replace(".", "_")}_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{{_VERSION}}/payload.toml"
    assert _payload_dir().joinpath("payload.toml").is_file()


def test_{module}_{plan.successor.value.replace(".", "_")}_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_payload_dir().joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_{module}_{plan.successor.value.replace(".", "_")}_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "{plan.successor_role.value}"
    assert entries[_PREDECESSOR]["role"] == "{plan.predecessor_role_after.value}"


def test_{module}_{plan.successor.value.replace(".", "_")}_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]


# TODO(before this cut is admitted): port the behavior assertions from
# {predecessor_name}, which pins these cases:
{todo}
'''


def _rollback(
    plan: CutPlan,
    *,
    tree_owned: bool,
    index_before: bytes,
    index_touched: bool,
    catalog_before: bytes,
    catalog_touched: bool,
    scaffold_owned: bool,
) -> list[str]:
    """Undo the writes this invocation made; return every step that failed.

    Every step runs even when an earlier one fails, because each restores an
    independent declaration site: a failed tree removal must not leave the
    family index advertising a version the catalog no longer lists, or the
    reverse. Each step therefore catches `Exception`, not only `OSError`: any
    escape would skip the steps after it and replace the caller's original
    error. `KeyboardInterrupt` is deliberately not caught — the rollback is
    best-effort, and an operator interrupting cleanup gets what they asked for.

    The `*_owned` flags are set only after an exclusive create succeeded, so a
    path another actor created — a directory or scaffold that appeared between
    the existence checks and this call's create — is never removed.
    """
    failures: list[str] = []
    if scaffold_owned and plan.scaffold_target is not None:
        try:
            plan.scaffold_target.unlink(missing_ok=True)
        except Exception as exc:
            failures.append(f"remove scaffold {plan.scaffold_target}: {exc}")
    for path, before, touched in (
        (plan.catalog_path, catalog_before, catalog_touched),
        (plan.family_index, index_before, index_touched),
    ):
        if not touched:
            continue
        try:
            atomic_write(path, before)
        except Exception as exc:
            failures.append(f"restore {path}: {exc}")
    if tree_owned:

        def record(_function: object, path: str, exc: BaseException) -> None:
            failures.append(f"remove {path}: {exc}")

        try:
            # `onexc` rather than `ignore_errors=True`: an ignored error would
            # leave a half-copied successor directory behind silently, and
            # `plan_cut` refuses every retry while that directory exists.
            shutil.rmtree(plan.target_dir, onexc=record)
        except Exception as exc:
            failures.append(f"remove {plan.target_dir}: {exc}")
    return failures


def _create_exclusive_file(path: Path) -> None:
    """Create `path` empty, failing if anything — even a dangling link — is there."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    os.close(descriptor)


def apply_cut(plan: CutPlan) -> CutResult:
    """Execute the planned cut and return the aggregate digest plus the review list.

    All-or-nothing on a best-effort basis: an exception raised inside the cut
    removes the successor tree and scaffold module this call created and
    restores the family index and the catalog to their exact prior bytes, so
    `plan_cut` accepts the retry. Every rollback step is attempted even if one
    fails; the original exception is re-raised with any cleanup failures
    attached as notes, and those notes name what is left behind. The guarantee
    covers failures this process observes — not a crash, a kill, or an
    interrupt during cleanup — and stops at this function: the generated
    projection and catalog that the CLI rewrites afterwards are not rolled back.
    """
    # Everything that can fail without writing runs before the first write: the
    # scaffold content reads the predecessor's test module, and a read error
    # there should cost nothing.
    scaffold = _scaffold_source(plan).encode("utf-8") if plan.scaffold_target is not None else None
    index_before = plan.family_index.read_bytes()
    catalog_before = plan.catalog_path.read_bytes()

    tree_owned = index_touched = catalog_touched = scaffold_owned = False
    try:
        # Ownership is claimed by an exclusive `mkdir`, never inferred from an
        # earlier existence check: rollback removes this directory recursively,
        # and a directory another actor created in between must survive. The
        # copy then fills the directory this call owns.
        try:
            plan.target_dir.mkdir()
        except FileExistsError as exc:
            raise PackageContractError(
                f"successor payload directory already exists: {plan.target_dir}"
            ) from exc
        tree_owned = True
        shutil.copytree(plan.source_dir, plan.target_dir, symlinks=True, dirs_exist_ok=True)
        repointed = _rewrite_payload_manifest(plan)
        manifest = load_payload_manifest(plan.target_dir / "payload.toml")
        integrity = validate_payload_integrity(plan.target_dir, manifest)
        # The scan reads the rewritten tree, so it cannot run before the copy;
        # running it, and the catalog edit's semantic check, before any
        # declaration is published keeps their failures down to a tree removal.
        occurrences, undecodable = _predecessor_occurrences(plan)
        catalog_after = _insert_catalog_entry(plan, integrity.aggregate_digest)
        index_touched = True
        _append_version_entry(plan, integrity.aggregate_digest)
        catalog_touched = True
        atomic_write(plan.catalog_path, catalog_after)
        scaffold_written: Path | None = None
        if plan.scaffold_target is not None and scaffold is not None:
            # Same ownership rule as the tree: claim the path exclusively, then
            # publish over the placeholder this call created.
            try:
                _create_exclusive_file(plan.scaffold_target)
            except FileExistsError as exc:
                raise PackageContractError(
                    f"scaffold target already exists: {plan.scaffold_target}"
                ) from exc
            scaffold_owned = True
            atomic_write(plan.scaffold_target, scaffold)
            scaffold_written = plan.scaffold_target
    except BaseException as exc:
        for failure in _rollback(
            plan,
            tree_owned=tree_owned,
            index_before=index_before,
            index_touched=index_touched,
            catalog_before=catalog_before,
            catalog_touched=catalog_touched,
            scaffold_owned=scaffold_owned,
        ):
            exc.add_note(f"cut-successor rollback incomplete: {failure}")
        raise

    return CutResult(
        plan=plan,
        aggregate_digest=integrity.aggregate_digest,
        file_count=len(integrity.inventory),
        occurrences=occurrences,
        undecodable=undecodable,
        repointed_migrations=repointed,
        scaffold_written=scaffold_written,
    )
