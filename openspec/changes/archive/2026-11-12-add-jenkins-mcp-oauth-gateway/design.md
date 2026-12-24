# Design

## Context

The deployment package targets Jenkins with its MCP Server plugin behind an existing HTTPS reverse proxy.

## Goals / Non-Goals

Use existing Jenkins login and authorization with OAuth for ChatGPT. No Jenkins restart, security-realm replacement, shared administrator credential, or application deployment is required.

## Decisions

- Use Authlib's OAuth authorization-code and refresh grants with Flask and SQLite; use the library's PKCE implementation and validate resource and callback metadata. Support DCR and public/confidential registered clients. Restrict production callbacks to ChatGPT HTTPS paths.
- Reuse Jenkins session cookies only while validating identity and obtaining a crumb for user-approved API-token creation. Discard cookies after the request. Encrypt each dedicated Jenkins API token with a host-local Fernet key. Do not handle user passwords.
- Hash codes/access/refresh tokens, persist clients and grant state, rotate refresh credentials, revoke whole grants on refresh-token replay/revocation, and bind upstream MCP sessions to grants. Delete/revoke upstream API tokens after expiry or revocation with retries.
- Use an independent systemd service on 127.0.0.1:8766, state under /var/lib/jenkins-mcp-oauth, and root-owned configuration under /etc/jenkins-mcp-oauth. Add nginx routes only for /mcp-oauth/ and relevant well-known metadata; preserve existing Jenkins routes and upstreams.
- Source, tests, deployment files, and operator instructions live at this infrastructure [repository root](../../../../). Tests use a mocked Jenkins server for success/error and permission behavior; deployed checks cover real discovery and authentication gates. Real user consent is completed by the user when connecting ChatGPT.

## Risks / Trade-offs

- Browser cookie forwarding must preserve Jenkins crumb/session binding: verify with a fake upstream and validate real login redirection; do not disable CSRF.
- Long-lived MCP streams need nonbuffered proxy responses and bounded streaming workers.
- A permission-limited user remains permission-limited; review the permissions granted by the Jenkins authorization strategy before enabling access.
- Automated full user login requires the user's interactive Jenkins session; report this verification boundary clearly.

## Migration Plan

Stage and test the service before adding nginx routes. Back up nginx configuration, validate nginx before reload, and verify public OAuth discovery/401 plus existing Jenkins UI. Roll back by removing the added include and stopping the separate gateway. Preserve encrypted state/key together on upgrades; never replace the encryption key silently.
