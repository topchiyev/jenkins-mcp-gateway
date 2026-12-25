## Why

The Jenkins MCP plugin exposes build actions but does not cover the requested job lifecycle and full configuration editing. Extend the OAuth gateway so assistants can manage individual jobs without installing or changing a Jenkins plugin or using an administrator service account.

## What Changes

- Add `enableJob`, `disableJob`, `getJobConfig`, `setJobConfig`, `renameJob`, `moveJob`, and `deleteJob` alongside the existing tools.
- Let authorized assistants read and edit the full native `config.xml`, including nested and unknown plugin elements, through bounded, protected transfer. Set replaces a complete document, not a partial JSON projection.
- Require human approval for every mutation, using MCP URL elicitation where supported and a browser approval link otherwise. Jenkins still enforces permissions at execution time.
- Limit the initial release to individual supported jobs and existing destination folders; no bulk or recursive operations, global settings changes, or build-history restoration.

## Capabilities

### New Capabilities

- `jenkins-job-management`: Permission-preserving job management, full-fidelity configuration transfer, and human approval for changes.

### Modified Capabilities

None.

## Impact

Affects the MCP OAuth gateway, Jenkins HTTP integration, approval and transfer state, tool discovery, tests, and operator documentation. Using the new tools changes targeted Jenkins jobs but does not require changing Jenkins itself. No deployment or live job mutations are part of implementation verification.
