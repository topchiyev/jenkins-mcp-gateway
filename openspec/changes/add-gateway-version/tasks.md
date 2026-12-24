# Tasks

## 1. Release metadata

- [x] 1.1 Add VERSION containing 1.0.0, an initial CHANGELOG.md and a linked README badge. Verify consistency with an automated check.

## 2. Installation and health

- [x] 2.1 Preflight and install VERSION alongside gateway.py; check the staged files work without Git metadata.
- [x] 2.2 Load the version at startup, extend health JSON, and document verification in docs/installation.md. Test HTTP 200, exact unauthenticated JSON and no Jenkins calls.

## 3. Validation

- [x] 3.1 Run the isolated pytest suite, shell syntax checks, strict OpenSpec validation and whitespace checks.

## Workflow follow-up

- At authorized publication, tag the clean public release commit as v1.0.0 and create the GitHub release from the changelog.
