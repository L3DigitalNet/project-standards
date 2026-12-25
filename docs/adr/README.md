---
schema_version: '1.1'
id: 'index-a3d7k2-architecture-decision-records'
title: 'Architecture Decision Records'
description: 'Index of the project-standards Architecture Decision Records, including the SPEC-MT01 meta-repository readiness decisions.'
doc_type: 'index'
status: 'active'
created: '2026-07-07'
updated: '2026-12-25'
reviewed: '2026-08-10'
owner: 'Chris Purcell / L3DigitalNet'
consumer: 'mix'
tags:
  - 'adr'
  - 'index'
  - 'decision'
aliases: []
related:
  - 'docs/specs/2026-07-07-project-standards-meta-repo-mcp-readiness-spec.md'
  - 'standards/adr/versions/1.5/README.md'
  - 'docs/reviews/adr-conformance/2026-08-05-1941-adr-1-4-conformance-assessment.md'
  - 'standards/standard-bundle-authoring/README.md'
  - 'standards/markdown-frontmatter/README.md'
  - '.standards/config.toml'
  - 'docs/specs/2026-07-10-consumer-standards-control-plane-spec.md'
  - 'docs/specs/archive/2026-07-10-root-artifact-ownership-semantic-composition-design.md'
  - 'docs/adr/adr-0023-unified-consumer-standards-control-plane.md'
  - 'docs/adr/adr-0024-catalog-scoped-package-version-channels.md'
  - 'docs/adr/adr-0025-mcp-service-and-sdk-boundary.md'
  - 'docs/adr/adr-0026-mcp-local-read-only-transport.md'
  - 'docs/adr/adr-0027-adopt-go-alongside-python-with-neutral-tooling.md'
  - 'docs/adr/adr-0029-agents-root-allocation.md'
  - 'docs/adr/adr-0030-command-provider-execution-boundary.md'
  - 'docs/adr/adr-0031-integration-branch-admission-model.md'
  - 'docs/adr/adr-0032-repository-level-instruction-file-target.md'
---

# Architecture Decision Records

