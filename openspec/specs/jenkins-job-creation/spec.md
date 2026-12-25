# jenkins-job-creation Specification

## Purpose

Allow MCP users to create individual Freestyle jobs with their own Jenkins permissions and explicit approval.

## Requirements

### Requirement: Freestyle job creation
The gateway SHALL expose `createFreestyleJob` alongside upstream tools. It SHALL create one empty or fully configured Freestyle job at Jenkins root or inside an existing folder in one native creation request and report the resulting path.

#### Scenario: Empty job
- **WHEN** a user approves a job-only request for `sample` and the client resumes it
- **THEN** Jenkins receives a Freestyle definition without build steps or triggers at the root and the gateway does not request a build

#### Scenario: Configured job
- **WHEN** an approved request for `team/sub/sample` with complete Freestyle XML resumes
- **THEN** Jenkins receives the reviewed bytes including plugin-specific fields in a single create request under `team/sub`, without a separate config write

### Requirement: Safe configuration input
The gateway SHALL accept bounded, integrity-checked, grant-isolated uploads of unredacted UTF-8 Freestyle XML up to 2 MiB. It SHALL keep raw XML out of logs, approval summaries and creation responses.

#### Scenario: Invalid input
- **WHEN** XML is incomplete, malformed, redacted, contains a DTD, specifies a different job type or fails size or digest checks
- **THEN** the gateway rejects the request without creating even an empty job

#### Scenario: Wrong transfer
- **WHEN** an expired transfer, another grant's transfer or a replacement upload is submitted for creation
- **THEN** the gateway refuses it without a Jenkins write

### Requirement: Single-use approval
Creation SHALL require the matching signed-in Jenkins user's explicit approval bound to the active grant, tool, full path, mode and exact configuration. The gateway SHALL use URL elicitation or a browser link and execute only upon subsequent client resume.

#### Scenario: Approval and replay
- **WHEN** the client resumes a pending, denied, expired, revoked, altered or already executed request
- **THEN** no new creation request is sent

### Requirement: Create-only destination
The gateway SHALL act as the connected Jenkins user, reject invalid paths, missing or non-folder parents and occupied destinations, and never overwrite an item or automatically retry creation.

#### Scenario: Conflict or permission denial
- **WHEN** a destination becomes occupied after approval or Jenkins refuses creation
- **THEN** the gateway reports failure without modifying another item or switching identities

#### Scenario: Ambiguous result
- **WHEN** Jenkins does not confirm the outcome after submission
- **THEN** the gateway reports an uncertain result and directs the caller to check the destination
