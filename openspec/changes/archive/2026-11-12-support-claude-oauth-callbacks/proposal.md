# Proposal

## Why

Claude cannot register with the Jenkins OAuth gateway because registration currently permits only ChatGPT callbacks. Support Claude's documented remote MCP callbacks while preserving the existing authentication controls.

## What Changes

- Permit the exact HTTPS Claude callback on `claude.ai` and `claude.com` alongside the existing ChatGPT callback rules.
- Test registration, consent, token exchange, and MCP access using synthetic Claude clients, including rejection of lookalike and unregistered callbacks.
- Document Claude setup and the boundary between simulated verification and interactive production linking.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `jenkins-mcp-access`: Extend the approved callback allowlist from the [gateway baseline](../2026-11-12-add-jenkins-mcp-oauth-gateway/proposal.md) to include Claude and add a requirement covering its exact callback URLs. The baseline is synced before this delta during closeout.

## Impact

Changes [gateway.py](../../../../gateway.py), [gateway tests](../../../../tests/test_gateway.py), and [connection instructions](../../../../README.md). No dependency or state migration is needed. Deployment is outside this local fix and requires an explicit request.
