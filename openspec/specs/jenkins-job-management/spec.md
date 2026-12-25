# jenkins-job-management Specification

## Purpose

Let authorized MCP users inspect and manage individual Jenkins jobs through the gateway while preserving Jenkins permissions, native configuration fidelity, and human control over mutations.

## Requirements

### Requirement: Job tools and Jenkins identity
The gateway SHALL expose `enableJob`, `disableJob`, `getJobConfig`, `setJobConfig`, `renameJob`, `moveJob`, and `deleteJob`. It SHALL execute Jenkins requests as the consenting user and preserve Jenkins permission checks. Existing upstream tools SHALL remain available.

#### Scenario: Connected client discovers the tools
- **WHEN** an authenticated MCP connection lists tools
- **THEN** it receives the job tools alongside upstream tools without duplicate names

#### Scenario: Jenkins refuses access
- **WHEN** Jenkins denies an operation for the connected user
- **THEN** the gateway returns a permission error without retrying under another identity

### Requirement: Full native job configuration
The config tools SHALL read and replace complete Jenkins `config.xml` documents without reducing nested or plugin-specific fields to a gateway schema. Transfer SHALL support bounded chunks and enforce total size, integrity, expiry, and grant isolation. Replacement SHALL reject incomplete or redacted documents.

#### Scenario: Round-trip a large config
- **WHEN** an authorized client reads a config larger than a single tool response and prepares a complete replacement
- **THEN** it can read and submit all XML content, and Jenkins receives the reviewed replacement after approval
- **AND** unrecognized elements are not dropped by the gateway

#### Scenario: Sensitive full-config access
- **WHEN** a client explicitly requests full XML
- **THEN** the gateway releases it only after positively verifying that the connected user has Jenkins `Job/Configure` permission for that exact job, and associates the transfer with the requesting grant
- **AND** raw XML and credentials are not recorded in gateway logs or shown in approval summaries

#### Scenario: Refuse extended read or unverifiable permission
- **WHEN** the user has only Extended Read or the gateway cannot verify `Job/Configure`, even if Jenkins returns HTTP 200 for `config.xml`
- **THEN** the gateway refuses to release the full XML or use the configuration as the basis for a replacement

#### Scenario: Reject an incomplete or untrusted replacement
- **WHEN** the replacement is incomplete, corrupt, malformed, redacted, or belongs to a different grant
- **THEN** no Jenkins config write is sent

### Requirement: Human approval of job mutations
Every mutation SHALL require explicit human approval bound to the OAuth grant, operation, exact job path, and any destination or config revision. The gateway SHALL provide MCP URL elicitation when supported, and a first-party browser approval link otherwise. The MCP caller SHALL NOT be able to self-approve.

#### Scenario: Human reviews a job change
- **WHEN** a client requests a mutation
- **THEN** no Jenkins mutation is sent until the matching signed-in Jenkins user approves the exact request
- **AND** the approval cannot be reused or applied to another operation

#### Scenario: Job config changed after review
- **WHEN** the current configuration differs from the reviewed base revision at the pre-write check
- **THEN** the gateway rejects the stale write and requires a new preview and approval

### Requirement: Safe individual job lifecycle operations
Job lifecycle tools SHALL target one exact job at a time. Rename SHALL stay in the same parent, and move SHALL target an existing folder or the Jenkins root. Both SHALL reject collisions. Delete SHALL require a distinct destructive-action confirmation naming the full job path. The gateway SHALL reject folder, bulk, and recursive mutations.

#### Scenario: Rename or move an individual job
- **WHEN** an approved rename or move targets a supported job and an available destination
- **THEN** the gateway delegates to the native Jenkins operation and reports the resulting path
- **AND** it does not rewrite other jobs' references to the original path

#### Scenario: Folder deletion or unsupported move
- **WHEN** a request targets a folder for deletion or Jenkins does not support the requested native operation for that item
- **THEN** the gateway rejects the request without simulating the operation through copy and delete

#### Scenario: Delete an individual job
- **WHEN** the user separately confirms the exact path of a supported job to delete
- **THEN** the gateway performs the authorized Jenkins deletion
- **AND** the approval warns that a config copy cannot recover build history or artifacts
