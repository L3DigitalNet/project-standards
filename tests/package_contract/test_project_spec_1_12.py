"""Pin the Project Specification 1.12 workflow corrections.

Issue #271: the 1.11 managed caller rendered `if: ${{ true }}` for an enabled job,
which actionlint rejects as a constant condition (`if-cond`). A consumer cannot edit
managed bytes without tripping reconciliation drift, so the fix has to arrive as a
package. 1.12 omits the condition when `ci` is enabled and keeps the explicit
`if: ${{ false }}` gate when it is disabled, so a switched-off check stays visible.

Issue #279 (project-spec share): the managed caller declares
`permissions: contents: read` on its job, matching the Markdown Tooling callers, and
the self-hosted workflow job sets `timeout-minutes: 15`. That self-hosted resource is
also the source this repository renders its reusable `.github/workflows/validate-specs.yml`
from; the root file carries those bytes now, so the bound reaches every `@v5` caller with
the next release tag and the release reconcile leaves the file unchanged.

Released payloads are immutable, so 1.11 must keep its constant condition and its
unbounded job: a backport would be a released-payload mutation, not a fix. Every other
byte a consumer can observe — authoring previews, options — is asserted unchanged.

actionlint itself is not run here because it is not part of the repository toolchain;
the structural assertions below pin the property its `if-cond` rule checks — no `if:`
on the enabled job.
"""

from __future__ import annotations

import hashlib
import re
import stat
import tomllib
from pathlib import Path
from typing import cast

import yaml

from project_standards.control_plane.distribution import InstalledPayload
from project_standards.control_plane.providers import ProviderInvocation, invoke_provider
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    JsonObject,
    ProviderOperation,
    load_option_schema,
    load_payload_manifest,
)
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "project-spec"
_VERSION = "1.12"
_PREDECESSOR = "1.11"
_CATALOG = _ROOT / "catalogs" / "5.toml"
_FAMILY = _ROOT / "standards" / _STANDARD
_V111 = _FAMILY / "versions" / _PREDECESSOR
_V112 = _FAMILY / "versions" / _VERSION
_PROJECTION_112 = _ROOT / "src/project_standards/payloads/project-spec/1.12"

_SELF_HOST = "resources/self-host-validate-specs.yml"
_CALLER_SOURCE = "resources/validate-specs.yml"
_ENABLED_GATE_111 = "    if: ${{ true }}\n"
_DISABLED_GATE = "    if: ${{ false }}\n"
_PERMISSIONS = "    permissions:\n      contents: read\n"
_USES = "    uses: L3DigitalNet/project-standards/.github/workflows/validate-specs.yml@v5\n"

_V111_AGGREGATE = "sha256:cb239f1ff669c38000da6b42be203c1dc6d094b089304a5b0280c1b8045dd081"

