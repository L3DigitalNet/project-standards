"""Pin Markdown Frontmatter 1.16: the skill's `id` callout states only the current rule.

Issue #262: the 1.15 skill closed its `id` callout with "Earlier repo-name-prefixed
ids no longer pass." That sentence describes a change against an id format the
reader never saw, so it implies a phantom alternative; the callout's preceding
sentences already state the enforced format and the exact validation error.
Consumers hold digest-locked copies of the skill, so the wording can only change
through a new payload.

The cut is deliberately narrow: the deletion itself, plus the version stamps any
copied payload must move (package version, provider-input const, migration
target, and the release permalinks the skill and packaged summary embed). The
tests below prove that nothing else moved, so a later reader can trust that a
consumer upgrading from 1.15 receives exactly one prose change.
"""

from __future__ import annotations

import hashlib
import re
import stat
import tomllib
from pathlib import Path

from project_standards.control_plane.distribution import InstalledPayload
from project_standards.package_contract.family import load_family_manifest
from project_standards.package_contract.integrity import validate_payload_integrity
from project_standards.package_contract.payload import (
    JsonObject,
    load_option_schema,
    load_payload_manifest,
)
from tests.payload_tree import payload_tree

_ROOT = Path(__file__).resolve().parents[2]
_STANDARD = "markdown-frontmatter"
_VERSION = "1.16"
_PREDECESSOR = "1.15"
_CATALOG = _ROOT / "catalogs" / "5.toml"
_FAMILY = _ROOT / "standards/markdown-frontmatter"
_V115 = _FAMILY / "versions/1.15"
_V116 = _FAMILY / "versions/1.16"
_PROJECTION_116 = _ROOT / "src/project_standards/payloads/markdown-frontmatter/1.16"
_SKILL = "skills/markdown-frontmatter/SKILL.md"

_REMOVED_SENTENCE = "Earlier repo-name-prefixed ids no longer pass."
# The callout is identified by its opening, which this cut does not touch, so the
# test finds the same line in both payloads regardless of the version stamp in it.
_CALLOUT_OPENING = "> **This is a standard rule, not a local addition.**"

# Every file 1.16 is allowed to move: the skill carrying the deletion, the manifest
# recording new digests, the provider-input version const, and the documents that
# spell the package version or a versioned documentation URL. README.md also gains
# the 1.16 sentence in its package-history paragraph.
_SUCCESSOR_CHANGES = frozenset(
    {
        "README.md",
        "adopt.md",
        "agent-summary.md",
        "artifacts/agent-summary.md",
        "payload.toml",
        "schemas/provider-input.schema.json",
        _SKILL,
    }
)

# The permalinks are fixed `blob/vN.N.N` references naming the release that first
# carries this payload, not a moving major; the predecessor pair is what a copied
# payload would leave behind.
_DOC_URL_BEARERS = ("artifacts/agent-summary.md", _SKILL)
_PREDECESSOR_DOC_URL = "/v5.27.0/standards/markdown-frontmatter/versions/1.15"
_SUCCESSOR_DOC_URL = "/v5.30.0/standards/markdown-frontmatter/versions/1.16"

_V115_AGGREGATE = "sha256:a71148b696725c5fc31e0c0e57bf7060dd7e63fcfe9d690bbe95b8047d357edd"