Decisions governing the `project-standards` repository, recorded in [MADR](https://adr.github.io/madr/) form. See the [ADR 1.5 standard](../../standards/adr/versions/1.5/README.md) for the format, the id/filename convention (the `id` embeds the repo name; the filename omits it), the decision-boundary rules every record here is authored to, and the amendment vocabulary this corpus uses. The [family landing page](../../standards/adr/README.md) always names the version this repository currently resolves.

ADRs **0001–0013** capture the original meta-repository readiness decisions from [SPEC-MT01](../specs/2026-07-07-project-standards-meta-repo-mcp-readiness-spec.md) §8.3, accepted on 2026-07-07. ADRs **0014–0022** record repository field-value policy, local scope, packaged skills and hooks, adoption, lifecycle, provenance, and package versioning. ADR **0023** establishes the unified consumer control plane and supersedes ADRs 0003, 0008, and 0017. ADR **0024** establishes catalog-scoped package channels and supersedes ADR 0020. ADRs **0025** and **0026** record the MCP-server decisions (SPEC-MS01 §8.3): the service and SDK boundary, and the v1 local read-only transport surface. Both were accepted on 2026-07-28 at the `SPEC-RD01` Step 09 decision gate. ADR **0027** adopts a neutral Go tooling lane alongside Python. ADR **0028** records how a create-only package artifact is refreshed in a consumer repository. ADR **0029** allocates the platform-owned `.agents/` root by artifact class. ADR **0030** defines the shared bounded provider runner and the first native command-provider ABI for `linux/amd64`. ADR **0031** defines the branch and admission classes for a long-lived integration branch, the Agent Handoff exemption, and the classifier that enforces them.

## Reading this corpus

**Amendment and supersession.** A record that was replaced outright carries `status: superseded` and `superseded_by`. A record whose decision was only partly changed stays `active` and carries the change as an amendment: a blockquote note between the title and Context and Problem Statement, plus reciprocal `project.amends` and `project.amended_by` entries when a later ADR is the source. Several notes share one blockquote, oldest first. Amendments are cumulative and are never edited away, so an amended record reads as what was accepted plus what changed afterwards.

That discipline is now applied rather than merely intended. The [2026-08-05 conformance assessment](../reviews/adr-conformance/2026-08-05-1941-adr-1-4-conformance-assessment.md) found three substantive changes to active decisions — ADR 0006's mechanism replaced, ADR 0004's guarantee duplicated by a different model, ADR 0002's claim narrowed twice — that had been made through neither amendment nor supersession, because no sanctioned form for partial amendment existed before `adr` 1.5. All three are now recorded on both records.

**Evidence versus current authority.** A record's `source` list and its More Information links are the evidence the decision was made against, frozen at the version cited. The source archive preserves released payloads after they leave the distribution, so those links keep resolving. They are not a recommendation to read that version now. `related` and body prose point at current authority. Where an older version is cited as evidence, prefer the family landing page for what to read today.

| ADR | Title | Decision | Status |
| --- | --- | --- | --- |
| [0001](adr-0001-standard-bundle-authoring-contract.md) | Standard Bundle Authoring Contract | D-001 | active |
| [0002](adr-0002-manifest-first-standard-discovery.md) | Manifest-First Standard Discovery | D-002 | active |
| [0003](adr-0003-separate-standard-and-artifact-manifests.md) | Separate Standard and Artifact Manifests | D-003 | superseded by 0023 |
| [0004](adr-0004-authority-map-and-conflict-free-composition.md) | Authority Map and Conflict-Free Composition | D-004 | active |
| [0005](adr-0005-stable-generic-agent-tooling-interface.md) | Stable Generic Agent and Tooling Interface | D-005 | active |
| [0006](adr-0006-standard-provider-plugin-model.md) | Standard Provider and Plugin Model | D-006 | active |
| [0007](adr-0007-standard-graph-validation-gate.md) | Standard Graph Validation Gate | D-007 | active |
| [0008](adr-0008-consumer-config-namespace-registry.md) | Consumer Config Namespace Registry | D-008 | superseded by 0023 |
| [0009](adr-0009-agent-summary-and-canonical-standard-split.md) | Agent Summary and Canonical Standard Split | D-009 | active |
| [0010](adr-0010-standard-resource-uris-and-index.md) | Standard Resource URIs and Index | D-010 | active |
| [0011](adr-0011-dogfood-consumer-fixtures-for-standards-composition.md) | Dogfood Consumer Fixtures for Standards Composition | D-011 | active |
| [0012](adr-0012-mcp-readiness-before-server-implementation.md) | MCP Readiness Before Server Implementation | D-012 | active |
| [0013](adr-0013-independent-standard-packages-and-relationship-taxonomy.md) | Independent Standard Packages and Relationship Taxonomy | D-013 | active |
| [0014](adr-0014-markdown-frontmatter-field-value-policy.md) | Markdown Frontmatter Field Value Policy | local | active |
| [0015](adr-0015-exclude-standards-from-local-frontmatter-scope.md) | Exclude Standards from Local Frontmatter Scope | local | active |
| [0016](adr-0016-package-markdown-frontmatter-skill-with-standard.md) | Package Markdown Frontmatter Skill with Standard | local | active |
| [0017](adr-0017-unified-standard-adoption-methodology.md) | Unified Standard Adoption Methodology | local | superseded by 0023 |
| [0018](adr-0018-standard-package-lifecycle-methodology.md) | Standard Package Lifecycle Methodology | local | active |
| [0019](adr-0019-packaged-artifact-parity-and-provenance.md) | Packaged Artifact Parity and Provenance | local | active |
| [0020](adr-0020-standard-package-versioning-methodology.md) | Standard Package Versioning Methodology | local | superseded by 0024 |
| [0021](adr-0021-standard-packaged-skill-installation-methodology.md) | Standard-Packaged Skill Installation Methodology | local | active |
| [0022](adr-0022-standard-packaged-hook-installation-methodology.md) | Standard-Packaged Hook Installation Methodology | local | active |
| [0023](adr-0023-unified-consumer-standards-control-plane.md) | Unified Consumer Standards Control Plane | local | active |
| [0024](adr-0024-catalog-scoped-package-version-channels.md) | Catalog-Scoped Package Version Channels | local | active |
| [0025](adr-0025-mcp-service-and-sdk-boundary.md) | MCP Service and SDK Boundary | local | active |
| [0026](adr-0026-mcp-local-read-only-transport.md) | MCP Local Read-Only Transport | local | active |
| [0027](adr-0027-adopt-go-alongside-python-with-neutral-tooling.md) | Adopt Go Alongside Python with Neutral Tooling | local | active |
| [0028](adr-0028-create-only-artifact-refresh.md) | Create-Only Artifact Refresh | local | active |
| [0029](adr-0029-agents-root-allocation.md) | .agents Root Allocation | local | active |
| [0030](adr-0030-command-provider-execution-boundary.md) | Command Provider Execution Boundary | local | active |
| [0031](adr-0031-integration-branch-admission-model.md) | Integration-Branch Admission Model and Its Enforcement | local | review |
| [0032](adr-0032-repository-level-instruction-file-target.md) | Repository-Level Instruction File Target | local | active |
