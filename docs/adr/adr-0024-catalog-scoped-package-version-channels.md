---
schema_version: '1.1'
id: 'adr-0024-project-standards-catalog-scoped-package-version-channels'
title: 'ADR 0024: Catalog-Scoped Package Version Channels'
description: 'Defines non-breaking catalog defaults, opt-in breaking package candidates, durable accepted-major authorization, and catalog-major promotion.'
doc_type: 'adr'
status: 'active'
created: '2026-07-10'
updated: '2026-12-25'
reviewed: '2026-08-10'
owner: 'Chris Purcell / L3DigitalNet'
consumer: 'mix'
tags:
  - 'adr'
  - 'standards-platform'
  - 'versioning'
  - 'catalog'
aliases:
  - 'ADR 0024'
  - 'Catalog-scoped package version channels'
related:
  - 'docs/specs/2026-07-10-consumer-standards-control-plane-spec.md'
  - 'meta/versioning.md'
  - 'docs/adr/adr-0002-manifest-first-standard-discovery.md'
  - 'docs/adr/adr-0018-standard-package-lifecycle-methodology.md'
  - 'docs/adr/adr-0019-packaged-artifact-parity-and-provenance.md'
  - 'docs/adr/adr-0020-standard-package-versioning-methodology.md'
  - 'docs/adr/adr-0023-unified-consumer-standards-control-plane.md'
  - 'docs/adr/adr-0025-mcp-service-and-sdk-boundary.md'
  - 'docs/adr/adr-0026-mcp-local-read-only-transport.md'
supersedes:
  - 'adr-0020-project-standards-standard-package-versioning-methodology'
superseded_by: null
source:
  - 'docs/specs/2026-07-10-consumer-standards-control-plane-spec.md'
  - 'meta/versioning.md'
confidence: 'high'
visibility: 'internal'
license: null
project:
  decision_makers:
    - 'chris'
  consulted: []
  informed: []
  amends:
    - 'adr-0002-project-standards-manifest-first-standard-discovery'
    - 'adr-0018-project-standards-standard-package-lifecycle-methodology'
    - 'adr-0019-project-standards-packaged-artifact-parity-and-provenance'
  amended_by: []
---

# ADR 0024: Catalog-Scoped Package Version Channels

MADR status: **accepted**.