# The predecessor is advertised and therefore immutable: a byte or mode change
# anywhere in it is a released-payload mutation. `new-doc-id` is the one executable
# in the tree, and losing that bit would ship a skill whose documented invocation
# cannot run.
_V115_FILES: dict[str, tuple[int, str]] = {
    "README.md": (0o644, "6391eb8b7a2794ed4d549bd29df5c2592283f48096e7804d4cadf214fbbe305b"),
    "adopt.md": (0o644, "1053db0fca9016d126c35555a0b4ac670a223c7fb21345806c9925b1b4a51b6e"),
    "agent-summary.md": (0o644, "fa9c8b26277e9c39140c33b1b6bad32a19191814614106f09976107c7e6bb8a2"),
    "agents-instructions.md": (
        0o644,
        "28be5f6bc3587b43537ffc7dea93b120100a8f48835391b2b4dc1f2d06ddcb76",
    ),
    "artifacts/agent-summary.md": (
        0o644,
        "a81bc3479ea8e475255313472fc05fcc153a2b2687ad82b7bac63920e4047feb",
    ),
    "claude-instructions.md": (
        0o644,
        "7053e17f6056856215a0b55538858e271839740aba5dcab3d793c6ee1b5b48c1",
    ),
    "config.schema.json": (
        0o644,
        "50aa2555af898ce83787d4a8c9735a8ee37a252ee57f1fdd62992b134e4e590c",
    ),
    "examples/concept.example.md": (
        0o644,
        "32abd4154a13b175539719630422d80e1a0f6e5d997ba9e24bbd1ec0f67d5054",
    ),
    "examples/note.example.md": (
        0o644,
        "e8bdd86aa1aa9752026b5fae95d96173e4a0d483d3857ea07e9c41a0867bc649",
    ),
    "examples/runbook.example.md": (
        0o644,
        "191db9e43be66b6be2090692dac8894519f24524ea14d9d05c074d5dbba939c2",
    ),
    "field-values.md": (0o644, "a5e665d06c509c39ce09b56dd8978db1ae47b94136f2e909e0c323a2e214499d"),
    "payload.toml": (0o644, "dec2f68c1588d1505d9d06980316c0ccb6f6f94ca7fbe9df8af03a27c5fb247e"),
    "providers/frontmatter.py": (
        0o644,
        "2ba23981b11d1a6bc5adca4d263173e5b5577c01aee508d173ae6ad997bb58d6",
    ),
    "resources/legacy-markdown-frontmatter-skill.md": (
        0o644,
        "b4bbac003ee8f0a30dfeae892c145a53bc6002ad162c85a0834553fefd9093a2",
    ),
    "resources/legacy-validate-standards.yml": (
        0o644,
        "931900b2811dd8b369836a5e0f8dcc4b7e3de42a447a78dc5d93164c78d0125f",
    ),
    "resources/self-host-validate-markdown-frontmatter.yml": (
        0o644,
        "9380a06bde688204777f22db99c0bf547615e9db32f47cb12331766efaf0ff31",
    ),
    "schemas/content.schema.json": (
        0o644,
        "760d819048c1f2a153e72227c940f36eed96deb5e2336e802f34caa37ccf14b3",
    ),
    "schemas/findings.schema.json": (
        0o644,
        "b9b10baef03565b623509c63c3d7cd3fea18021ac11307c5e887b3aa698d75de",
    ),
    "schemas/markdown-frontmatter.schema.json": (
        0o644,
        "f19943b7f68c02bedd25214d7184b2e5a8909b9d8a9aef236794b2b389e9952a",
    ),
    "schemas/migration-report.schema.json": (
        0o644,
        "e2b4e1d8fc60e60a94dfa94c74df645e86523ec077dd5e0548a3445facd0574d",
    ),
    "schemas/mutation-plan.schema.json": (
        0o644,
        "8c4fa5da614ef247d9f21d58f2a4bc533ed7b8205cb8221f1559c9893fdd57fd",
    ),
    "schemas/provider-input.schema.json": (
        0o644,
        "5cfe44f47780c10b221f9d4fc7c9752a0a5974d7a4173f60780558a1b6fce632",
    ),
    "skills/markdown-frontmatter/SKILL.md": (
        0o644,
        "585f2a1337da626be904f375677b9fb9997acea2827702471dc3741e1c77bd43",
    ),
    "skills/markdown-frontmatter/agents/openai.yaml": (
        0o644,
        "d63c2c63683e78fa9adb10e7004fe9315b18a069240c4457e39cdc167951716c",
    ),
    "skills/markdown-frontmatter/scripts/new-doc-id": (
        0o755,
        "abec9fc9e78390949320dc0b0a9e63d2d6a9959990068782ec6d60596fcf14b5",
    ),
    "structure.md": (0o644, "17de59d59bd50636bb3bf626c2479518e20b2a28a368f8a12e4aa389acc3635f"),
    "templates/concept.md": (
        0o644,
        "da264b3bbf5c6ffadc54514a0d5e0ce843a93689ec3f10027c840b2fc94a5a03",
    ),
    "templates/frontmatter-minimal.yml": (
        0o644,
        "776944c57280aa3e2e622f02d56f93e48a7e098ddabcdab790a5a1fd0d4d9edb",
    ),
    "templates/frontmatter-standard.yml": (
        0o644,
        "c2a7b0e8033155afbb0ad6b420f351e9398753cb91c12a5336e4160239447de1",
    ),
    "templates/note.md": (
        0o644,
        "2302878839002ec7ac1341d247eb366fef775f0ed2693727771528cb33139930",
    ),
    "templates/repo-pages/README.directory.template.md": (
        0o644,
        "bc248ce21493501820f01c52f64a611152020749b67fbda689a179d95aca5b48",
    ),
    "templates/repository-frontmatter-adr.md": (
        0o644,
        "8aa133f97c03c34d59a4dee7c2a4f55dae059176543da54c9ceb082df718e1e2",
    ),
    "templates/research.md": (
        0o644,
        "c7e65ef026866263459f04379c58d569d5cda5d5f654716d983aed50d938bccf",
    ),
    "templates/runbook.md": (
        0o644,
        "92f72422e4284e7ceda08cf6fbf2bd00932cb6cfc59a89b7a72f165ee2ab5b4d",
    ),
    "templates/spec.md": (
        0o644,
        "1298f3e9be8aff4a8d59ed6ae8deaab8108c3956e48e1510b13c726498d26e57",
    ),
    "validate-markdown-frontmatter.caller.yml": (
        0o644,
        "6eb151ca271e7e869d10378175a9c9d30c4fb8c33e4ea54e927ec6645b68b651",
    ),
    "workflow-job.self-hosted.yml": (
        0o644,
        "ed9d0ef8a515d2409bf2f916675de4848cf4311a5a266606fc5045c9d3b7b403",
    ),
    "workflow-job.yml": (0o644, "c3e9fce5de356b728481c565f1262f0421b1eb9652018f0022a741ba48fdd1c0"),
    "workflow-name.yml": (
        0o644,
        "1fb1ff15ea473a338ab301633364d875a68837e547e148e0c5a6ce6ccfc576c2",
    ),
    "workflow-on.yml": (0o644, "a30345f577f7e40934be6a9f7be3cf9f36f8da457d990e3d8b30613ea1750a86"),
    "workflow-permissions.yml": (
        0o644,
        "e8f2263b0413f25128aa11d16dd3ae0ef6b0c660fb5b1dc08fe71e0a7daabb4b",
    ),
}