# The predecessor is advertised and therefore immutable. Pinning the whole tree, not
# only the two workflow resources this cut corrected, is what makes a "helpful"
# backport of the fix into 1.11 detectable.
_V111_FILES = {
    "README.md": "9355338ef6d7a91f9c36a84d297180b02cf5df543c81c50b9cc86bfb219ddfba",
    "adopt.md": "6045eb169fa1fb8ab46e73f2818ecc1b2a5bc649c5bbe3bb3f735d5bca890e9e",
    "agent-summary.md": "d322ced5985ffea594a849f7e33768bed02f6c88fea3da6e887435a5e1e158c4",
    "config.schema.json": "dfff3b479f7f01780f993eb996c8a6775d0704771005c5902cda4cced7bb1f54",
    "examples/spec.example.md": (
        "997c23a6321b118a7e2cfd34291134a880a4a523e07d4b0f9f7aa7d413d6946e"
    ),
    "payload.toml": "a2bfe522e49bbd3bac33674e3cf14b13266e34c087d56617d7c300495296bb17",
    "providers/project_spec.py": (
        "85e78663efd7efb7162529ffcb2226aa3321b32da28bdb63ee49b2498a001e8f"
    ),
    "resources/legacy-validate-specs.yml": (
        "ade301e9fde40f76a75b81116f0e9e80879a39f1808f8d20715ea6532087e447"
    ),
    "resources/self-host-validate-specs.yml": (
        "b53a3c655359a1e1677b13e348a65d493aac40c60629378559ee44416ed45e50"
    ),
    "resources/tooling-notes.md": (
        "6fb61a64bf6b5ce2e3b208a4ae521281b676e41570724134c93c59784dcad886"
    ),
    "resources/validate-specs.yml": (
        "dd3cc398f3f4264aba826e88b9c5f911d0cd6b930343b361ac2604a6b1a8e89b"
    ),
    "schemas/content.schema.json": (
        "8573fb58c93ae69bfda3d44d9cf8ff08a53a7b8b811e704995cd689c17fb7ef9"
    ),
    "schemas/extract.schema.json": (
        "15766b81530941941b6c05cda749380dc49cc59827632fc82535c01dcc4fcbdf"
    ),
    "schemas/findings.schema.json": (
        "48e903190fe18088a74c6fe476256856ac7d0805af40292d43b49c4c5ef2dbc6"
    ),
    "schemas/id-next.schema.json": (
        "fdfb0d10a39767e703482d53479218d0f5aac94280761d1e094e350e84e1f3b9"
    ),
    "schemas/lint-findings.schema.json": (
        "3fbcf25c3cfe4cb650439ea9e4b89587d9ee23c1fad244d561635f26fad1f88a"
    ),
    "schemas/migration-report.schema.json": (
        "dd9eb36bcc0adbc932d610fd3c9c9da49f9a65113f5c5689984e0dab262a9259"
    ),
    "schemas/mutation-plan.schema.json": (
        "bdd2fe328832d50c68dd9b40d81d0b353e6bc9ebbecc8c96283c835ce364210d"
    ),
    "schemas/provider-input.schema.json": (
        "409fb3a8e8823845fe2272d0a575dcecd3c4bb1410a7cedb38b2240d6e84c6f5"
    ),
    "schemas/spec-full.schema.json": (
        "a141f360e29aa84ad923678fd5aa9b557016df5bbbf73b6be7efb8274201d734"
    ),
    "schemas/spec-light.schema.json": (
        "ffc2bb6a20a56b677297b5776e353a603d68874c1237e799ccc0c43d851420a7"
    ),
    "schemas/spec-standard.schema.json": (
        "6bfe16cda38079fb18527a6fc35a4dc74415843f1d7caa319b4f3209536bf504"
    ),
    "templates/spec-full-template.md": (
        "14d80c056c8a6639b27c1d6c246019851a1d635b56f6e47f8685b2f36a705276"
    ),
    "templates/spec-light-template.md": (
        "3143e4f3c242a7817bd6342928a1f2e5869bbad00d07f45f6d71c0edaf0bc839"
    ),
    "templates/spec-standard-template.md": (
        "0340061ace9d6491ce112c6de64533a2e1146444bccfa7b82e707427de1685be"
    ),
}

# Configurations spelled in 1.11's own option vocabulary. Each moves a knob the caller
# render or the authoring preview reads; `ci` in both states is what exercises the gate.
_PREDECESSOR_SHAPES: tuple[JsonObject, ...] = (
    {},
    {"ci": True},
    {"ci": False},
    {"runner_labels": ["self-hosted", "linux", "x64"]},
    {"ci": False, "runner_labels": ["self-hosted", "linux", "x64"]},
    {"workflow_ownership": "consumer-owned"},
    {"default_profile": "light"},
    {"include_patterns": ["docs/specs/**/*.md", "specs/**/*.md"]},
    {"reference_prefixes": ["ADR", "RFC"]},
)


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["versions"]}


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}


def _payload(root: Path) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _options(root: Path, selected: JsonObject | None = None) -> JsonObject:
    payload = _payload(root)
    return load_option_schema(root, payload.manifest).resolve_options(selected or {})


def _render(root: Path, provider_id: str, config: JsonObject, snapshots: JsonObject) -> bytes:
    payload = _payload(root)
    result = invoke_provider(
        ProviderInvocation(
            repo=root,
            payload=payload,
            standard_id="project-spec",
            version=payload.manifest.payload.version,
            provider_id=provider_id,
            operation=ProviderOperation.RENDER,
            effective_config=config,
            snapshots=snapshots,
        )
    )
    assert result.content is not None
    return result.content


