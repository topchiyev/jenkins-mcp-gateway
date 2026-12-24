# Design

## Context

The installer copies individual files and checks HTTP success on loopback. A checkout and tags are not available at runtime.

## Goals / Non-Goals

Identify the running gateway consistently across source and installed copies. Do not expose hostnames, commit identifiers or controller details. No publication or deployment in this change.

## Decisions

- Store plain SemVer in the root VERSION file. Read it relative to gateway.py at startup, not per request, so replacing files does not change the reported version before restart.
- Include VERSION in the install manifest. Preserve the existing health status and add only version.
- Link a README badge to CHANGELOG.md and check consistency against VERSION. Use the v prefix only for presentation and release tags. Do not claim a publication date before release.

## Risks / Trade-offs

- Partial packaging → verify VERSION before installing and test a staged directory without Git.
- Documentation drift → check the badge and current changelog entry against the canonical version.