def _files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path for path in payload_tree(root) if path.is_file()
    }


def _payload(root: Path) -> InstalledPayload:
    manifest = load_payload_manifest(root / "payload.toml")
    return InstalledPayload(root, manifest, validate_payload_integrity(root, manifest))


def _options(root: Path, configured: JsonObject | None = None) -> JsonObject:
    payload = _payload(root)
    return load_option_schema(root, payload.manifest).resolve_options(configured or {})


def _family_versions() -> dict[str, dict[str, object]]:
    raw = tomllib.loads((_FAMILY / "standard.toml").read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["versions"]}


def _catalog_entries() -> dict[str, dict[str, object]]:
    raw = tomllib.loads(_CATALOG.read_text(encoding="utf-8"))
    return {entry["version"]: entry for entry in raw["packages"] if entry["id"] == _STANDARD}


def _callout(root: Path) -> str:
    lines = [
        line
        for line in (root / _SKILL).read_text(encoding="utf-8").splitlines()
        if line.startswith(_CALLOUT_OPENING)
    ]
    assert len(lines) == 1, lines
    return lines[0]


def _restamp(text: str) -> str:
    """Rewrite the predecessor's version stamps to the successor's.

    Applied to 1.15 text, this yields what a pure version-stamp copy would contain,
    so any remaining difference from 1.16 is content rather than identity.
    """
    return (
        text.replace("/v5.27.0/", "/v5.30.0/")
        .replace(f"{_STANDARD}@{_PREDECESSOR}", f"{_STANDARD}@{_VERSION}")
        .replace(f"versions/{_PREDECESSOR}/", f"versions/{_VERSION}/")
        .replace(f"Frontmatter {_PREDECESSOR} ", f"Frontmatter {_VERSION} ")
    )


