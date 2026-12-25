"""Symlink-only projection from canonical package facts into installed data."""

from __future__ import annotations

import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from project_standards.package_contract._write import atomic_write
from project_standards.package_contract.catalog import (
    _discover_catalog_sources,  # pyright: ignore[reportPrivateUsage]  # package-internal discovery
    load_catalog_source,
    newest_package_keys,
    render_shipping_catalog,
    validate_catalog_source,
)
from project_standards.package_contract.diagnostics import (
    PackageContractError,
    PackageFinding,
    sort_findings,
)
from project_standards.package_contract.discovery import discover_v2_families
from project_standards.package_contract.repository import build_package_repository

_EXCLUDES_BEGIN = "# BEGIN project-standards:source-exclude\n"
_EXCLUDES_END = "# END project-standards:source-exclude\n"


@dataclass(frozen=True, slots=True)
class ProjectionLink:
    """One exact runtime member and its canonical source file."""

    relative_path: str
    destination: Path
    source: Path
    target: str
    standard_id: str
    version: str
    kind: Literal["payload", "catalog", "family"]


@dataclass(frozen=True, slots=True)
class ProjectionPlan:
    """Complete deterministic projection for catalog sources and V2 payload files."""

    root: Path
    projection_root: Path
    catalog_projection_root: Path
    family_projection_root: Path
    links: tuple[ProjectionLink, ...]
    generated_files: tuple[tuple[Path, bytes], ...]


def _safe_root(root: Path) -> Path:
    try:
        if root.is_symlink() or not root.is_dir():
            raise PackageContractError("projection root must be a regular directory")
        return root.resolve(strict=True)
    except OSError as exc:
        raise PackageContractError("projection root could not be resolved") from exc


def _projection_roots(root: Path) -> tuple[Path, Path, Path]:
    payloads = root / "src/project_standards/payloads"
    catalogs = root / "src/project_standards/catalogs"
    families = root / "src/project_standards/families"
    try:
        for path in (
            root / "src",
            root / "src/project_standards",
            payloads,
            catalogs,
            families,
        ):
            if path.is_symlink():
                raise PackageContractError("projection path cannot contain a directory symlink")
    except OSError as exc:
        raise PackageContractError("projection path could not be inspected") from exc
    return payloads, catalogs, families


def _source_exclude_sections(root: Path) -> tuple[str, str] | None:
    path = root / "pyproject.toml"
    if not path.is_file() or path.is_symlink():
        return None
    content = path.read_bytes().decode("utf-8")
    if _EXCLUDES_BEGIN not in content and _EXCLUDES_END not in content:
        return None
    prefix, begin, rest = content.partition(_EXCLUDES_BEGIN)
    _, end, suffix = rest.partition(_EXCLUDES_END)
    if not begin or not end or _EXCLUDES_BEGIN in rest or _EXCLUDES_END in suffix:
        raise PackageContractError(
            "pyproject.toml source-exclude markers must occur once, in order"
        )
    return prefix + begin, end + suffix


