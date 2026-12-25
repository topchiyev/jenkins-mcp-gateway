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

### Requirement: Gateway-owned MCP lifecycle
The gateway SHALL be the sole public MCP server at `/mcp-oauth/mcp`. It SHALL use the official Python MCP SDK for stateless Streamable HTTP POST with JSON replies, local negotiation, bounded single-message validation, notifications and ping. It SHALL NOT issue or require public session IDs, depend on prior request state for readiness or invoke a legacy handler.

#### Scenario: Initialize independently of Jenkins
- **WHEN** an authorized client sends a valid supported initialize request while Jenkins MCP is unavailable
- **THEN** the gateway returns its own server information, negotiated version, tools capability only and the original request ID without a session header
- **AND** accepts `notifications/initialized` with empty HTTP 202 and answers ping locally

#### Scenario: Invalid request or unsupported method
- **WHEN** a client sends malformed JSON, a batch, invalid media or protocol headers, a legacy session ID or an unknown method
- **THEN** the gateway rejects it locally without contacting Jenkins or a job handler

#### Scenario: Public transport control
- **WHEN** an authenticated client sends GET or DELETE without a session header
- **THEN** the gateway returns 405 without contacting Jenkins

### Requirement: Isolated grant and private state
The gateway SHALL validate trusted host, HTTPS, supplied Origin and OAuth resource, scope, expiry and active consent on every request. It SHALL isolate registration and all persistent state by grant and confine Jenkins credentials and private session headers to the adapter. It SHALL attempt bounded private session cleanup after each operation, including cancellation.

#### Scenario: Concurrent grants
- **WHEN** separate grants for the same user issue simultaneous calls across workers
- **THEN** neither can reuse the other's registration, private session, transfers, capabilities or approvals
- **AND** revocation before dispatch prevents execution and late results cannot restore access

#### Scenario: Missing authorization
- **WHEN** a request presents a session without a valid bearer token
- **THEN** the gateway returns a 401 resource metadata challenge without contacting Jenkins

### Requirement: Safe structured lifecycle diagnostics
The gateway SHALL log structured events throughout the MCP lifecycle with stage, side (client, gateway or Jenkins), negotiated version, HTTP status, outcome, latency in ms and framing (JSON, SSE or none), marking unavailable fields unknown.

#### Scenario: Discovery completes
- **WHEN** discovery ends
- **THEN** report page, unique upstream, local addition and published tool counts

### Requirement: Diagnostic correlation
The gateway SHALL use independent random non-authorizing tags per verified grant and per request across admission, negotiation, notification, ping, discovery, dispatch destination, approval phase, result and private cleanup. Unauthenticated events SHALL use only the request tag.

#### Scenario: Cleanup after revocation
- **WHEN** revocation occurs before Jenkins cleanup finishes
- **THEN** cleanup events retain the operation and grant diagnostic tags without restoring access
- **AND** a new grant and request receive different tags

### Requirement: Diagnostic levels and redaction
The gateway SHALL use INFO for normal milestones, DEBUG for page detail, WARN for expected failures and ERROR for unexpected faults, with fixed failure categories (authorization, protocol, limit, timeout, upstream or internal). At every level it SHALL exclude raw identifiers, credentials, headers, payloads, cursors and free-form error text.

#### Scenario: Failed discovery with sensitive input
- **WHEN** a later Jenkins SSE page fails validation and contains sensitive values in its data and error text
- **THEN** a Jenkins-side protocol warning and gateway failure summary share the discovery operation tag and report zero tools published for this attempt in the summary
- **AND** no diagnostic at any level contains those values or raw client or Jenkins identifiers

### Requirement: Complete gateway discovery and deterministic invocation
The gateway SHALL resolve every bounded upstream page and register a complete request-local catalog and matching routes for the current grant on each list or call, without requiring a prior list. First upstream occurrence wins. It SHALL reject unknown names, changes in grant-pinned ownership of local names and attempts to forward local continuation handles. It SHALL preserve delegated Jenkins communication and job semantics without partial results or fallback.

#### Scenario: Collision on a later page
- **WHEN** a valid later Jenkins page includes the name of a local tool
- **THEN** the gateway lists that name once with its upstream definition alongside all other distinct tools and routes its invocation only to Jenkins

#### Scenario: Incomplete catalog
- **WHEN** a discovery page fails validation, exceeds limits, repeats a cursor or times out
- **THEN** the gateway returns a sanitized error and permits no calls against partial or stale routing until successful discovery

#### Scenario: Changed collision
- **WHEN** ownership changes between discovery and a subsequent call under the same grant
- **THEN** neither handler executes and the gateway requires fresh authorization for changed ownership

#### Scenario: Local mutation
- **WHEN** a client invokes a registered local mutation
- **THEN** the existing job handler enforces the same validation, identity and single-use human approval without forwarding the tool call to an upstream namesake

#### Scenario: Uncertain upstream outcome
- **WHEN** the upstream response is lost after dispatch
- **THEN** the gateway reports failure correlated to the client request without retry or local execution

### Requirement: Safe confirmation and elicitation
The gateway SHALL use URL elicitation only with verified support for the current caller and operation, otherwise provide the existing first-party browser approval link. Neither client confirmation nor elicitation SHALL authorize execution. Unsupported upstream confirmation exchanges SHALL fail closed.

#### Scenario: Capability ambiguity
- **WHEN** another request advertised URL support but the current call has no attributable capability evidence
- **THEN** return browser review and resume instructions without mutation

#### Scenario: Approval resume
- **WHEN** URL support is verified and the client receives an elicitation
- **THEN** execution still requires matching signed-in human approval of the exact action, including full path confirmation for deletion, and separate grant-bound resume
- **AND** denied, expired, changed or replayed actions cannot execute