> **Amended 2026-08-09 (ADR 1.4 conformance assessment of 2026-08-05, finding C5).** The three amendments this record makes to earlier active decisions are now recorded reciprocally in `project.amends`: it narrows [ADR 0002](adr-0002-manifest-first-standard-discovery.md) by holding permanent per-release advertisement centrally rather than per family, and it carries the catalog-channel half of the lifecycle and provenance amendments already banner-noted on [ADR 0018](adr-0018-standard-package-lifecycle-methodology.md) and [ADR 0019](adr-0019-packaged-artifact-parity-and-provenance.md). Nothing this record decided changes.
>
> **Amended 2026-08-10 (#160 catalog-channel coupling).** This remains one active record: advertisement, selectors and authorization, promotion and release classification, and forbidden transitions were jointly determined because permanent advertisement is the shared substrate for each. Consumer and configuration readers should use [Catalog channels](#catalog-channels), [Candidate entry and retained tracks](#candidate-entry-and-retained-tracks), and [Candidate exit and transition](#candidate-exit-and-transition); release and operator readers should use [Catalog channels](#catalog-channels), [Catalog-major promotion](#catalog-major-promotion), and [Tool release classification](#tool-release-classification). The review coupling among those existing outcome subsections is accepted so their shared assumptions remain aligned. See [Amendments](#amendments).
>
> **Amended 2026-12-25 ([#294](https://github.com/L3DigitalNet/project-standards/issues/294)).** The owner replaced permanent advertisement with a rolling limit of three versions per family, effective with the next 5.x release after 5.31.0. The source repository preserves every released payload. See [Catalog channels](#catalog-channels) and [Tool release classification](#tool-release-classification).

## Context and Problem Statement

The `project-standards` distribution has one release identifier using the SemVer `MAJOR.MINOR.PATCH` grammar, while each standard package evolves on its own `major.minor` line. The distribution's release level follows the owner and package-composition policy below, not SemVer impact classification. Earlier policy treated package `latest` as the numerically highest bundled version and treated adding a package version as an ordinary additive tool release. That does not safely support publishing an opt-in breaking package major before the entire catalog is ready for another major release.

Consumers need automatic non-breaking updates within their chosen catalog line, exact pins when desired, and an explicit way to test breaking package candidates. Package authorization must remain durable across disable/re-enable without silently changing the ordinary default for other consumers.

How should tool releases, catalog majors, package versions, selectors, breaking candidates, and package-owned contract versions interact?

## Decision Drivers

- `version = 'latest'` must remain non-breaking for an unchanged catalog major.
- Breaking package versions should be publishable for opt-in testing before catalog-wide promotion.
- Candidate entry and exit must be explicit, reversible, and package/major scoped.
- Exact pins must remain exact.
- Accepted intent must survive reconciliation and disable/re-enable.
- Every advertised version must be installable offline from immutable payloads.
- Published payloads must remain immutable and recoverable through their historical tool releases.
- The distribution must bound the number of versions advertised per family.
- Tool, package, selector, and internal contract versions must remain distinct.

## Considered Options

- Make every breaking package major require an immediate `project-standards` major release.
- Let `latest` select the numerically highest package version.
- Require exact pins for every candidate and provide no durable accepted track.
- Use catalog-scoped default and candidate channels with explicit major authorization.

## Decision Outcome

Chosen option: **use catalog-scoped default and candidate channels with explicit major authorization**.

The version planes are distinct:

- The `project-standards` distribution uses the SemVer `MAJOR.MINOR.PATCH` grammar without deriving its release level from behavioral impact.
- A consumer selects the matching catalog major in `.standards/config.toml`.
- Each standard package release uses immutable `major.minor` identity.
- The consumer selects `latest` or an exact package version independently for each standard.
- A package option such as `contract_version` may select a supported schema or behavior contract inside the resolved package payload; it is not the package release version.

### Catalog channels

Within one catalog major, every installable package version is advertised with lifecycle/channel metadata. Each package declares one non-breaking default for ordinary `latest` resolution. Other advertised majors may be retained or breaking candidates.

Absent matching current authorization or a recorded accepted-major track, `latest` resolves only to the catalog's declared non-breaking default. It does not mean the numerically highest version. A same-major tool release may add compatible versions or advertise an opt-in breaking candidate without changing that default.

Every advertised version has a complete immutable payload embedded in the installed distribution. Catalog resolution never downloads package content.

Starting with the first 5.x release after 5.31.0, the catalog and its wheel and source distribution carry the newest three released package versions per family, or all versions for a family with fewer than three. Compare the numeric `major.minor` components, so `1.10` ranks above `1.9`. The limit includes defaults, retained versions, breaking candidates, reference-only versions, and internal versions. A release must satisfy both the retention limit and the catalog's default and channel rules.

Retirement ends advertisement in new releases. The repository preserves the immutable payload and the earlier tool tags that shipped it. An exact selector for a retired version fails reconciliation before apply. Consumers that need the retired version can use an immutable compatible tool release with matching workflow pins. Managed consumers reconcile to the current defaults with `latest` before the cutoff takes effect.

### Candidate entry and retained tracks

Entering a non-default package major requires explicit `--allow-major STANDARD_ID@TARGET_MAJOR` authorization and a declared migration path. Entry may combine authorization with `latest`, which selects the newest compatible version on the target major, or with an exact pin.

Successful entry writes a minimal accepted-major authorization record in the central lock, separate from enabled-package applied state. The record identifies the standard, accepted non-default major, and authorizing catalog lineage. The lineage is diagnostic provenance, not resolver input.

An accepted track survives ordinary reconciliation and package disablement. Re-enabling with `latest` resumes the accepted major without another flag and follows compatible updates within that major. If the catalog no longer advertises a compatible version, resolution fails closed; it never falls back to the ordinary default.

Exact selectors remain pinned even when an accepted track exists.

### Candidate exit and transition

Any non-promotion package-major transition requires authorization for the target major and a declared migration or rollback path. Exiting an accepted major requires an exact target version, including while the package is disabled.

Successful transition to another non-default major replaces the accepted-track record. Successful exit to the selected catalog's default major removes it. After an exact transition, changing that selector to `latest` on the already authorized major requires no new authorization.

Missing-lock recovery never reconstructs authorization history. A candidate selector without its accepted record must be reauthorized.

### Catalog-major promotion

Promoting a breaking candidate to the ordinary default requires a new `project-standards` catalog major. The consumer's explicit catalog-major transition authorizes the new catalog defaults for packages that followed the prior default; it does not require redundant per-package flags.

Exact selectors remain fixed. Accepted tracks on a different major remain sticky. Any accepted-track record matching the new default major is no longer exceptional and is removed whether the package is enabled or disabled.

The ordinary meaning of `latest` therefore changes only when the consumer explicitly opts into a new catalog major.

### Tool release classification

A matching tool and catalog major increment is the owner's MAJOR designation. When the owner has not designated a MAJOR, a package-version advance requires exactly MINOR and a release without one requires exactly PATCH.

Package-version advance is computed independently for each package ID from advertised catalog entries. A newly introduced package counts. For an existing package, only a newly advertised version greater than that package's prior advertised maximum counts. Internal and reference-only packages count; older retained history and unadvertised repository payloads do not.

Retiring a version below the newest-three cutoff is allowed within Catalog 5. A retirement alone leaves the advertised maximum unchanged and therefore qualifies for a PATCH release. The release gate still forbids dropping a family, removing a version within the retention window, deleting or mutating released payloads in the source repository, replacing catalog digests, downgrading a package default, mismatching tool and catalog majors, publishing a non-advancing tool version, and promoting a breaking default within the same catalog major. A matching-major breaking-default promotion is accepted as the owner's MAJOR designation when it meets the remaining release rules.

### Consequences

- Good, because ordinary `latest` consumers receive automatic compatible updates without surprise major transitions.
- Good, because breaking package lines can receive real opt-in testing before catalog-wide promotion.
- Good, because exact pins, accepted tracks, and default followers retain distinct intent.
- Good, because disable/re-enable does not silently revoke authorization or downgrade a package.
- Good, because catalog-major opt-in is the single boundary for promoted defaults.
- Neutral, because the central lock stores current exceptional authorization while Git history supplies historical auditability.
- Bad, because the resolver, release policy, migration graph, and compatibility suite become more complex.
- Good, because historical payloads no longer indefinitely increase distribution size and MCP discovery output.
- Bad, because an exact pin can age out on the moving v5 release line. Consumers that need it must pin an earlier compatible tool release.

### Confirmation

Resolver and release-policy tests cover ordinary defaults, exact pins, candidate entry through `latest` and exact selectors, authorization scope, same-major updates, disable/re-enable, unavailable retained tracks, exact-target exit, replacement/removal of authorization records, catalog promotion, missing-lock recovery, and offline installation of every advertised version.

### Amendments

**Amended 2026-08-10 (#160 catalog-channel coupling).** The [considered options](#considered-options) jointly determined the accepted outcome's advertisement, selector and authorization, promotion and release-classification, and forbidden-transition mechanics rather than leaving them independently separable: permanent advertisement supplies the shared catalog facts that selectors and authorization resolve, promotion makes a selected catalog default ordinary, and release classification and forbidden transitions preserve the resulting catalog history. This record therefore remains one active ADR rather than being split or superseded. For consumer and configuration work, read [Catalog channels](#catalog-channels), [Candidate entry and retained tracks](#candidate-entry-and-retained-tracks), and [Candidate exit and transition](#candidate-exit-and-transition). For release and operator work, read [Catalog channels](#catalog-channels), [Catalog-major promotion](#catalog-major-promotion), and [Tool release classification](#tool-release-classification). Review of a change that crosses these mechanics is intentionally coupled across those existing subsections; that cost is accepted to keep their shared assumptions aligned. This amendment explains the accepted decision and creates no policy beyond it.

**Amended 2026-12-25 (#294 package retention).** Releases through 5.31.0 carried every advertised version. The owner chose to replace that promise within 5.x to limit growth in the distribution and in MCP catalog discovery. The cutoff applies to advertisement and distribution. The earlier release tags remain the source for reproducing older selections.

## More Information

- Controlling specification: [`2026-07-10-consumer-standards-control-plane-spec.md`](../specs/2026-07-10-consumer-standards-control-plane-spec.md)
- Unified control-plane decision: [`adr-0023-unified-consumer-standards-control-plane.md`](adr-0023-unified-consumer-standards-control-plane.md)
- Repository versioning policy: [`meta/versioning.md`](../../meta/versioning.md)
