# Design

## Context

See [proposal](proposal.md) for the reported failure. Registration in [gateway.py](../../../../gateway.py) validates HTTPS ChatGPT hosts and paths before storing exact redirect URIs. Authlib handles later exact matching, PKCE, and grants. Existing tests use a synthetic Jenkins upstream.

## Goals / Non-Goals

Accept Claude's two documented remote MCP callbacks without broadening the allowlist to arbitrary clients. No database migration, Jenkins setting change, or deployment is needed for the local implementation.

## Decisions

- Add exact full-URL membership for the two Claude callbacks alongside the existing parsed ChatGPT rule. Full equality rejects query strings, fragments, user information, ports, and alternate paths. A domain-wide allowlist would grant unnecessary callback destinations.
- Retain the current ChatGPT rule and all Authlib grants. Parameterize flow tests over both providers' approved callbacks and all supported client authentication methods. Add callback substitution and lookalike rejection tests.
- Keep the existing dedicated Jenkins API-token naming for compatibility; client identity is shown through registered client metadata on consent.
- Source for the callbacks: [Anthropic's connector documentation](https://support.anthropic.com/en/articles/11503834-building-custom-connectors-via-remote-mcp-servers), whose indexed content documents both `claude.ai` and `claude.com`. The full article currently returns 404; the indexed callback guidance was cross-checked against current third-party integration documentation. No support-reference lookup or authenticated Claude trace is available.

## Risks / Trade-offs

- Callback changes by the provider → keep the allowlist explicit and cover both documented domains.
- Simulated success does not prove production Claude linking → record that the local tests do not perform real user login or consent.
- Both changes initially shared an unsynced capability → sync the gateway baseline first, then explicitly extend its callback requirement and add the distinct Claude requirement; retain the original change as the historical ChatGPT baseline.

## Migration Plan

After a separately requested deployment, use the existing installer and preserve signing/encryption keys and encrypted state together. Verify discovery and retry interactive Claude linking. Revert the source change through the established installation procedure if needed; no state schema changes are introduced.