def _render_workflow(root: Path, selected: JsonObject) -> str:
    return _render(root, "render-workflow", _options(root, selected), {}).decode("utf-8")


def _render_scaffold(root: Path, config: JsonObject, profile: str) -> bytes:
    return _render(
        root,
        "render-preview",
        config,
        {
            "preview": {
                "operation": "scaffold",
                "profile": profile,
                "spec_id": "SPEC-7F3Q",
                # Fixed date: the scaffold stamps it into frontmatter, so a
                # today-derived value would compare two instants, not two payloads.
                "today": "2026-12-13",
            }
        },
    )


def _job(text: str) -> dict[str, object]:
    document = cast("dict[str, object]", yaml.safe_load(text))
    jobs = cast("dict[str, dict[str, object]]", document["jobs"])
    assert list(jobs) == ["validate-specs"]
    return jobs["validate-specs"]


def test_project_spec_1_12_is_indexed_by_its_family() -> None:
    entry = _family_versions()[_VERSION]

    assert entry["payload"] == f"versions/{_VERSION}/payload.toml"
    assert _V112.joinpath("payload.toml").is_file()


def test_project_spec_1_12_payload_declares_its_own_version() -> None:
    manifest = tomllib.loads(_V112.joinpath("payload.toml").read_text(encoding="utf-8"))

    assert manifest["payload"]["standard"] == _STANDARD
    assert manifest["payload"]["version"] == _VERSION


def test_project_spec_1_12_catalog_roles_moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "default"
    assert entries[_PREDECESSOR]["role"] == "retained"


def test_project_spec_1_12_catalog_and_family_agree_on_the_digest() -> None:
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    assert _catalog_entries()[_VERSION]["digest"] == _family_versions()[_VERSION]["digest"]
    assert (
        _family_versions()[_VERSION]["digest"] == _payload(_V112).integrity.aggregate_digest.value
    )


def test_project_spec_1_12__enabled_caller__has_no_job_condition() -> None:
    """Issue #271: the default (`ci = true`) render must carry no `if:` anywhere.

    Checked on the parsed job and on the raw text: actionlint's `if-cond` rule reads the
    key, and a stray `if:` line elsewhere would be the same defect in a new place.
    """
    enabled: tuple[JsonObject, ...] = ({}, {"ci": True})
    for selected in enabled:
        text = _render_workflow(_V112, selected)

        assert "if" not in _job(text)
        assert "if:" not in text
        assert "${{ true }}" not in text


def test_project_spec_1_12__enabled_caller__is_the_shipped_caller_source() -> None:
    """The documented caller resource is the bytes an enabled default consumer receives."""
    assert _render_workflow(_V112, {}) == (_V112 / _CALLER_SOURCE).read_text(encoding="utf-8")


def test_project_spec_1_12__disabled_caller__keeps_an_explicit_false_gate() -> None:
    """`ci = false` keeps the job present and visibly switched off, never omitted."""
    text = _render_workflow(_V112, {"ci": False})
    job = _job(text)

    # PyYAML reads `${{ false }}` as a plain string; the expression is GitHub's.
    assert job["if"] == "${{ false }}"
    assert job["uses"] == _USES.strip().removeprefix("uses: ")
    # The gate precedes `permissions` and `uses`, the same slot 1.11 used, so the
    # disabled render differs from 1.11's only by the added permissions block.
    assert _DISABLED_GATE + _PERMISSIONS + _USES in text


def test_project_spec_1_12__caller__declares_read_only_contents_in_every_state() -> None:
    """Issue #279: the caller states its own token scope whatever `ci` selects."""
    states: tuple[JsonObject, ...] = (
        {},
        {"ci": False},
        {"runner_labels": ["self-hosted", "linux"]},
    )
    for selected in states:
        job = _job(_render_workflow(_V112, selected))

        assert job["permissions"] == {"contents": "read"}


