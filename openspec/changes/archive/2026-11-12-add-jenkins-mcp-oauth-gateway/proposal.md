# Proposal

## Why

The Jenkins MCP plugin accepts Jenkins API credentials, while an authenticated ChatGPT connection needs MCP OAuth discovery and authorization. Add a gateway that uses existing Jenkins accounts and permissions.

## What Changes

- Provide OAuth authorization-code authentication with S256 PKCE, client registration, refresh, revocation, and MCP resource metadata.
- Reuse the existing Jenkins browser login and require consent before creating a per-connection Jenkins API token.
- Proxy MCP as the consenting user; encrypt stored upstream credentials and keep OAuth secrets on the gateway host.
- Install a separate loopback service behind the existing Jenkins HTTPS proxy, with installation, verification, and rollback instructions.

## Capabilities

### New Capabilities

- `jenkins-mcp-access`: Authenticated MCP access through existing Jenkins users.

### Modified Capabilities

None.

## Impact

The gateway adds a service, protected state directory, and narrowly scoped nginx routes. It does not require restarting Jenkins or changing application deployments.
