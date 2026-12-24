# Tasks

## 1. OAuth callback compatibility

- [x] 1.1 Extend registration in `gateway.py` to accept the specified public-client literal loopback callbacks. Verify both address families, malformed and unsupported URIs, mixed valid/invalid requests, and unchanged ChatGPT/Claude registration in `tests/test_gateway.py`.
- [x] 1.2 Verify the existing OAuth flow handles loopback registrations end to end with simulated Jenkins: consent, S256, exact URI and port binding at authorization and exchange, refresh, and MCP forwarding as the consenting user. Add focused coverage and keep the existing security checks intact.
- [x] 1.3 Document Pi setup in `README.md`, including the exact supported callback shape, optional fixed port, and discovery-only sign-in verification. Check that the commands match Pi's CLI and distinguish simulated coverage from verified client sign-in.

## 2. Integration checks

- [x] 2.1 Run `pytest -q tests`, `bash -n install.sh rollback.sh`, `openspec validate --all --strict`, and `git diff --check`.

## Workflow follow-up

- After a separately authorized deployment, sign in from Pi and verify it lists Jenkins tools without invoking them. Do not report live Pi compatibility as verified until that succeeds.
