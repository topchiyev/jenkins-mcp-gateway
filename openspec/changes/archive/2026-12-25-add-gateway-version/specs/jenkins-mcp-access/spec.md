# Spec Delta

## ADDED Requirements

### Requirement: Gateway release identification
The gateway SHALL return HTTP 200 with JSON containing `status` equal to `ok` and `version` equal to the running gateway's semantic version on unauthenticated GET requests to `/mcp-oauth/health`. It SHALL NOT require Git metadata, Jenkins access or disclosure of deployment details.

#### Scenario: Check an installed release
- **WHEN** an operator checks health for a gateway installed from version `1.0.0` without a Git checkout
- **THEN** the response is HTTP 200 with `{"status":"ok","version":"1.0.0"}` and no upstream requests
