# Jenkins MCP Gateway guidelines

## Scope and architecture

- This repository contains the gateway, not Jenkins itself. Keep deployment-specific hostnames, user names, and operational records outside the repository.
- [gateway.py](gateway.py) is the Flask/Authlib OAuth server and MCP proxy. [jenkins.py](jenkins.py) integrates with Jenkins; [models.py](models.py) contains SQLite-backed state.
- [templates/](templates/) contains consent/error pages. [tests/](tests/) exercises OAuth and simulated Jenkins HTTP integration.
- [job_tools.py](job_tools.py) handles job transfers and approval. [mcp_tools.py](mcp_tools.py) merges local and upstream tools.
- See [README.md](README.md) for client setup and the [installation guide](docs/installation.md) for service paths, verification, and rollback.

## Working in this repository

- Preserve the existing Python structure and readable control flow. Keep changes focused; avoid unnecessary abstractions or broad formatting changes.
- For behavior changes, use this repository's [OpenSpec configuration](openspec/config.yaml), maintain the affected change artifacts, implement their tasks, and validate the result. Documentation-only and tooling-only changes do not need invented behavior requirements.
- See the [OpenSpec workflow](README.md#openspec-workflow) for skill sources. Keep generated skills and dashboard output local.
- Keep source paths and Markdown links relative to this repository. Temporary environments and verification output belong outside tracked source.

## Authentication and secrets

- Use the existing Jenkins login and explicitly consenting user's Jenkins API identity. Preserve Jenkins permissions, PKCE, CSRF, callback/resource validation, token expiry/revocation, and MCP session isolation.
- Never store Jenkins passwords. Encrypt upstream API tokens and hash OAuth credentials at rest.
- Never commit or print real credentials, session cookies, authorization codes, tokens, signing/encryption keys, environment files, or SQLite runtime state. Use synthetic credentials in tests.
- Keep signing/encryption keys and encrypted state together when recovering or upgrading. Do not regenerate existing keys silently.

## Validation

From the repository root, create an isolated environment and install [requirements-dev.txt](requirements-dev.txt):

```sh
python3 -m venv /tmp/jenkins-mcp-oauth-test
/tmp/jenkins-mcp-oauth-test/bin/pip install -r requirements-dev.txt
/tmp/jenkins-mcp-oauth-test/bin/pytest -q tests
bash -n install.sh && bash -n rollback.sh
openspec validate --all --strict
git diff --check
```

Use focused tests for changed behavior. Do not use live builds, job changes, user credentials, or application database migrations as test shortcuts. Document the boundary between simulated tests and interactive client sign-in.

## Deployment and operations

- Deploy only when requested. Before running [install.sh](install.sh) or [rollback.sh](rollback.sh), inspect their effects and confirm the intended Jenkins host.
- The gateway runs separately on loopback behind the existing HTTPS nginx proxy. Validate nginx configuration before reloading; preserve unrelated routes and the existing certificate.
- Restart only the gateway as needed for an authorized deployment. Do not restart/reconfigure Jenkins, alter its security realm, modify jobs, or deploy applications unless separately requested.
- Preserve protected permissions on `/etc/jenkins-mcp-oauth/gateway.env` and `/var/lib/jenkins-mcp-oauth`. Do not expose the loopback gateway port publicly.
