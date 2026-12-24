# Design

## Context

The gateway already advertises dynamic registration, S256 PKCE, and OAuth discovery. The local Pi 1.7.0 docs describe a Streamable HTTP client that uses dynamic registration when the server does not advertise Client ID Metadata Documents. Pi's default browser callback is `http://127.0.0.1:<port>/callback`; the gateway's registration policy currently rejects it.

## Goals / Non-Goals

**Goals:** Add a reusable desktop callback rule and use Pi as the reference client. Keep authorization, Jenkins consent, token issuance, and MCP forwarding on the existing flow.

**Non-goals:** Do not use client names as trust signals, add a general redirect allowlist, or add new transport or registration protocols.

## Decisions

- **Validate the loopback URI at registration.** Use a separate rule for public clients (`token_endpoint_auth_method=none`) with the literal hosts, decimal port range, and exact path in the spec. Reject malformed or ambiguous URI forms rather than normalizing them. The existing ChatGPT and Claude checks remain unchanged. Literal addresses avoid hostname resolution and keep the browser redirect local.
- **Keep exact callback matching.** Clients can choose an available port at registration, but cannot substitute a different port, host, or path later. Document a fixed callback port as an option for Pi if users want to reuse a registration. No token, state, or credential format changes are needed.
- **Verify in two stages.** Exercise registration, consent, token issuance and refresh, and MCP forwarding against the simulated Jenkins test fixture. After an authorized deployment, use Pi's real browser flow and tool discovery to check client interoperability without running Jenkins tools.

## Risks / Trade-offs

- Other desktop clients using a different callback path or hostname will still be rejected. Document the supported URI contract instead of claiming compatibility with untested clients.
- The public registration endpoint will accept more clients. Keep the existing rate and storage limits; registration alone must not confer access.

## Migration Plan

This is additive and needs no state migration. Deploy only when requested, using the existing gateway procedure. Reverting the gateway code restores the previous registration policy; it does not revoke existing grants. Use the existing revocation process when access must be withdrawn.
