# Proposal

## Why

The upstream MCP catalog offers `createPipeline` but no Freestyle equivalent. The gateway can edit a Freestyle job only after it exists, so users must leave MCP to create one.

## What Changes

- Add `createFreestyleJob` for an empty job or one initialized from a complete Freestyle config.xml.
- Support Jenkins root and existing folders. Require exact human approval and use the connected user's permissions. Never replace an item.
- Preserve upstream Pipeline creation and existing job tools.

## Capabilities

### New Capabilities
- `jenkins-job-creation`: Approved, create-only provisioning of individual Jenkins jobs through the gateway.

### Modified Capabilities
None.

## Impact

Extends job_tools.py, jenkins.py, approval presentation, simulated tests and README.md. Reuses existing encrypted transfers and action state. No plugin, OAuth or deployment changes.