def plan_payload_projection(root: Path) -> ProjectionPlan:
    """Plan package links and opt-in distribution metadata without writing files."""
    normalized_root = _safe_root(root)
    projection, catalog_projection, family_projection = _projection_roots(normalized_root)
    catalog_paths = _discover_catalog_sources(normalized_root)
    excludes = _source_exclude_sections(normalized_root)
    if excludes is not None and not catalog_paths:
        raise PackageContractError("distribution source exclusions require a canonical catalog")
    discovery = discover_v2_families(normalized_root)
    if discovery.findings:
        raise PackageContractError("V2 family discovery is not clean enough to project")

    links: list[ProjectionLink] = []
    generated: dict[Path, bytes] = {}
    shipping_sources: dict[Path, Path] = {}
    if discovery.paths or catalog_paths:
        allowlist = [path.parent.name for path in discovery.paths]
        repository = build_package_repository(
            normalized_root,
            family_allowlist=allowlist,
        )
        if repository.findings:
            raise PackageContractError("V2 package repository is not clean enough to project")

        if excludes is not None:
            families = repository.family_map
            payloads = repository.payload_map
            shipped: set[tuple[str, str]] = set()
            for _, path in catalog_paths:
                catalog = validate_catalog_source(load_catalog_source(path), families, payloads)
                retained = newest_package_keys(catalog.packages)
                shipped.update(retained)
                if len(retained) < len(catalog.packages):
                    shipping_path = path.parent / "shipping" / path.name
                    generated[shipping_path] = render_shipping_catalog(catalog)
                    shipping_sources[path] = shipping_path
            retired = payloads.keys() - shipped
            lines = "".join(
                f'  "/src/project_standards/payloads/{standard_id}/{version}/**",\n'
                for standard_id, version in sorted(retired)
            )
            prefix, suffix = excludes
            generated[normalized_root / "pyproject.toml"] = (
                f"{prefix}source-exclude = [\n{lines}]\n{suffix}".encode()
            )

        for payload in repository.payloads:
            standard_id = payload.manifest.payload.standard
            version = payload.manifest.payload.version.value
            canonical_root = normalized_root / f"standards/{standard_id}/versions/{version}"
            runtime_root = projection / standard_id / version
            for entry in payload.integrity.inventory:
                relative_file = entry.path.normalized.as_posix()
                source = canonical_root / entry.path.normalized
                destination = runtime_root / entry.path.normalized
                target = Path(os.path.relpath(source, start=destination.parent)).as_posix()
                links.append(
                    ProjectionLink(
                        relative_path=f"{standard_id}/{version}/{relative_file}",
                        destination=destination,
                        source=source,
                        target=target,
                        standard_id=standard_id,
                        version=version,
                        kind="payload",
                    )
                )
        for family_path in discovery.paths:
            standard_id = family_path.parent.name
            for source in (family_path.parent / "README.md", family_path):
                destination = family_projection / standard_id / source.name
                links.append(
                    ProjectionLink(
                        relative_path=f"families/{standard_id}/{source.name}",
                        destination=destination,
                        source=source,
                        target=Path(os.path.relpath(source, start=destination.parent)).as_posix(),
                        standard_id=standard_id,
                        version="",
                        kind="family",
                    )
                )
    for _, path in catalog_paths:
        source = shipping_sources.get(path, path)
        destination = catalog_projection / source.name
        links.append(
            ProjectionLink(
                relative_path=f"catalogs/{source.name}",
                destination=destination,
                source=source,
                target=Path(os.path.relpath(source, start=destination.parent)).as_posix(),
                standard_id="project-standards",
                version=source.stem,
                kind="catalog",
            )
        )
    return ProjectionPlan(
        normalized_root,
        projection,
        catalog_projection,
        family_projection,
        tuple(sorted(links, key=lambda link: link.relative_path.encode("utf-8"))),
        tuple(generated.items()),
    )


def _finding(code: str, plan: ProjectionPlan, path: Path, message: str) -> PackageFinding:
    try:
        relative = path.relative_to(plan.catalog_projection_root)
        standard_id = "project-standards"
        version = relative.stem
        identity = "catalog-projection"
    except ValueError:
        try:
            relative = path.relative_to(plan.family_projection_root)
            parts = relative.parts
            standard_id = parts[0] if parts else "project-standards"
            version = ""
            identity = "family-projection"
        except ValueError:
            try:
                relative = path.relative_to(plan.projection_root)
                parts = relative.parts
                standard_id = parts[0] if len(parts) >= 1 else "project-standards"
                version = parts[1] if len(parts) >= 2 else ""
            except ValueError:
                standard_id = "project-standards"
                version = ""
            identity = "payload-projection"
    return PackageFinding(
        code=code,
        severity="error",
        standard_id=standard_id,
        version=version,
        path=path.relative_to(plan.root).as_posix(),
        identity=identity,
        message=message,
        hint="regenerate the symlink-only installed package projection",
    )


