# Proposal

## Why

Hosted MCP clients with valid HTTPS callbacks cannot register unless the gateway recognizes their vendor and path. Each new integration currently needs a gateway change.

## What Changes

- Accept structurally valid HTTPS callbacks for all supported client authentication methods. Treat existing ChatGPT and Claude URLs as examples, not trust anchors.
- Keep exact redirect binding, S256 PKCE, resource and client checks, and the narrow public-client HTTP loopback exception.
- Show the validated destination at consent and warn that any client can register and claim a familiar name. Explain the risk and callback rules in client and operator documentation.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `jenkins-mcp-access`: Replace vendor-specific registration restrictions with structural HTTPS validation and make the recipient of delegated access clear before consent.

## Impact

Future changes affect `gateway.py`, the consent template, `tests/test_gateway.py`, `README.md` and `docs/installation.md`. Existing registrations require no migration. No changes to Jenkins permissions, jobs, deployment, or token lifetimes are proposed.
