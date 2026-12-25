# Proposal

## Why

Operators cannot tell which gateway release is running from the health check. A project version also distinguishes gateway releases from the separate Jenkins controller version used for compatibility checks.

## What Changes

- Establish `VERSION` as the source of truth, starting at `1.0.0`.
- Include it in installations and report it alongside the existing health status.
- Add a README badge and changelog for the first public release. Reserve tagging and GitHub release creation for publication from clean history.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `jenkins-mcp-access`: Extend deployment verification with the installed gateway version.

## Impact

Affects release documentation, install.sh, gateway.py and local tests. No OAuth, state, Jenkins configuration or tool changes.