def test_markdown_frontmatter_1_16__id_callout__drops_the_migration_relative_sentence() -> None:
    """The defect itself, checked against the whole skill and not only the callout."""
    skill = (_V116 / _SKILL).read_text(encoding="utf-8")

    assert _REMOVED_SENTENCE not in skill
    assert "no longer pass" not in skill
    # The sentences that carry the rule stay: dropping them along with the
    # migration note would leave the callout without the enforced error text.
    callout = _callout(_V116)
    assert callout.startswith(f"{_CALLOUT_OPENING} `markdown-frontmatter@1.16` enforces")
    assert callout.endswith("**fails validation** with `prefix '<x>' is not a valid doc_type`.")


def test_markdown_frontmatter_1_16__predecessor_callout__still_carries_the_sentence() -> None:
    """Guard the fix against a silent revert or a mistaken edit of released bytes."""
    assert _callout(_V115).endswith(f" {_REMOVED_SENTENCE}")


def test_markdown_frontmatter_1_16__skill__differs_only_by_the_sentence_and_stamps() -> None:
    predecessor = _restamp((_V115 / _SKILL).read_text(encoding="utf-8"))
    successor = (_V116 / _SKILL).read_text(encoding="utf-8")

    assert successor == predecessor.replace(f" {_REMOVED_SENTENCE}", "", 1)
    assert predecessor.count(_REMOVED_SENTENCE) == 1


def test_markdown_frontmatter_1_16__successor__moves_only_the_reviewed_surface() -> None:
    predecessor_files = _files(_V115)
    successor_files = _files(_V116)

    assert successor_files.keys() == predecessor_files.keys()
    changed = {
        relative
        for relative, path in predecessor_files.items()
        if successor_files[relative].read_bytes() != path.read_bytes()
    }
    assert changed == _SUCCESSOR_CHANGES
    for relative, path in predecessor_files.items():
        assert successor_files[relative].stat().st_mode & 0o777 == path.stat().st_mode & 0o777

    # Pure version-stamp files carry no prose change at all, so every occurrence of
    # the predecessor version or release tag moves; none of them names 1.15 as
    # history the way README.md's package-history paragraph does.
    for relative in ("adopt.md", "agent-summary.md", "artifacts/agent-summary.md"):
        before = (_V115 / relative).read_text(encoding="utf-8")
        before = before.replace(_PREDECESSOR, _VERSION).replace("v5.27.0", "v5.30.0")
        assert (_V116 / relative).read_text(encoding="utf-8") == before, relative


def test_markdown_frontmatter_1_16__option_surface__is_unchanged() -> None:
    assert _options(_V116) == _options(_V115)
    assert (_V116 / "config.schema.json").read_bytes() == (
        _V115 / "config.schema.json"
    ).read_bytes()


def test_markdown_frontmatter_1_16__predecessor_tree__stays_exact() -> None:
    actual = {
        relative: (stat.S_IMODE(path.stat().st_mode), hashlib.sha256(path.read_bytes()).hexdigest())
        for relative, path in _files(_V115).items()
    }
    assert actual == _V115_FILES
    assert (
        validate_payload_integrity(
            _V115, load_payload_manifest(_V115 / "payload.toml")
        ).aggregate_digest.value
        == _V115_AGGREGATE
    )


