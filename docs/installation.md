# Install Jenkins MCP Gateway

The gateway runs alongside Jenkins, not inside it. Clients use the same public HTTPS origin as Jenkins so the browser can use the existing Jenkins login. nginx routes `/mcp-oauth/` and two OAuth discovery URLs to the gateway. Jenkins continues to handle its own UI, API, and login.

## Before installing

The supplied [installer](../install.sh) assumes:

- A Linux host with systemd, nginx, Bash, curl, Python 3.12 and `python3-venv`. The reference layout is Ubuntu 24.04.
- Jenkins running as `jenkins.service` at `http://127.0.0.1:8080` without a context prefix. The MCP Server plugin must serve `/mcp-server/mcp`. Users must be able to create personal API tokens.
- An existing Jenkins HTTPS site with a valid certificate on port 443. The site must be in `/etc/nginx/sites-enabled/default`. The installer expects exactly one line of the form `    server_name jenkins.example.com;` (four leading spaces, one hostname) in the HTTPS server block. Replace the example hostname with yours. Check that the selected block is **not** an HTTP redirect.
- A free loopback port `8766`. Do not expose this port externally. The app trusts the forwarding headers set by [nginx](../nginx-locations.conf).

If your layout differs, review and adapt the installer, [rollback script](../rollback.sh), [service](../jenkins-mcp-oauth.service) and proxy configuration before running them. Do not change a working Jenkins deployment just to match these examples.

## First installation

Review the source and stage a trusted copy on the Jenkins host. Back up the current nginx configuration. From the repository root, substitute your lowercase DNS hostname without a scheme, port, or path:

```sh
sudo nginx -t
sudo bash install.sh jenkins.example.com
```

The installer creates a service account, installs the gateway and pinned dependencies under `/opt/jenkins-mcp-oauth`, generates keys, and enables the gateway and cleanup timer. It checks loopback health, backs up the nginx site, installs the location and rate-limit files, tests nginx, and reloads it. It does not change the Jenkins security realm or restart Jenkins.

## Configuration and upgrades

The installer keeps the `jenkins-mcp-oauth` service and directory names for compatibility. `/etc/jenkins-mcp-oauth/gateway.env` is root-only (mode `0600`). It contains:

| Setting | Purpose |
| --- | --- |
| `PUBLIC_ORIGIN` | Required external Jenkins origin, such as `https://jenkins.example.com`. Used for OAuth metadata, resource binding, and host validation. |
| `JENKINS_URL` | Internal Jenkins base URL, normally `http://127.0.0.1:8080`. |
| `SESSION_SECRET` | Generated signing secret for browser sessions. |
| `ENCRYPTION_KEY` | Generated Fernet key for per-user Jenkins tokens and temporary configuration transfers. |

OAuth codes, tokens, and confidential client secrets are hashed at rest. The SQLite database is in `/var/lib/jenkins-mcp-oauth` (mode `0700`). Keep a protected backup of the configuration **together with a consistent SQLite snapshot**. Use SQLite's backup facility or stop the gateway and cleanup processes before copying state, including any WAL files. Never commit these files, paste them into support requests, or replace existing keys during an upgrade.

After backing up, run `sudo bash install.sh` from the new source directory. The installer reads the saved hostname and retains the existing configuration. A conflicting hostname or existing database without its configuration stops installation. Restore the matching configuration and state before proceeding.

## Verify

```sh
sudo systemctl is-active jenkins-mcp-oauth.service jenkins-mcp-oauth-cleanup.timer
sudo nginx -t
origin=https://jenkins.example.com
curl -fsS "$origin/mcp-oauth/health"
curl -fsS "$origin/.well-known/oauth-authorization-server/mcp-oauth"
curl -fsS "$origin/.well-known/oauth-protected-resource/mcp-oauth/mcp"
curl -i "$origin/mcp-oauth/mcp"
```

The health check needs no credentials. It should return HTTP 200 with the gateway version, for example `{"status":"ok","version":"1.1.0"}`. Compare it with [VERSION](../VERSION) in the release you installed. The gateway reads this file at startup; the check does not contact Jenkins or verify upstream connectivity.

Both metadata endpoints should return JSON for your HTTPS origin. The final unauthenticated request should return `401` with a `WWW-Authenticate: Bearer resource_metadata=...` challenge. Check that the Jenkins UI still works, then [connect a client](../README.md#connect-a-client) and refresh tool discovery. A successful discovery check does not require creating a job or starting a build.

The cleanup timer runs every five minutes and retries failed upstream token revocations. Inspect service errors with `sudo journalctl -u jenkins-mcp-oauth.service`. Keep access and request-body logging disabled on gateway routes; OAuth parameters and full job XML are sensitive.

## OAuth callbacks

If registration returns HTTP 400 `invalid_redirect_uri`, check every entry in `redirect_uris`. Supply a list of 1–10 strings of up to 2048 characters each. One invalid entry rejects the entire registration.

- Public and confidential clients: use an absolute HTTPS URI such as `https://client.example:8443/oauth/return?tenant=a`. There is no vendor allowlist. Include a valid host and, if specified, a decimal port from 1 to 65535. Paths and queries are optional. Omit user information and fragments, including a trailing `#`. Avoid raw whitespace, control characters, backslashes and malformed percent escapes.
- HTTP is only available to public clients (`token_endpoint_auth_method=none`): use `http://127.0.0.1:<port>/callback` or `http://[::1]:<port>/callback`, with an explicit port from 1 to 65535 (1–5 decimal digits), no user information, query or fragment. `localhost` is not accepted over HTTP. The browser must be able to reach the client's loopback listener.

Authorization requires S256 PKCE. Use the exact same registered string for authorization and token exchange, including the port, path, encoding and query. Do not switch between registered callbacks during the flow.

**Check the destination before approving.** For the HTTPS example above, expect `https://client.example:8443` on the consent screen. Compare the scheme, host and port with the client's documentation. Client names are unverified. Approval allows the client to use your Jenkins permissions, potentially including running builds and modifying jobs. Cancel if the request is unexpected or you do not trust the destination.

## Disable or roll back

Run `sudo bash rollback.sh` on the same host to remove the gateway include from the nginx site, validate and reload nginx, and disable the gateway and cleanup timer. This is **not** a downgrade: it leaves installed files, keys, and state in place. To revert an upgrade, use the previous trusted release with its compatible configuration and state. If retiring the gateway, revoke outstanding dedicated API tokens in Jenkins; disabling the service does not revoke them.
