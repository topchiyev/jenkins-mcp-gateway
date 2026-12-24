# Tasks

## 1. Native creation

- [x] 1.1 Add destination checks and createItem support in jenkins.py; verify simulated root and nested requests use the right identity, encoded path, leaf name and XML bytes.
- [x] 1.2 Test invalid paths, wrong parents, collisions, denied permissions and ambiguous responses; assert no retries, overwrite or build requests.

## 2. MCP creation workflow

- [x] 2.1 Implement empty and encrypted chunked creation inputs in job_tools.py; test limits, digest, XML type, redaction, expiry and isolation from other grants and replacement transfers.
- [x] 2.2 Register createFreestyleJob and integrate review and single-use execution. Test discovery alongside createPipeline, both approval channels, both modes, preserved plugin fields and no raw XML disclosure.
- [x] 2.3 Verify denial, revocation, tampering, destination races, expiry and replay with simulated MCP calls and assert no unauthorized writes.
- [x] 2.4 Document both call sequences, permissions, trigger risks and uncertain outcomes in README.md; check examples against the tested tool schema.

## 3. Integration validation

- [x] 3.1 Run the isolated pytest suite, shell syntax checks, strict OpenSpec validation and git diff --check. Record simulated coverage separately from live verification.
