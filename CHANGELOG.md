# Changelog

Jenkins MCP Gateway follows [Semantic Versioning](https://semver.org/). The [VERSION](VERSION) file identifies the gateway release, not the Jenkins controller or MCP plugin version.

## 1.0.0

Initial release of Jenkins MCP Gateway.

### Added

- OAuth authorization with Jenkins sign-in, explicit consent, dynamic client registration, S256 PKCE, refresh rotation, and revocation.
- Access to Jenkins MCP Server tools using the consenting user's permissions, with separate MCP sessions for each grant.
- Browser approval for gateway tools that create Freestyle jobs, replace job configurations, or enable, disable, rename, move, and delete individual jobs.
- Permission-checked XML downloads and encrypted, short-lived configuration transfers.
- nginx and systemd installation, a cleanup timer, and a health endpoint that reports the gateway version.
