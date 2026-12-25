# Tasks

## 1. Tool discovery and Jenkins access

- [x] 1.1 Add gateway-owned tool discovery and routing; test merged discovery, name collisions, existing upstream pagination and transport, authorization, and session isolation.
- [x] 1.2 Add fixed-origin Jenkins job API support under the delegated user's token. Verify supported item types and native operations against the installed Jenkins version without mutating jobs; cover path encoding, permission errors, redirects, and unsupported cases in simulated tests. Verify that a non-mutating positive `Job/Configure` signal is required before using full XML and that Extended Read HTTP 200 responses and ambiguous signals fail closed.

## 2. Full configuration and approvals

- [x] 2.1 Implement `getJobConfig` and complete native XML transfer for `setJobConfig` with grant-bound references, bounded chunks, total size and digest checks, protected storage, and expiry. Test a large XML round trip with unknown plugin elements and rejection of malformed, redacted, incomplete, and cross-grant inputs.
- [x] 2.2 Implement pending-action review and one-time, same-user browser approval, with MCP URL elicitation for capable clients and a browser-link fallback. Test that approval cannot be forged by the caller, replayed, or used after denial, expiry, revocation, or target changes. Verify errors, logs, and approval pages do not disclose raw XML or credentials.
- [x] 2.3 Connect `setJobConfig` to approval, the pre-write revision check, and protected pre-change copies. Test that stale revisions, unsafe XML, unapproved writes, and ambiguous retries do not result in an unintended Jenkins write.

## 3. Job lifecycle tools

- [x] 3.1 Add approved `enableJob`, `disableJob`, `renameJob`, and `moveJob` actions. Verify exact paths, destination collisions, unsupported item handling, and outcomes against simulated Jenkins; no copy/delete fallback.
- [x] 3.2 Add approved `deleteJob` for individual jobs, with distinct exact-path confirmation and an explicit history/artifact loss warning. Test rejection of folder and bulk operations and absence of any delete request before approval.
- [x] 3.3 Document the seven tools, full XML access and transcript sensitivity, approval behavior, support and rollback limits, and simulated verification boundaries in `README.md`.

## 4. Integration checks

- [x] 4.1 Run the full pytest suite, shell syntax checks, strict OpenSpec validation, and `git diff --check`. Verify existing auth records remain usable with the new gateway state in a local upgrade test.
