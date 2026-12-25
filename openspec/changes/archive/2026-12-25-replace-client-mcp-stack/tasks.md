## 1. Before implementation

- [x] 1.1 Review the static Planner comparison in reference.md and separate reported outcomes from acceptance evidence in baseline.md.
- [x] 1.2 Confirm implementation approval, freeze synthetic Jenkins wire fixtures and job behavior expectations, and document the expected public capability set.

## 2. Replace the client stack

- [x] 2.1 Pin the official Python MCP SDK, document supported versions and bridge authenticated stateless Streamable HTTP JSON to local negotiation, notifications, ping and errors without public session state.
- [x] 2.2 Adapt the existing Jenkins interface behind the server; isolate private sessions and preserve upstream authentication, requests and response semantics.
- [x] 2.3 Resolve complete catalogs per list/call, register by grant and guard against ownership drift across workers. Dispatch once to unchanged job handlers or upstream tools. Keep handles local and use browser approval unless current URL support is verified. Remove legacy handlers, pass-through and partial fallback. Document reconnect and failure behavior.

- [x] 2.4 Add allowlisted structured diagnostics on both sides with grant and operation tags, including approval phases and delayed private cleanup, levels, safe failure categories and catalog counts.

## 3. Offline QA with synthetic identities and mock Jenkins

- [x] 3.1 Assert 401 metadata challenge, PKCE and consent, initialize with Jenkins offline, 202 initialized, ping ID correlation, 405 GET/DELETE and sessionless list and direct call. Reject untrusted host, transport or Origin, malformed JSON, batches, unsupported headers, legacy sessions and unknown methods before Jenkins.
- [x] 3.2 Use two grants for the same user and another user across workers. Reject expired and revoked credentials and swapped handles; race a pending list against revocation and cancellation. Verify bounded private cleanup without resurrection or header leakage. Change a collision between list and call and assert no dispatch.
- [x] 3.3 Serve JSON then SSE pages with duplicates and a late local collision; check exact names, schemas and single destination. Repeat with looping cursor, size overflow, mismatched ID and timeout; expect explicit error and zero stale dispatch.
- [x] 3.4 Compare Jenkins requests to fixtures. Check permission denial and lost reply never retry. Exercise config chunk integrity, create-only behavior, verified URL elicitation, ambiguous capability browser fallback, exact delete confirmation, unsupported upstream challenges, approval rejection and single-use replay using mocks only.
- [x] 3.5 Capture diagnostics through delayed private cleanup and reconnect. Verify correlation and tag rotation, stage, side, version, status, latency, JSON/SSE and counts. Fail a later discovery page; assert zero published, correct levels and categories, and no seeded IDs, credentials, payloads, cursors or exception text in any log including DEBUG.
- [x] 3.6 Run `pytest -q tests`, `bash -n install.sh`, `bash -n rollback.sh`, `openspec validate --all --strict` and `git diff --check`; review for residual proxy paths.

## 4. Separate Team5 acceptance

- [x] 4.1 With explicit authorization in an approved test environment, connect a fresh Team5 client through OAuth and consent. Verify ready state, expected complete tool set exactly once and successful permitted read-only upstream and local calls. No builds or job changes.
- [x] 4.2 Disconnect, reconnect and rediscover without manual protocol workarounds. Confirm no session header is required. Compare paired sanitized Planner and gateway observations from the same Team5 build against baseline.md and record pass/fail per step; mark unavailable interactive checks blocked, never passed by mock results.
