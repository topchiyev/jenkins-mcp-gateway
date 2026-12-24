## Why

The gateway's OAuth callback allowlist only covers ChatGPT and Claude. Pi supports the gateway's Streamable HTTP transport and dynamic client registration, but uses a local browser callback that the gateway currently rejects.

## What Changes

- Support Pi and other desktop MCP clients that use dynamic client registration with a literal loopback `/callback` URI and S256 PKCE. Pi is the first client to verify.
- Preserve the existing ChatGPT and Claude callback rules, Jenkins consent and permissions, and exact matching to the registered callback during authorization and token exchange.
- Document which clients can use the loopback flow and how to verify Pi sign-in without starting a build or changing a job.
- Do not add arbitrary HTTPS callbacks, Client ID Metadata Documents, legacy SSE transport, or an authentication bypass in this change.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `jenkins-mcp-access`: Extend MCP OAuth registration to a narrowly defined class of desktop loopback callbacks.

## Impact

Affects callback validation in `gateway.py`, simulated OAuth coverage in `tests/test_gateway.py`, and client setup in `README.md`. No change to the MCP endpoint, Jenkins configuration, or stored OAuth state format is planned.
