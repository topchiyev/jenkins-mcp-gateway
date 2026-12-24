# Spec Delta

## MODIFIED Requirements

### Requirement: MCP OAuth discovery and authorization
The gateway SHALL expose HTTPS MCP resource metadata, OAuth server metadata, client registration, and authorization-code flow requiring S256 PKCE. Redirects SHALL be restricted to approved ChatGPT and Claude callbacks. Tokens SHALL be bound to the MCP resource and registered client.

#### Scenario: Connect ChatGPT
- **WHEN** ChatGPT initializes the protected MCP endpoint without a token
- **THEN** it receives a 401 challenge linking to discovery metadata and can register an OAuth client
- **AND** invalid redirects, resources, reused codes, and incorrect PKCE verifiers are rejected

## ADDED Requirements

### Requirement: Claude OAuth callback compatibility
The gateway SHALL accept registration for `https://claude.ai/api/mcp/auth_callback` and `https://claude.com/api/mcp/auth_callback` alongside existing approved ChatGPT callbacks. Claude callbacks SHALL match those exact URLs. Authorization and token exchange SHALL enforce the registered callback, S256 PKCE, resource binding, and existing Jenkins consent and permissions.

#### Scenario: Connect Claude using a documented callback
- **WHEN** Claude registers either documented callback and completes consent with valid S256 PKCE
- **THEN** the gateway issues OAuth credentials and forwards MCP requests as the consenting Jenkins user

#### Scenario: Reject callback lookalikes
- **WHEN** registration includes a Claude callback with a different scheme, host, port, path, query, fragment, or user information
- **THEN** the gateway rejects registration with `invalid_redirect_uri` without creating a client

#### Scenario: Bind the callback to the registered client
- **WHEN** a client registered for one approved callback requests authorization using another callback or exchanges a code with a different callback
- **THEN** the gateway rejects the request and does not grant access through that callback
