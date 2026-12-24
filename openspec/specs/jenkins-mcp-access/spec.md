# jenkins-mcp-access Specification

## Purpose

Allow ChatGPT MCP clients to access Jenkins through OAuth using existing Jenkins identities and permissions.

## Requirements

### Requirement: MCP OAuth discovery and authorization
The gateway SHALL expose HTTPS MCP resource metadata, OAuth server metadata, client registration, and authorization-code flow requiring S256 PKCE. Redirects SHALL be restricted to approved ChatGPT and Claude callbacks and the desktop loopback callbacks defined below. Tokens SHALL be bound to the MCP resource and registered client.

#### Scenario: Connect ChatGPT
- **WHEN** ChatGPT initializes the protected MCP endpoint without a token
- **THEN** it receives a 401 challenge linking to discovery metadata and can register an OAuth client
- **AND** invalid redirects, resources, reused codes, and incorrect PKCE verifiers are rejected

### Requirement: Existing Jenkins identity and consent
The gateway SHALL use the existing Jenkins browser login and require explicit consent before granting access. It SHALL forward MCP calls with that user's Jenkins API identity, preserving Jenkins permission checks, without storing the user's password.

#### Scenario: Approve Jenkins access
- **WHEN** a signed-in Jenkins user approves an OAuth client
- **THEN** the gateway creates a dedicated user API token and grants MCP access as that user
- **AND** denying consent or invalid anti-forgery state produces no grant

### Requirement: Token lifecycle and isolation
The gateway SHALL encrypt upstream credentials, hash OAuth tokens at rest, expire access and refresh grants, rotate refresh tokens, and support revocation. MCP sessions SHALL be isolated by authorization grant.

#### Scenario: Refresh or revoke a connection
- **WHEN** an authorized client refreshes or revokes its token
- **THEN** refresh rotates credentials without changing the Jenkins identity, and revoked or expired grants cannot access MCP
- **AND** another grant cannot reuse its MCP session

### Requirement: Isolated gateway deployment
The gateway SHALL run as a separate loopback service behind the existing Jenkins HTTPS proxy, with protected state and documented rollback. Existing Jenkins UI and application deployment routes SHALL remain available.

#### Scenario: Install and verify
- **WHEN** the gateway is installed
- **THEN** public discovery and unauthenticated challenges work, the service survives restart, and existing Jenkins routes continue responding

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

### Requirement: Desktop MCP OAuth callback compatibility
For public clients, the gateway SHALL accept literal loopback HTTP callbacks at `127.0.0.1` or `[::1]` with an explicit decimal port from 1 to 65535 and the exact path `/callback`. The URI SHALL have no user information, query, or fragment. Authorization and token exchange SHALL require the exact registered URI, including its port.

#### Scenario: Connect a desktop MCP client
- **WHEN** a desktop client dynamically registers an allowed loopback callback and the Jenkins user signs in and consents with valid S256 PKCE
- **THEN** the gateway issues OAuth credentials and forwards MCP calls with the consenting user's Jenkins permissions

#### Scenario: Reject unsupported desktop callbacks
- **WHEN** registration requests a non-loopback host, hostname alias, missing or invalid port, alternate scheme or path, user information, query, or fragment
- **THEN** the gateway rejects that callback with `invalid_redirect_uri` and creates no client, even if another URI in the same request is valid

#### Scenario: Reject callback substitution
- **WHEN** a client attempts authorization or token exchange with a different loopback host, port, or path than the one registered for that flow
- **THEN** the gateway rejects the request and issues no grant through the substituted callback
