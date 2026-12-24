# Spec Delta

## Purpose

Allow ChatGPT MCP clients to access Jenkins through OAuth using existing Jenkins identities and permissions.

## ADDED Requirements

### Requirement: MCP OAuth discovery and authorization
The gateway SHALL expose HTTPS MCP resource metadata, OAuth server metadata, client registration, and authorization-code flow requiring S256 PKCE. Redirects SHALL be restricted to approved ChatGPT callbacks. Tokens SHALL be bound to the MCP resource and registered client.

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
