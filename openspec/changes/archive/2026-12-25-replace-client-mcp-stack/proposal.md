## Why

The gateway currently exposes Jenkins MCP lifecycle responses to clients and intercepts selected tool traffic. A later discovery failure can even return the first upstream page as success. Clients need one authoritative MCP server with predictable discovery. Planner's reported successful Team5 connection is a comparison target, not evidence of its implementation or the cause of any gateway failure.

## What Changes

- **BREAKING** Replace the entire public MCP stack at `/mcp-oauth/mcp`. Retire proxy pass-through, partial catalog fallback and legacy session reuse. Clients initialize anew.
- Use the official Python MCP SDK for stateless Streamable HTTP with JSON replies, local negotiation and request-scoped registration under the authenticated grant. No public session ID or legacy fallback.
- Keep Jenkins sessions private. Resolve ownership from complete catalogs, fail closed on routing changes and preserve human confirmation independently of client capabilities.
- Correlate redacted lifecycle, discovery, dispatch, approval and cleanup events across both sides.
- Use the static Planner comparison in reference.md for design. Reserve same-build live comparison for separately authorized acceptance, not development.
- Preserve OAuth and grant isolation, Jenkins communication, tool ownership rules, job semantics and human approvals.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `jenkins-mcp-access`: define the authenticated gateway's client MCP contract, including complete discovery and isolated routing. Existing job specifications remain unchanged.

## Impact

Future work affects the MCP route in `gateway.py`, the client protocol and catalog code in `mcp_tools.py`, session mapping, tests and client documentation. No Jenkins, OAuth policy, job workflow or infrastructure changes. This proposal authorizes no implementation, external access or rollout.
