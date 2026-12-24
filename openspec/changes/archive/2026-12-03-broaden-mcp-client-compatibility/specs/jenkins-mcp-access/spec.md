# Spec Delta

## MODIFIED Requirements

### Requirement: MCP OAuth discovery and authorization
The gateway SHALL expose HTTPS MCP resource metadata, OAuth server metadata, client registration, and authorization-code flow requiring S256 PKCE. Redirects SHALL be restricted to approved ChatGPT and Claude callbacks and the desktop loopback callbacks defined below. Tokens SHALL be bound to the MCP resource and registered client.

#### Scenario: Connect ChatGPT
- **WHEN** ChatGPT initializes the protected MCP endpoint without a token
- **THEN** it receives a 401 challenge linking to discovery metadata and can register an OAuth client
- **AND** invalid redirects, resources, reused codes, and incorrect PKCE verifiers are rejected

## ADDED Requirements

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
