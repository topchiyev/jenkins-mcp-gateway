# Jenkins MCP Gateway

[![Version](https://img.shields.io/badge/version-v2.0.0-blue)](CHANGELOG.md)

Connect ChatGPT, Claude, Pi, or another compatible MCP client to Jenkins without pasting a Jenkins password or API token into the client. The gateway adds OAuth to the Jenkins MCP Server plugin and provides tools for managing individual jobs.

Users sign in through Jenkins and approve access in their browser. The gateway calls Jenkins with a dedicated API token for that user. Jenkins still decides what the user can do.

> **Approval scope:** The gateway asks for separate approval before executing its own job changes. It does **not** intercept changes made by upstream plugin tools. A client with access to those tools may be able to start builds or change jobs without another prompt. Use a least-privilege Jenkins account.

## Install

You need a Jenkins instance with the MCP Server plugin and an existing HTTPS reverse proxy. The supplied installer targets nginx and systemd on the Jenkins host. See the [installation and upgrade guide](docs/installation.md) for prerequisites, verification, backups, and rollback.

## Connect a client

Replace `jenkins.example.com` with your Jenkins hostname. Use the gateway URL, **not** the plugin's native MCP endpoint.

| Setting | Value |
| --- | --- |
| Name | Jenkins MCP Gateway |
| Server URL | `https://jenkins.example.com/mcp-oauth/mcp` |
| Authentication | OAuth with dynamic client registration (DCR) |
| Client ID and secret | Leave blank |

In ChatGPT, add a custom MCP server. In Claude, add a custom connector. Use the settings above, sign in on your Jenkins site, and check the account and client name on the consent page before approving.

For Pi with MCP support:

```sh
pi mcp add jenkins --url https://jenkins.example.com/mcp-oauth/mcp --oauth-client-registration dcr
pi mcp login jenkins
pi mcp list
```

Listing tools checks discovery without running a job. Clients using this flow need Streamable HTTP, DCR and S256 PKCE.

### Stateless MCP and upgrades

The public server uses the official Python MCP SDK 1.30.0 (protocol versions `2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`). Send one JSON message per authenticated HTTPS POST with `Content-Type: application/json` and `Accept: application/json, text/event-stream`. Include the negotiated `MCP-Protocol-Version` after initialization. The gateway returns JSON, accepts initialized notifications with an empty 202, and advertises tools only. Initialize and ping do not contact Jenkins. There is no public stream or session: authenticated GET and DELETE return 405.

After an upgrade, discard old `Mcp-Session-Id` headers, reconnect and refresh tools. Existing OAuth grants can still be used. Each list or call opens a separate private Jenkins conversation. If a page fails, no partial catalog is published and the requested tool is not invoked. If ownership of a gateway tool name changes, review the plugin changes and authorize a fresh grant. Never blindly retry a mutation after a lost reply.

### Diagnosing discovery

Inspect the service journal for structured `gateway.mcp` events. Follow `grant` across verified requests and `operation` through each request, including private cleanup. These random tags are not credentials. Check `stage`, `side`, `status`, `framing`, `version`, `latency_ms` and `category`. A successful negotiation does not prove discovery succeeded: look for `discovery` with `published` greater than zero, then check `result`. INFO shows milestones, DEBUG adds page counts, WARNING indicates expected failures and ERROR indicates internal faults. Keep raw HTTP and SDK logging disabled.

Register an HTTPS callback such as `https://client.example:8443/oauth/return?tenant=a`. Only public clients may use HTTP, and only on `127.0.0.1` or `[::1]` with an explicit port and `/callback`. Use the exact registered URI for authorization and token exchange. For `invalid_redirect_uri`, check the [callback requirements](docs/installation.md#oauth-callbacks).

**Before approving**, compare the displayed callback destination with the one you expect. Anyone can register a familiar client name. Approval grants access under your Jenkins permissions. Cancel unexpected requests.

## Manage jobs

| Task | Gateway tools |
| --- | --- |
| Create an empty or configured Freestyle job | `createFreestyleJob` |
| Enable or disable a job | `enableJob`, `disableJob` |
| Read or replace native job XML | `getJobConfig`, `setJobConfig` |
| Rename, move, or delete one job | `renameJob`, `moveJob`, `deleteJob` |

For example, ask your client to create an empty Freestyle job named `team/sample`. The folder must already exist. Review the exact path in the browser, then return to the client to finish. Approval alone does not create the job.

Full configuration access currently requires **Jenkins 2.580.2** because the gateway verifies edit permission against that version's configuration form. XML may contain credentials and executable steps. Read the [job management guide](docs/job-management.md) before transferring configurations or deleting jobs.

## Access and revocation

Access tokens last one hour. Refresh tokens rotate on use, and the grant expires seven days after consent. Reconnect after expiry. To disconnect early, revoke the grant in your client if supported, or revoke its dedicated API token under **Jenkins → your account → Security**. The token name starts with `ChatGPT MCP` even for other clients. Revoking the Jenkins token stops upstream access; it does not itself revoke the OAuth grant.

## Development

From the repository root, using Python 3.12:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests
bash -n install.sh && bash -n rollback.sh
```

The tests use synthetic credentials, real OAuth flows, and simulated Jenkins responses. They do not require a live Jenkins instance or prove that interactive sign-in works in a particular client.

## OpenSpec workflow

Jenkins MCP Gateway uses [OpenSpec](https://github.com/Fission-AI/OpenSpec) for spec-driven development. For behavior changes, start with the [current specifications](openspec/specs/), then record the proposal, design, requirements, and implementation tasks in [a change directory](openspec/changes/). Validate the change before review.

With the OpenSpec CLI installed, run these commands from the repository root:

```sh
openspec list
openspec validate --all --strict
```

The project tracks specifications and change records, not local agent tooling. Install skills from their sources if you use an agent:

- [Official OpenSpec skills](https://github.com/Fission-AI/OpenSpec/tree/main/skills) — propose, apply, and archive changes.
- [OpenSpec Dashboard skill](https://github.com/topchiyev/openspec-dashboard-skill) — generate a local dashboard of specifications, changes, and task progress.

Neither OpenSpec nor the skills are needed to run the gateway. See the [contributor guidelines](AGENTS.md) for the full verification checklist.
