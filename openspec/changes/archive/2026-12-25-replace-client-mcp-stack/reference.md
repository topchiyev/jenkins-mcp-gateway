# Static source comparison — evidence for design

Static review only. The reported outcomes in baseline.md do not establish which revisions were deployed or which requests Team5 sent. No reference code or runtime records are included.

| Stage | Planner 60a8db0 | Gateway 1.1.0 at 0d155e2 |
| --- | --- | --- |
| Admission | Host, secure transport and supplied Origin checked; case-insensitive Bearer; metadata challenge; rejects batches | Case-sensitive Bearer prefix; checks credential, grant, scope and any supplied session binding |
| Initialization | Per-request SDK server (1.32.2), Streamable HTTP, JSON responses enabled, tools capability | Forwards negotiation and selected headers to Jenkins; no independent public initialize result |
| Session | No session ID generator configured; server closed after handling each request | Jenkins session ID also acts as public ID; GET and DELETE use upstream transport |
| Discovery and calls | Registers tools against the current grant before SDK dispatch | Merges private JSON/SSE pages with local tools; later failures can omit local tools; dispatch depends on catalog ownership |

Evidence: Planner transport and OAuth handlers, dependency manifest and transport test source; Gateway gateway.py and mcp_tools.py. SDK test code is not an observed Team5 conversation.

## Design inference, not an observation

Adopt the official MCP SDK pattern with stateless Streamable HTTP, local negotiation, JSON replies and per-request registration for the authorized grant. Planner's SDK version is evidence about Planner, not a Python dependency pin. Private Jenkins sessions, merged ownership and job approvals are gateway responsibilities. No client session echo is needed.

Paired sanitized observations from one Team5 build remain outstanding for acceptance (baseline.md), not development. Distinguish admission, negotiation, discovery and client rejection. No failure cause established.