def test_project_spec_1_12__caller__moves_only_the_gate_and_permissions() -> None:
    """Every 1.11 caller render maps to its 1.12 render by exactly the two corrections.

    The transform is spelled out instead of comparing parsed documents so that a
    reordered key or a changed `with:` value — something parsing would also notice,
    but a looser normalization might not — fails here with the exact bytes in view.
    """
    for shape in _PREDECESSOR_SHAPES:
        predecessor = _render_workflow(_V111, shape)
        successor = _render_workflow(_V112, shape)

        expected = predecessor.replace(_ENABLED_GATE_111, "").replace(_USES, _PERMISSIONS + _USES)
        assert successor == expected
        assert (_ENABLED_GATE_111 in predecessor) == (shape.get("ci", True) is True)


def test_project_spec_1_12__self_host_workflow__bounds_the_job_at_15_minutes() -> None:
    text = (_V112 / _SELF_HOST).read_text(encoding="utf-8")

    assert _job(text)["timeout-minutes"] == 15
    assert len(re.findall(r"^\s*timeout-minutes:", text, flags=re.MULTILINE)) == 1
    # Self-hosted mode serves the resource verbatim; asserting through the provider
    # proves the consumer receives the bound, not merely that the payload stores it.
    assert _render_workflow(_V112, {"workflow_mode": "self-hosted"}) == text


def test_project_spec_1_12__self_host_workflow__moves_nothing_but_the_timeout() -> None:
    """Parsed equality after removing the one key this cut was allowed to add.

    Parsing drops comments, which this cut also edited, and leaves the executable
    surface — triggers, top-level permissions, steps, and every `uses:` pin.
    """
    predecessor = yaml.safe_load((_V111 / _SELF_HOST).read_text(encoding="utf-8"))
    successor = yaml.safe_load((_V112 / _SELF_HOST).read_text(encoding="utf-8"))
    del successor["jobs"]["validate-specs"]["timeout-minutes"]

    assert successor == predecessor


def test_project_spec_1_12__root_reusable_workflow__is_the_1_12_self_host_resource() -> None:
    """This repository runs project-spec in `self-hosted` mode, so the root file is the
    rendered resource and the `workflow_call` definition every `@v5` caller runs.

    Pinned to 1.12 by name, not catalog-derived like the reconstruction parity check:
    the timeout reaches consumers only through these bytes, so a root file that kept
    the unbounded 1.11 job must fail here even if a catalog edit moved the default.
    """
    root = (_ROOT / ".github/workflows/validate-specs.yml").read_bytes()

    assert root == (_V112 / _SELF_HOST).read_bytes()
    assert _job(root.decode("utf-8"))["timeout-minutes"] == 15


def test_project_spec_1_12__predecessor_workflows__keep_their_released_bytes() -> None:
    """Guard the fix against a backport: 1.11 keeps both defects it shipped with."""
    assert _ENABLED_GATE_111 in _render_workflow(_V111, {})
    assert "permissions" not in _job(_render_workflow(_V111, {}))
    assert "timeout-minutes" not in _job((_V111 / _SELF_HOST).read_text(encoding="utf-8"))


def test_project_spec_1_12__authoring_renders_and_options__are_unchanged() -> None:
    """Only workflow bytes moved; the authoring preview and option surface are 1.11's."""
    assert _options(_V112) == _options(_V111)
    for shape in _PREDECESSOR_SHAPES:
        predecessor_config = _options(_V111, shape)
        successor_config = _options(_V112, shape)
        for profile in ("light", "standard", "full"):
            assert _render_scaffold(_V112, successor_config, profile) == _render_scaffold(
                _V111, predecessor_config, profile
            )


