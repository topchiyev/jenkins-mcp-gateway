# Tasks

## 1. Gateway and deployment package

- [x] 1.1 Implement OAuth discovery, client registration, Jenkins login/consent, PKCE, encrypted upstream credentials, refresh/revocation, and grant-isolated MCP proxying. Verify successful and rejected flows with focused automated tests.
- [x] 1.2 Add systemd/nginx installation and rollback files and connection instructions. Verify syntax, dependency installation, and secret-free source.

## 2. Gateway installation and verification

- [x] 2.1 Install the separate service and HTTPS routes, validate/reload nginx, and verify public discovery, authentication challenges, Jenkins login redirects, service restart persistence, and unchanged existing Jenkins routes.
- [x] 2.2 Record verification results and the interactive-login boundary, complete the task checklist, and pass strict OpenSpec validation and git diff checks.