def projection_findings(
    root: Path, *, plan: ProjectionPlan | None = None
) -> tuple[PackageFinding, ...]:
    """Return projection drift findings without modifying any filesystem entry."""
    plan = plan if plan is not None else plan_payload_projection(root)
    expected = {link.destination: link for link in plan.links}
    canonical_roots = {
        plan.root / f"standards/{link.standard_id}/versions/{link.version}"
        for link in plan.links
        if link.kind == "payload"
    }
    canonical_roots.add(plan.root / "catalogs")
    canonical_roots.update(
        plan.root / "standards" / link.standard_id for link in plan.links if link.kind == "family"
    )
    findings: list[PackageFinding] = []
    for path, content in plan.generated_files:
        if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
            findings.append(
                _finding(
                    "PC-PROJECTION-METADATA-TYPE",
                    plan,
                    path,
                    "generated distribution metadata requires a regular file in a regular directory",
                )
            )
        elif not path.is_file() or path.read_bytes() != content:
            findings.append(
                _finding(
                    "PC-PROJECTION-METADATA-STALE",
                    plan,
                    path,
                    "generated distribution metadata does not match the canonical catalog",
                )
            )
    valid: set[Path] = set()
    try:
        entries = sorted(
            (
                path
                for root in (
                    plan.projection_root,
                    plan.catalog_projection_root,
                    plan.family_projection_root,
                )
                if root.is_dir()
                for path in root.rglob("*")
            ),
            key=lambda path: path.as_posix().encode("utf-8"),
        )
    except OSError as exc:
        raise PackageContractError("projection tree could not be enumerated") from exc

    for entry in entries:
        if entry.is_symlink():
            raw_target = entry.readlink()
            if raw_target.is_absolute():
                findings.append(
                    _finding(
                        "PC-PROJECTION-ABSOLUTE",
                        plan,
                        entry,
                        "projection file link must use a relative target",
                    )
                )
            try:
                resolved = entry.resolve(strict=True)
            except OSError, RuntimeError:
                findings.append(
                    _finding(
                        "PC-PROJECTION-BROKEN",
                        plan,
                        entry,
                        "projection contains a broken file link",
                    )
                )
                continue
            if resolved.is_dir():
                findings.append(
                    _finding(
                        "PC-PROJECTION-DIRECTORY-LINK",
                        plan,
                        entry,
                        "projection contains a directory symlink",
                    )
                )
                continue
            if not any(resolved.is_relative_to(root_path) for root_path in canonical_roots):
                findings.append(
                    _finding(
                        "PC-PROJECTION-OUTSIDE",
                        plan,
                        entry,
                        "projection link leaves canonical payload roots",
                    )
                )
            planned = expected.get(entry)
            if planned is None:
                findings.append(
                    _finding(
                        "PC-PROJECTION-EXTRA",
                        plan,
                        entry,
                        "projection contains an undeclared file link",
                    )
                )
            elif (
                not raw_target.is_absolute()
                and planned.source.is_file()
                and resolved == planned.source.resolve(strict=True)
                and raw_target.as_posix() == planned.target
            ):
                valid.add(entry)
            else:
                findings.append(
                    _finding(
                        "PC-PROJECTION-WRONG-TARGET",
                        plan,
                        entry,
                        "projection link does not identify its exact canonical source",
                    )
                )
            continue
        if entry.is_dir():
            continue
        findings.append(
            _finding(
                "PC-PROJECTION-NONLINK",
                plan,
                entry,
                "projection contains a regular or unsupported file instead of a symlink",
            )
        )

    for missing in sorted(set(expected) - valid, key=lambda path: path.as_posix()):
        if not missing.exists() and not missing.is_symlink():
            findings.append(
                _finding(
                    "PC-PROJECTION-MISSING",
                    plan,
                    missing,
                    "projection is missing a declared payload file link",
                )
            )
    return tuple(sort_findings(findings))


def _remove_empty_directories(projection_root: Path) -> None:
    if not projection_root.is_dir():
        return
    directories = sorted(
        (path for path in projection_root.rglob("*") if path.is_dir() and not path.is_symlink()),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for directory in directories:
        with suppress(OSError):
            directory.rmdir()
    with suppress(OSError):
        projection_root.rmdir()


def sync_payload_projection(
    root: Path,
    *,
    check: bool,
) -> tuple[PackageFinding, ...]:
    """Check read-only, or reconcile generated package metadata and projection links."""
    plan = plan_payload_projection(root)
    # Reuse the plan just computed instead of re-scanning manifests and
    # schemas a second time inside projection_findings (measured ~3.5s
    # redundant over 212 manifests + 416 schemas).
    findings = projection_findings(plan.root, plan=plan)
    if check or not findings:
        return findings
    if any(finding.code == "PC-PROJECTION-METADATA-TYPE" for finding in findings):
        raise PackageContractError("generated distribution metadata has an unsafe file type")
    blocking = {
        "PC-PROJECTION-NONLINK",
        "PC-PROJECTION-DIRECTORY-LINK",
    }
    if any(finding.code in blocking for finding in findings):
        raise PackageContractError(
            "projection contains a regular file or directory symlink and was not modified"
        )

    for path, content in plan.generated_files:
        if not path.is_file() or path.read_bytes() != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, content)
    expected = {link.destination: link for link in plan.links}
    for projection_root in (
        plan.projection_root,
        plan.catalog_projection_root,
        plan.family_projection_root,
    ):
        if projection_root.is_dir():
            for entry in sorted(projection_root.rglob("*"), reverse=True):
                if entry.is_symlink() and entry not in expected:
                    entry.unlink()
    for link in plan.links:
        link.destination.parent.mkdir(parents=True, exist_ok=True)
        if link.destination.is_symlink():
            if link.destination.readlink().as_posix() == link.target:
                continue
            link.destination.unlink()
        elif link.destination.exists():
            raise PackageContractError(
                f"projection destination is a regular file: {link.relative_path}"
            )
        link.destination.symlink_to(link.target)
    _remove_empty_directories(plan.projection_root)
    _remove_empty_directories(plan.catalog_projection_root)
    _remove_empty_directories(plan.family_projection_root)
    return projection_findings(plan.root)