def test_project_spec_1_12__predecessor_tree_and_role_stay_exact() -> None:
    actual = {
        path.relative_to(_V111).as_posix(): (
            stat.S_IMODE(path.stat().st_mode),
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in payload_tree(_V111)
        if path.is_file()
    }
    assert actual == {path: (0o644, digest) for path, digest in _V111_FILES.items()}
    assert _payload(_V111).integrity.aggregate_digest.value == _V111_AGGREGATE
    # A released role only advances to `retained` (ADR 0024); which version holds
    # `default` is asserted catalog-derived in test_catalog_roles.py.
    assert _catalog_entries()[_PREDECESSOR]["role"] == "retained"


def test_project_spec_1_12__records_what_the_cut_changed() -> None:
    """The guide names both corrections and the `@v5` channel decision with its link."""
    readme = (_V112 / "README.md").read_text(encoding="utf-8")
    assert "- **Package version:** `1.12`" in readme
    assert "### What 1.12 changed" in readme
    assert "#271" in readme
    assert "#279" in readme
    assert "timeout-minutes: 15" in readme

    adopt = (_V112 / "adopt.md").read_text(encoding="utf-8")
    assert "# Adopt Project Specification 1.12" in adopt
    assert "project-standards standards enable project-spec --version 1.12" in adopt
    assert "permissions: contents: read" in adopt
    assert "deliberate upgrade channel" in adopt
    # Repo-relative, not `blob/v5/...`: `adopt.md` stays in the versioned payload
    # directory, and a moving ref inside immutable payload bytes is what
    # test_release_doc_link_hygiene refuses.
    pin_policy_link = "../../../../meta/versioning.md#consuming-repositories"
    assert f"[consumer pin policy]({pin_policy_link})" in adopt
    assert (_V112 / pin_policy_link.split("#", 1)[0]).resolve() == (
        _ROOT / "meta/versioning.md"
    ).resolve()

    # The link target must exist and carry the decision, or the guide points nowhere.
    versioning = (_ROOT / "meta/versioning.md").read_text(encoding="utf-8")
    assert "\n## Consuming repositories\n" in versioning
    consuming = versioning.split("\n## Consuming repositories\n", 1)[1]
    assert "deliberate upgrade channel" in consuming
    assert "commit SHA" in consuming
    # The freeze is only usable with both halves of the procedure: advancing the refs
    # together (a lone `uses:` bump installs a mismatched CLI), and the minimum version
    # that has `workflow_ownership` at all — retained 1.1 and 1.2 reject the option.
    assert "advancing every pinned ref together" in consuming
    assert "Project Specification 1.3" in consuming
    assert "advance the two together" in adopt
    assert "available from package 1.3" in adopt

    assert "# Project Specification 1.12 summary" in (_V112 / "agent-summary.md").read_text(
        encoding="utf-8"
    )


def test_project_spec_1_12__machine_readable_payload__carries_no_stale_1_11_reference() -> None:
    """Guard the copied-payload failure mode: constants left pointing at 1.11.

    Declarative files only, TOML/YAML comments stripped (they legitimately record the
    predecessor history). The legacy migration edge keeps its released id
    `legacy-v4-to-1-10` by family convention; its `to` endpoint is what must move.
    """
    stale = {
        path.relative_to(_V112).as_posix()
        for path in payload_tree(_V112)
        if path.is_file()
        and path.suffix in {".json", ".toml", ".yml"}
        and re.search(r"(?<![\d.])1[.-]11(?!\d)", re.sub(r"#.*", "", path.read_text("utf-8")))
    }
    assert stale == set()

    manifest = load_payload_manifest(_V112 / "payload.toml")
    assert manifest.payload.version.value == "1.12"
    assert [migration.id for migration in manifest.migrations] == ["legacy-v4-to-1-10"]
    assert [migration.to_endpoint.value for migration in manifest.migrations] == ["package:1.12"]


def test_project_spec_1_12__projection_and_index__are_complete() -> None:
    source_files = {
        path.relative_to(_V112).as_posix() for path in payload_tree(_V112) if path.is_file()
    }
    projected_files = {
        path.relative_to(_PROJECTION_112).as_posix()
        for path in payload_tree(_PROJECTION_112)
        if path.is_symlink()
    }
    assert projected_files == source_files
    assert all(
        (_PROJECTION_112 / relative).resolve() == (_V112 / relative).resolve()
        for relative in source_files
    )
    assert "project-spec@1.12" in (_ROOT / "standards/catalog.md").read_text(encoding="utf-8")


def test_project_spec_1_12__mutable_navigation__names_the_new_authority() -> None:
    for name in ("README.md", "adopt.md", "agent-summary.md"):
        content = (_FAMILY / name).read_text(encoding="utf-8")
        assert "versions/1.12/" in content
        assert "versions/1.11/" not in content
