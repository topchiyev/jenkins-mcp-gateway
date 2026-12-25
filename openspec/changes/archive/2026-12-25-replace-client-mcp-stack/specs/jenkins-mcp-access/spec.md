## ADDED Requirements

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
