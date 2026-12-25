# Tasks

## 1. Registration and consent

- [x] 1.1 Replace vendor checks in `gateway.py` with structural HTTPS validation. Retain list and string limits, atomic rejection, public HTTP loopback rules and exact URI storage and binding.
- [x] 1.2 Update consent rendering and `templates/consent.html` to distinguish the validated destination from the unverified client name. Provide a neutral fallback and trust warning; retain explicit consent and CSRF checks.

## 2. Local regression coverage

- [x] 2.1 Update `tests/test_gateway.py` to accept independent HTTPS hosts, alternate paths, queries, explicit ports and existing ChatGPT and Claude examples. Replace obsolete vendor rejection assertions. Cover malformed inputs, mixed lists, limits, both loopback families, boundary ports, localhost and confidential HTTP rejection.
- [x] 2.2 With simulated Jenkins and synthetic credentials, verify consent destination, misleading and missing names, denial, CSRF, successful S256 flow and query preservation. Reject unregistered redirects, substitution between registered URIs, wrong client or resource, missing or plain PKCE, incorrect verifier and code reuse. Confirm failed exchanges issue no tokens.

## 3. Documentation and verification

- [x] 3.1 Update `README.md` and `docs/installation.md` with generic HTTPS examples, HTTP exceptions, exact matching, registration errors and the risk of granting Jenkins permissions to unverified clients. Explain how to check the destination and deny unexpected requests.
- [x] 3.2 Require passing local `pytest -q tests/test_gateway.py`, `pytest -q tests`, `bash -n install.sh`, `bash -n rollback.sh`, `openspec validate --all --strict` and `git diff --check`. Report simulated results separately from interactive sign-in. Do not use live Jenkins, run jobs or deploy.
