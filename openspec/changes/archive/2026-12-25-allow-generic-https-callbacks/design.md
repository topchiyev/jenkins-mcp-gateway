# Design

## Context

Registration in `gateway.py` checks ChatGPT paths and two Claude URLs. These checks conflate whether a URI can be registered with whether a particular authorization request may use it. The consent template displays a client-supplied name, and registration currently defaults that name to ChatGPT.

## Goals / Non-Goals

Support new HTTPS destinations without per-vendor changes. Do not introduce client verification, server-side callback probes, wildcard matching, new grants or wider HTTP access.

## Decisions

1. Validate every original string before persisting anything. Keep the public loopback branch separate. For HTTPS, reject raw whitespace, controls, backslashes, malformed escapes and fragment delimiters before parsing: a parser may strip characters or hide an empty fragment. Check authority, host and explicit port syntax and handle parser errors as invalid input. Do not resolve or fetch destinations.
2. Keep the original string, including any query. Parsing is for validation and display only. Do not reconstruct, normalize or compare by origin. Append OAuth response parameters without losing the registered query. Bind each code to the exact selected URI even when the client registered several.
3. Display the selected scheme, host and explicit port from the validated authorization request as escaped text, not a clickable link. Label names as unverified, use a neutral fallback for missing names, and avoid exposing query values. Keep explicit approval and CSRF protection.

## Risks / Trade-offs

A dishonest client can register its own HTTPS endpoint, choose a familiar name and supply its own PKCE verifier. PKCE protects against interception, not consent to that client. Show users where the code will go and what access they grant; advise denying unexpected requests. A valid destination can still deceive users or redirect onward. Registration is not endorsement.

Restoring the old registration policy would block new registrations only. Any later rollback must separately assess previously issued clients and grants under the existing revocation policy.
