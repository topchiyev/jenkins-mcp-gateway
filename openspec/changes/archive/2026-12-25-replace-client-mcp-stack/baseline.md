# Reported baseline and live acceptance matrix

See reference.md for the static comparison. This table records reported runtime evidence only; fill gaps during separately authorized acceptance, not as a prerequisite to development. Source baseline: gateway 1.1.0 at `0d155e2`. No same-build Team5 wire traces are available in the checkout. The participant reports a successful Planner connection and a gateway discovery failure after authorization was saved. These are outcomes, not packet evidence.

| Stage | Planner | Gateway | Required comparison |
| --- | --- | --- | --- |
| OAuth challenge and metadata | Connected (participant report) | Authorization saved; consent completed | HTTP status, metadata presence, flow completion |
| Initialize | Unknown | Succeeded (client reached ready state) | Offered and negotiated version, advertised capability keys, session header presence |
| Initialized and ping | Unknown | Not observed (no client wire trace) | Notification status, empty body, request ID match as boolean |
| Discovery | Connected (participant report) | Connected: complete 32-tool catalog, ready after reconnect | Ordered methods, framing, page counts, HTTP status, RPC code or client error category |
| Call, GET, DELETE, reconnect | Unknown | Read-only calls `whoAmI` and `getStatus` OK; reconnect OK without session header; GET/DELETE not observed live | Supported methods, outcome, session header presence only; distinguish not reached from not observed |

## Acceptance log (2026-12-25, gateway v2.0.0)

- Fresh Team5 client connected through OAuth and consent; ready state confirmed; complete 32-tool catalog discovered (4.1).
- Permitted read-only upstream call (`whoAmI`, SmartScoring User) and local call (`getStatus`, healthy) succeeded; no builds or job changes triggered (4.1).
- Disconnect and reconnect rediscovered the catalog without protocol workarounds; no public session header required (4.2).
- Wire-level Planner/gateway pairing: **blocked** — no sanitized Team5 wire traces are available from the client; the table above records outcomes, not packets.
- Fresh offline regression run: 220 passed (isolated venv, 2026-12-25).

Use the same Team5 build for both samples. Record source and component versions, HTTP method, Accept and response media type per exchange. Keep raw logs outside the repository. Exclude credentials, cookies, identifiers, payloads, query strings and cursor values. Do not trigger actions to fill missing observations.

## Compatibility anchors

Use the files at the pinned revision, not evolving test expectations:

- `jenkins.py:Jenkins.proxy` and `tests/test_jenkins.py:test_basic_api_token_is_used_only_upstream`: delegated Basic authentication, `/mcp-server/mcp`, streamed response, no redirects, connect/read timeout pair (10, 300). The existing synthetic POST uses JSON Accept and an empty object; it does not simulate a full handshake.
- `tests/test_job_tools.py:FakeJobs` and `JobResponse`: cursor-driven pages, JSON and multiline SSE with heartbeat. Preserve upstream collision ownership but retire partial catalog fallback and shared public/private session IDs.
- `tests/test_job_config_access.py` and `tests/test_job_tools.py`: preserve permission checks, exact XML, chunk integrity, create-only behavior, URL elicitation, single-use approvals and no mutation retry on uncertain outcomes.

Planned gateway acceptance: local initialize (tools only), empty 202 for initialized, ping, complete tools/list and permitted tools/call via SDK Streamable HTTP JSON without a public session ID. GET and DELETE return 405 if tested. Reconnect without state recovery. Compare observed behavior with these expectations separately from Planner. Missing live evidence blocks that acceptance item only. Freeze the private handshake with synthetic fixtures.
