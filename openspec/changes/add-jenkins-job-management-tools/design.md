# Design

## Context

`gateway.py` currently authenticates MCP sessions and delegates traffic to Jenkins' MCP plugin via `jenkins.py`. Add gateway-owned tools behind the same auth boundary, using the existing per-user Jenkins identity. Jenkins remains the authority for permissions and operation results.

## Goals / Non-Goals

**Goals:** Preserve native XML fidelity, including large documents; require independently verifiable human approval for writes; preserve existing MCP sessions and tools.

**Non-goals:** Install a Jenkins plugin, change Jenkins global settings, allow arbitrary HTTP requests or scripts to the controller, edit folders, or implement recursive operations or full job recovery.

## Decisions

- **Combine tool discovery and route only owned tool calls.** Merge tool descriptors into upstream discovery without breaking pagination, JSON/SSE, session binding, or upstream tool calls. Do not shadow an upstream tool with the same name. Check supported Jenkins item types and native operations against the controller version before enabling mutations; reject unsupported cases, never emulate move via copy and delete.
- **Keep Jenkins as the access authority.** Use the existing loopback Jenkins origin and the user's delegated token for job API calls. Resolve explicit job path segments and destinations; never fetch client-provided URLs or follow cross-origin redirects. Positively verify `Job/Configure` using a non-mutating, version- and item-type-verified Jenkins permission signal for the exact job and user. `GET config.xml` returning 200 is not such a signal: Jenkins can return masked XML to Extended Read users. If the signal is missing, unrecognized, or ambiguous, the config workflow fails closed; never probe by writing config.
- **Transfer complete native XML.** Use bounded chunks and grant-bound, opaque transfer handles. Bind uploads to their declared size and content digest, and require finalization before approval. Set size and lifetime limits, clean up expired transfers, and protect any temporary config or pre-change copy at rest. Validate XML without external entity resolution; forward approved XML as a complete document rather than serializing an object model. Raw authorized XML can contain secrets, so clients must protect their tool outputs and transcripts; the gateway must not put the XML in logs, approval pages, or error details.
- **Use human approval separate from the tool call.** Create a short-lived pending action tied to the grant, target, destination, and exact uploaded digest/base revision. Use the existing Jenkins browser identity and a CSRF-protected approval page, with MCP URL elicitation only as a transport when negotiated. Otherwise return a browser approval URL and a resumable action reference. Recheck the grant and delegate authorization to Jenkins at execution. Consume approval once; if a request times out after submission, report an uncertain outcome instead of retrying automatically.
- **Limit unintended changes.** Show the scope of config edits without revealing secret values, and flag path/reference impact for rename and move. Require typing the full path for delete and warn about history and artifacts. Save a protected, expiring pre-change config copy for config replacement; restoring it is a separately approved write, not an automatic retry. Re-read the revision immediately before replacing config and serialize gateway writes to the same job. This reduces stale writes but cannot make direct changes through Jenkins atomic with gateway writes.

## Risks / Trade-offs

- **Full XML can contain secrets and executable job definitions.** Grant no more access than Jenkins' full-config permission grants, document client retention risk, and never bypass permission checks or approval.
- **Jenkins support varies by job type and installed components.** Confirm native rename, move, and enable/disable behavior for supported types using controller-version evidence and simulated tests; reject unsupported operations explicitly.
- **Rename, move, and delete may break references.** Warn before approval. Never claim that a config copy restores history, artifacts, or external references.

## Migration Plan

Extend gateway state additively without resetting encryption keys, clients, grants, or session bindings. Verify existing tool discovery and auth in local tests. Deploy only on a separate request; use no live job mutations for implementation verification.
