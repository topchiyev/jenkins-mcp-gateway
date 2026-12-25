## Context

`gateway.py` authenticates the resource, binds upstream sessions and conditionally intercepts tool requests. `mcp_tools.py` can return the first native page after a later page fails. Neither behavior establishes why a client succeeds or fails. The design separates public protocol decisions from Jenkins communication.

## Goals / Non-Goals

Own the complete client conversation with one server implementation. Preserve the OAuth server, Jenkins HTTP and MCP integration, job handlers, schemas, permissions, transfers and approvals. Do not copy Planner, add client-specific branches, change Jenkins or introduce a second public endpoint.

## Decisions

### Stateless public server

Use the pattern documented in reference.md, not a port of Planner. Pin a compatible official Python MCP SDK and test its supported version matrix. Mount a request-scoped Streamable HTTP server at the existing resource behind Flask/Authlib via a bounded HTTP bridge; preserve status, challenge and media headers. The SDK owns JSON-RPC framing, validation, negotiation, registration and dispatch. No parallel parser or proxy path.

Validate trusted host, HTTPS and supplied Origin; authenticate case-insensitive Bearer and check resource, scope, expiry, consent and revocation on every request. Bind handlers only to that verified grant, never a username, client ID or supplied session header. Reject legacy session headers locally. Validate bounded single-message POSTs, content type and Accept; negotiate initialize locally (tools only), enforce supported protocol headers on later requests with the applicable SDK default when absent. Reply in JSON with matching IDs, accept notifications including initialized with empty 202, handle ping locally and return 405 for authenticated GET/DELETE. No public session issuance, readiness ledger, required prior list or stream. Close SDK resources after each request.

### Separate the two conversations

Keep `jenkins.py` and its transport contract intact. An internal adapter uses the existing consenting identity and Jenkins handshake, headers, session, paging, calls and close behavior, independently of public IDs. Open a private Jenkins conversation lazily per list or call, reuse it only within that operation and attempt bounded cleanup in finally even after cancellation, timeout or revocation. Never share across workers or grants. Recheck the grant before publication and execution; discard late results. Never relay bearer credentials to Jenkins or expose private session headers. Decode upstream JSON/SSE results, correlate IDs and encode public responses locally. Reject unsupported methods locally; never tunnel unknown traffic. A backend outage can prevent listing but cannot dictate public initialization.

### Publish only complete catalogs

For each list or call, validate every bounded Jenkins page and response ID, take the first occurrence of each name, then add noncolliding `job_tools.TOOLS`. Register the complete immutable set with original schemas and one handler per name for this request only. Never dispatch based on name alone. To prevent a changed collision silently redirecting a call, atomically pin the ownership of overlapping candidate names (all local names) in shared storage for the active grant on first complete resolution. Reject subsequent ownership drift before publication or execution; require fresh authorization for a changed mapping. This guard cannot authorize dispatch or replace live resolution. Never send local action or transfer handles upstream. Route once, with existing validation and permissions. Return a sanitized error on malformed pages, loops, timeouts or unknown outcomes. No partial success, stale routing, automatic mutation retries or alternate handler.

### Confirmation is independent of transport

Keep transfers and actions in their existing grant-bound store. Never infer URL elicitation from a protocol version, another request's initialize or a grant-wide flag. Use the existing URL elicitation response only with verified support attributable to this caller and operation; ordinary stateless calls lack that proof, so return the existing first-party browser link and resume instructions. Neither elicitation nor client confirmation counts as approval. Require matching signed-in human confirmation (including exact delete path), then separate single-use resume with existing expiry, permission and revision checks. Do not auto-answer upstream confirmation requests or forward unsupported interactions; fail closed.

### Trace without retaining session access

Associate a random non-authorizing diagnostic tag with the verified grant across workers until invalidation. Generate a fresh operation tag before authentication; rejected requests have no grant tag. Carry both where available through SDK, private adapter, job handling and delayed cleanup. Record admission, negotiation, notification, ping, discovery pages and totals, routing side, approval phase, result and close using typed fields and levels in the delta. Never log inputs, raw errors or exception text even via SDK or access logging.

## Risks / Trade-offs

- Complete discovery adds latency and depends on Jenkins availability. Keep existing byte/page limits and bounded waits; fail explicitly rather than hiding tools.
- Separate sessions complicate cleanup. Test concurrent refresh, disconnect and revocation across workers. Reject old session identifiers rather than interpreting them as new ones.
- Extra protocol translation can change results. Compare synthetic upstream request traces and tool fixtures before and after the rewrite, including errors and elicitation.

## Migration Plan

After separate approval, replace the public path in one cutover, document reconnect and retire old client handlers. Preserve OAuth grants, keys and encrypted data. No runtime fallback. Any separately authorized rollback restores the prior release with compatible state and requires fresh MCP initialization.

## Acceptance

Use baseline.md for authorized same-build Team5 comparison after offline testing. Record unsupported or unobserved steps separately. Live checks do not gate development.