def test_markdown_frontmatter_1_16__catalog_roles__moved_with_the_cut() -> None:
    entries = _catalog_entries()

    assert entries[_VERSION]["role"] == "retained"
    assert entries[_PREDECESSOR]["role"] == "retained"
    # The catalog digest and the family index digest are two independent
    # declarations of one payload aggregate; a cut that moves only one of them
    # is exactly the drift PC-CATALOG-DIGEST-REPLACED reports at release time.
    aggregate = _payload(_V116).integrity.aggregate_digest.value
    assert entries[_VERSION]["digest"] == aggregate
    assert _family_versions()[_VERSION]["digest"] == aggregate


def test_markdown_frontmatter_1_16__documentation_urls__name_the_release_that_ships_them() -> None:
    for relative in _DOC_URL_BEARERS:
        text = (_V116 / relative).read_text(encoding="utf-8")
        assert _SUCCESSOR_DOC_URL in text, relative
        assert _PREDECESSOR_DOC_URL not in text, relative
        assert "v5.27.0" not in text, relative


def test_markdown_frontmatter_1_16__machine_readable_payload__carries_no_1_15_reference() -> None:
    """Guard the copied-payload failure mode: constants left pointing at 1.15.

    TOML comments are stripped because they legitimately record which predecessors
    owe no migration edge; Markdown is excluded because history prose names 1.15.
    """
    stale = {
        relative
        for relative, path in _files(_V116).items()
        if path.suffix in {".json", ".toml", ".yml"}
        and re.search(
            r"(?<![\d.])1[.-]15(?!\d)",
            re.sub(r"#.*", "", path.read_text(encoding="utf-8")),
        )
    }
    assert stale == set()

    schema = (_V116 / "schemas/provider-input.schema.json").read_text(encoding="utf-8")
    assert '"version": { "const": "1.16" }' in schema


def test_markdown_frontmatter_1_16__migration_edges__retarget_without_a_new_edge() -> None:
    """Both skill twins are whole-file managed targets, so ordinary reconcile delivers it."""
    manifest = load_payload_manifest(_V116 / "payload.toml")

    assert {migration.from_endpoint.value for migration in manifest.migrations} == {
        "legacy:v4-markdown-frontmatter"
    }
    assert [migration.to_endpoint.value for migration in manifest.migrations] == ["package:1.16"]
    assert [migration.id for migration in manifest.migrations] == ["legacy-v4-to-1-12"]
    skill_policies = {
        artifact.id: artifact.policy.value
        for artifact in manifest.artifacts
        if artifact.source.original == _SKILL
    }
    assert skill_policies == {"skill": "managed", "skill-claude": "managed"}


def test_markdown_frontmatter_1_16__projection_and_index__are_complete() -> None:
    source_files = {relative: path.read_bytes() for relative, path in _files(_V116).items()}
    projected_links = {
        path.relative_to(_PROJECTION_116).as_posix(): path
        for path in payload_tree(_PROJECTION_116)
        if path.is_symlink()
    }

    assert projected_links.keys() == source_files.keys()
    for relative, link in projected_links.items():
        assert not link.readlink().is_absolute()
        assert link.resolve(strict=True).read_bytes() == source_files[relative]
    assert not [
        path for path in payload_tree(_PROJECTION_116) if path.is_file() and not path.is_symlink()
    ]

    family = load_family_manifest(_FAMILY / "standard.toml")
    indexed = {entry.version.value: entry for entry in family.versions}
    assert indexed["1.16"].payload.original == "versions/1.16/payload.toml"
    assert indexed["1.16"].digest == _payload(_V116).integrity.aggregate_digest
    assert "markdown-frontmatter@1.16" in (_ROOT / "standards/catalog.md").read_text(
        encoding="utf-8"
    )
