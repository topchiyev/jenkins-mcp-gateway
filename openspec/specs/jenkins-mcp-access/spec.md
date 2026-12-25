# jenkins-mcp-access Specification

## Purpose

Allow ChatGPT MCP clients to access Jenkins through OAuth using existing Jenkins identities and permissions.

## Requirements

### Requirement: MCP OAuth discovery and authorization
The gateway SHALL expose HTTPS MCP resource metadata, OAuth server metadata, client registration, and authorization-code flow requiring S256 PKCE. Redirects SHALL be restricted to the HTTPS and public HTTP loopback callbacks defined below. Authorization SHALL require an exact string match to a URI registered for the client. Code exchange SHALL require that same client and the exact URI selected at authorization. Tokens SHALL be bound to the MCP resource and registered client.

#### Scenario: Connect ChatGPT
- **WHEN** ChatGPT initializes the protected MCP endpoint without a token
- **THEN** it receives a 401 challenge linking to discovery metadata and can register an OAuth client
- **AND** invalid redirects, resources, reused codes, and incorrect PKCE verifiers are rejected

#### Scenario: Prevent redirect substitution
- **WHEN** authorization supplies an unregistered URI, including a change only to encoding, port, path or query
- **THEN** the gateway rejects the request without redirecting to that URI

#### Scenario: Prevent switching between registered callbacks
- **WHEN** a client registers two callbacks and exchanges a code issued for the first using the second
- **THEN** the gateway rejects the exchange without issuing tokens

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

### Requirement: Desktop MCP OAuth callback compatibility
Only public clients with `token_endpoint_auth_method=none` SHALL be permitted to register HTTP callbacks. The gateway SHALL accept only literal `http://127.0.0.1:<port>/callback` or `http://[::1]:<port>/callback` with one to five decimal port digits representing 1 to 65535, no user information, query or fragment. Authorization and token exchange SHALL require the exact registered URI, including its port.

#### Scenario: Connect a desktop MCP client
- **WHEN** a desktop client dynamically registers an allowed loopback callback and the Jenkins user signs in and consents with valid S256 PKCE
- **THEN** the gateway issues OAuth credentials and forwards MCP calls with the consenting user's Jenkins permissions

#### Scenario: Reject unsupported desktop callbacks
- **WHEN** a confidential client requests HTTP or an HTTP callback uses a non-loopback host, hostname alias, missing or invalid port, alternate path, user information, query or fragment
- **THEN** the gateway rejects registration with `invalid_redirect_uri` and creates no client, even if another URI in the same request is valid

#### Scenario: Reject callback substitution
- **WHEN** a client attempts authorization or token exchange with a different loopback host, port, or path than the one registered for that flow
- **THEN** the gateway rejects the request and issues no grant through the substituted callback

### Requirement: Gateway release identification
The gateway SHALL return HTTP 200 with JSON containing `status` equal to `ok` and `version` equal to the running gateway's semantic version on unauthenticated GET requests to `/mcp-oauth/health`. It SHALL NOT require Git metadata, Jenkins access or disclosure of deployment details.

#### Scenario: Check an installed release
- **WHEN** an operator checks health for a gateway installed from version `1.0.0` without a Git checkout
- **THEN** the response is HTTP 200 with `{"status":"ok","version":"1.0.0"}` and no upstream requests

### Requirement: Generic HTTPS callback registration
For all supported clients the gateway SHALL accept absolute HTTPS URIs with any valid nonempty host, optional decimal port (1–65535), any valid path (even empty) and optional query. It SHALL reject userinfo, fragments (even empty), malformed authority or escapes, raw whitespace, controls, backslashes and unsupported schemes. Registration SHALL require a list of 1–10 valid URI strings of at most 2048 characters each and preserve each unchanged.

#### Scenario: Register an independent hosted client
- **WHEN** a public or confidential client registers `https://client.example:8443/oauth/return?tenant=a` and `https://other.example`
- **THEN** both values are accepted unchanged and the first callback retains its query when OAuth response parameters are appended

#### Scenario: Connect Claude using a documented callback
- **WHEN** Claude registers `https://claude.ai/api/mcp/auth_callback` or `https://claude.com/api/mcp/auth_callback` and completes consent with valid S256 PKCE and resource binding
- **THEN** the gateway issues OAuth credentials and forwards MCP requests as the consenting Jenkins user

#### Scenario: Reject invalid registration atomically
- **WHEN** the redirect list violates a limit or contains any invalid entry, even alongside a valid callback
- **THEN** the gateway returns HTTP 400 with `invalid_redirect_uri` and creates no client

### Requirement: Inform consent for unverified clients
Before explicit consent, the gateway SHALL display the validated callback scheme, host and explicit port if present, separately from any unverified client name. It SHALL warn users to approve only trusted clients because approval delegates access under their Jenkins permissions.

#### Scenario: Client claims a familiar name
- **WHEN** a client named ChatGPT requests authorization for its registered `https://client.example:8443/return`
- **THEN** consent identifies `https://client.example:8443` and does not present the name as proof of identity
- **AND** declining grants no code or tokens
