import base64
import hashlib
import json
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
import requests
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway import create_app
from models import Client, Code, Connection, Token, db, digest

ORIGIN = "https://jenkins.example.com"
RESOURCE = ORIGIN + "/mcp-oauth/mcp"
CALLBACK = "https://chatgpt.com/connector/oauth/test-callback"
HOSTED_CALLBACK = "https://client.example:8443/oauth/return?tenant=a"
MAX_CALLBACK = HOSTED_CALLBACK.ljust(2048, "a")
APPROVED_CALLBACKS = [
    CALLBACK,
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
]
LOOPBACK_CALLBACKS = ["http://127.0.0.1:8765/callback", "http://[::1]:8765/callback"]
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


PRIVATE_VERSION = "2025-06-18"
ACCEPT = "application/json, text/event-stream"
GET_JOBS = {"name": "getJobs", "inputSchema": {"type": "object", "properties": {"folder": {"type": "string"}}}}
CALL_RESULT = {"content": [{"type": "text", "text": "fixture jobs"}],
               "structuredContent": {"upstream": True}, "isError": False}


class UpstreamResponse:
    def __init__(self, status=200, headers=None, message=None, stream=False):
        self.status_code = status
        self.headers = requests.structures.CaseInsensitiveDict(headers or {})
        self.headers.setdefault("Content-Type", "text/event-stream" if stream else "application/json")
        self.message = message
        self.stream = stream
        self.closed = False

    def iter_content(self, chunk_size):
        if self.message is None:
            return
        data = json.dumps(self.message).encode()
        if self.stream:
            middle = data.index(b",", data.index(b'"id"')) + 1
            yield b": heartbeat\r\ndata: " + data[:middle] + b"\r\n"
            yield b"data: " + data[middle:] + b"\r\n\r\n"
            raise AssertionError("gateway read past the SSE catalog response")
        yield data

    def close(self):
        self.closed = True


class FakeJenkins:
    def __init__(self):
        self.username = "alice"
        self.created = []
        self.revoked = []
        self.forwarded = []
        self.catalog = {None: ([GET_JOBS], None)}
        self.responses = []
        self.sessions = []
        self.sse_pages = set()
        self.failure = None

    @contextmanager
    def browser_session(self, cookie):
        yield object()

    def identity(self, browser):
        return self.username

    def create_token(self, browser, username, name):
        self.created.append((username, name))
        return "fixture-upstream-token-" + str(len(self.created)), "fixture-uuid-" + str(len(self.created))

    def revoke_token(self, username, token, token_uuid):
        self.revoked.append((username, token, token_uuid))
        return True

    def proxy(self, username, token, method, headers, body):
        self.forwarded.append((username, token, method, headers, body))
        msg = json.loads(body) if body else {}
        rpc = msg.get("method")
        reply = {"jsonrpc": "2.0", "id": msg.get("id")}
        if method == "DELETE":
            response = UpstreamResponse(204)
        elif rpc == "initialize":
            self.sessions.append(f"private-session-{len(self.sessions)}")
            reply["result"] = {"protocolVersion": PRIVATE_VERSION, "capabilities": {"tools": {}},
                               "serverInfo": {"name": "fixture", "version": "1"}}
            response = UpstreamResponse(headers={"Mcp-Session-Id": self.sessions[-1]}, message=reply)
        elif rpc == "notifications/initialized":
            response = UpstreamResponse(202)
        elif rpc == "tools/list":
            page = msg.get("params", {}).get("cursor")
            tools, cursor = self.catalog[page]
            reply["result"] = {"tools": tools}
            if cursor:
                reply["result"]["nextCursor"] = cursor
            if page and self.failure == "timeout":
                raise requests.Timeout("fixture timeout")
            if page and self.failure == "mismatch":
                reply["id"] = "wrong-id"
            response = UpstreamResponse(message=reply, stream=page in self.sse_pages)
        else:
            assert rpc == "tools/call"
            if self.failure == "lost":
                raise requests.Timeout("fixture lost reply")
            if self.failure == "challenge":
                reply.update(method="elicitation/create", params={"message": "private-prompt", "requestedSchema": {"type": "object"}})
            else:
                reply["result"] = CALL_RESULT
            response = UpstreamResponse(self.failure if isinstance(self.failure, int) else 200, message=reply)
        self.responses.append(response)
        return response

    @property
    def messages(self):
        return [json.loads(body) if body else {"method": method} for _, _, method, _, body in self.forwarded]

    @property
    def methods(self):
        return [message["method"] for message in self.messages]


def test_health_reports_gateway_version_without_jenkins(environment):
    app, client, _, _ = environment
    app.extensions["jenkins"] = None  # Any upstream call would fail.
    response = call(client, "get", "/mcp-oauth/health")
    version = Path(__file__).resolve().parents[1] / "VERSION"
    assert response.status_code == 200
    assert response.json == {"status": "ok", "version": version.read_text(encoding="ascii").strip()}


def test_release_metadata():
    root = Path(__file__).resolve().parents[1]
    version = (root / "VERSION").read_text(encoding="ascii").strip()
    assert re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version)
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert f"/badge/version-v{version}-blue)](CHANGELOG.md)" in readme
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(r"^## (\S+)", changelog, re.MULTILINE)[1] == version


@pytest.fixture
def environment(tmp_path):
    settings = dict(
        TESTING=True, PUBLIC_ORIGIN=ORIGIN, SECRET_KEY="fixture-signing-key", ENCRYPTION_KEY=Fernet.generate_key(),
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(tmp_path / "oauth.sqlite"),
    )
    app = create_app(settings)
    upstream = FakeJenkins()
    app.extensions["jenkins"] = upstream
    yield app, app.test_client(), upstream, settings
    with app.app_context():
        db.session.remove()
        db.engine.dispose()


def call(client, method, path, **kwargs):
    return getattr(client, method)(path, base_url=ORIGIN, **kwargs)


def register(client, **kwargs):
    data = dict(redirect_uris=[CALLBACK], token_endpoint_auth_method="none", client_name="ChatGPT")
    data.update(kwargs)
    response = call(client, "post", "/mcp-oauth/register", json=data)
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.json


def authorize(client, registration, decision="allow", changes=None):
    params = dict(
        client_id=registration["client_id"], response_type="code", redirect_uri=registration["redirect_uris"][0],
        code_challenge=CHALLENGE, code_challenge_method="S256", state="test-state",
        resource=RESOURCE, scope="mcp offline_access",
    )
    params.update(changes or {})
    path = "/mcp-oauth/authorize?" + urlencode(params)
    response = call(client, "get", path)
    assert response.status_code == 200, response.get_data(as_text=True)
    csrf = re.search(r'name="csrf" value="([^"]+)"', response.get_data(as_text=True)).group(1)
    response = call(client, "post", path, data={"csrf": csrf, "decision": decision})
    assert response.status_code == 302, response.get_data(as_text=True)
    redirected = urlsplit(response.location)
    assert redirected[:3] == urlsplit(params["redirect_uri"])[:3]
    query = parse_qs(redirected.query, keep_blank_values=True)
    for key, values in parse_qs(urlsplit(params["redirect_uri"]).query, keep_blank_values=True).items():
        assert query[key] == values
    assert query["state"] == ["test-state"]
    return query


def exchange(client, registration, code, verifier=VERIFIER):
    data = dict(
        grant_type="authorization_code", code=code, client_id=registration["client_id"],
        redirect_uri=registration["redirect_uris"][0], code_verifier=verifier, resource=RESOURCE,
    )
    if registration["token_endpoint_auth_method"] == "client_secret_basic":
        return call(client, "post", "/mcp-oauth/token", data=data,
                    auth=(registration["client_id"], registration["client_secret"]))
    if registration.get("client_secret"):
        data["client_secret"] = registration["client_secret"]
    return call(client, "post", "/mcp-oauth/token", data=data)


def connect(client):
    registration = register(client)
    code = authorize(client, registration)["code"][0]
    response = exchange(client, registration, code)
    assert response.status_code == 200, response.get_data(as_text=True)
    return registration, response.json


def mcp(client, token, **headers):
    return call(client, "post", "/mcp-oauth/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Authorization": "Bearer " + token, "Accept": ACCEPT, **headers})


def rpc(client, token, method, params=None, *, request_id=1, version="2025-11-25"):
    body = {"jsonrpc": "2.0", "method": method}
    if request_id is not None:
        body["id"] = request_id
    if params is not None:
        body["params"] = params
    headers = {"Authorization": "Bearer " + token, "Accept": ACCEPT}
    if method != "initialize":
        headers["MCP-Protocol-Version"] = version
    response = call(client, "post", "/mcp-oauth/mcp", json=body, headers=headers)
    assert "Mcp-Session-Id" not in response.headers
    return response


def initialize(client, token, caps, version="2025-11-25"):
    return rpc(client, token, "initialize", {"protocolVersion": version, "capabilities": caps,
               "clientInfo": {"name": "fixture-client", "version": "1"}}, request_id="init-id")


def test_discovery_and_anonymous_challenge(environment):
    _, client, upstream, _ = environment
    response = call(client, "post", "/mcp-oauth/mcp", json={})
    assert response.status_code == 401
    assert '/.well-known/oauth-protected-resource/mcp-oauth/mcp' in response.headers["WWW-Authenticate"]
    metadata = call(client, "get", "/.well-known/oauth-protected-resource/mcp-oauth/mcp").json
    assert metadata["resource"] == RESOURCE
    issuer = call(client, "get", "/.well-known/oauth-authorization-server/mcp-oauth").json
    assert issuer["code_challenge_methods_supported"] == ["S256"]
    assert issuer["issuer"] == metadata["authorization_servers"][0]
    assert "offline_access" in issuer["scopes_supported"]
    assert upstream.created == []


@pytest.mark.parametrize("method", ["none", "client_secret_post", "client_secret_basic"])
def test_registration_preserves_https_callbacks_at_limits(environment, method):
    app, client, _, _ = environment
    callbacks = [
        HOSTED_CALLBACK, "https://other.example", "https://chatgpt.com/other",
        "https://sub.claude.ai:443/other?", "https://claude.com/api/mcp/auth_callback/",
        "https://127.0.0.1:8765/callback", "https://[::1]:65535/return",
        "https://client.example:1", "https://Other.example/%2f?x=%20", MAX_CALLBACK,
    ]
    registration = register(client, redirect_uris=callbacks, token_endpoint_auth_method=method)
    assert registration["redirect_uris"] == callbacks
    with app.app_context():
        assert Client.query.one().redirect_uris == callbacks


@pytest.mark.parametrize("callbacks", [
    None, [], CALLBACK, [None], [""], [MAX_CALLBACK + "a"],
    [f"https://client.example/{i}" for i in range(11)],
] + [[HOSTED_CALLBACK, invalid] for invalid in [
    123, {}, "//client.example/cb", "ftp://client.example/cb", "http://chatgpt.com/cb",
    "https:///cb", "https://:443/cb", "https://user@client.example", "https://@client.example",
    "https://[::1/cb", "https://[::1]extra/cb", "https://client.example:/cb",
    "https://client.example:0", "https://client.example:65536", "https://client.example:+80",
    "https://client.example:abc", CALLBACK + "#", CALLBACK + "#fragment",
    " " + CALLBACK, "\n" + CALLBACK, CALLBACK + "\t", CALLBACK + "\x00", CALLBACK + "\x7f",
    CALLBACK + " raw", CALLBACK + "\\path", CALLBACK + "%", CALLBACK + "?a=%GG",
]])
def test_registration_rejects_invalid_callbacks_atomically(environment, callbacks):
    app, client, _, _ = environment
    response = call(client, "post", "/mcp-oauth/register", json={"redirect_uris": callbacks})
    assert response.status_code == 400
    assert response.json["error"] == "invalid_redirect_uri"
    with app.app_context():
        assert Client.query.count() == 0


@pytest.mark.parametrize("callback", LOOPBACK_CALLBACKS + [
    "http://127.0.0.1:1/callback", "http://[::1]:65535/callback",
])
def test_register_public_loopback_callback(environment, callback):
    _, client, upstream, _ = environment
    registration = register(client, client_name="pi", redirect_uris=[callback])
    assert registration["redirect_uris"] == [callback]
    assert registration["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in registration
    assert upstream.created == []


@pytest.mark.parametrize("callback", [
    "http://localhost:8765/callback",
    "http://127.0.0.2:8765/callback",
    "http://127.0.0.1.example:8765/callback",
    "http://[::2]:8765/callback",
    "http://[::1:8765/callback",
    "http://127.0.0.1/callback",
    "http://127.0.0.1:0/callback",
    "http://127.0.0.1:65536/callback",
    "http://127.0.0.1:+8765/callback",
    "http://127.0.0.1:８７６５/callback",
    "http://[::1]:000001/callback",
    "http://user@127.0.0.1:8765/callback",
    "http://127.0.0.1:8765/callback/",
    "http://127.0.0.1:8765/%63allback",
    "http://127.0.0.1:8765/callback?",
    "http://127.0.0.1:8765/callback#",
    "\nhttp://127.0.0.1:8765/callback",
])
def test_registration_rejects_invalid_loopback_callbacks(environment, callback):
    app, client, upstream, _ = environment
    response = call(client, "post", "/mcp-oauth/register", json={
        "redirect_uris": [LOOPBACK_CALLBACKS[0], callback], "token_endpoint_auth_method": "none",
    })
    assert response.status_code == 400
    assert response.json["error"] == "invalid_redirect_uri"
    with app.app_context():
        assert Client.query.count() == 0
    assert upstream.created == []


@pytest.mark.parametrize("method", ["client_secret_post", "client_secret_basic"])
def test_registration_rejects_loopback_for_confidential_clients(environment, method):
    app, client, _, _ = environment
    response = call(client, "post", "/mcp-oauth/register", json={
        "redirect_uris": LOOPBACK_CALLBACKS, "token_endpoint_auth_method": method,
    })
    assert response.status_code == 400
    assert response.json["error"] == "invalid_redirect_uri"
    with app.app_context():
        assert Client.query.count() == 0


@pytest.mark.parametrize("callback", APPROVED_CALLBACKS + [HOSTED_CALLBACK])
@pytest.mark.parametrize("method", ["none", "client_secret_post", "client_secret_basic"])
def test_successful_oauth_flow_and_secret_storage(environment, method, callback):
    app, client, upstream, _ = environment
    registration = register(client, token_endpoint_auth_method=method, redirect_uris=[callback],
                            client_name="Claude" if "claude." in callback else "ChatGPT")
    code = authorize(client, registration)["code"][0]
    if method == "client_secret_basic":
        response = call(client, "post", "/mcp-oauth/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": callback,
            "code_verifier": VERIFIER, "resource": RESOURCE,
        }, auth=(registration["client_id"], registration["client_secret"]))
    else:
        response = exchange(client, registration, code)
    assert response.status_code == 200, response.get_data(as_text=True)
    tokens = response.json
    assert tokens["refresh_token"] and tokens["expires_in"] == 3600
    result = mcp(client, tokens["access_token"])
    assert result.status_code == 200
    assert "getJobConfig" in {tool["name"] for tool in result.json["result"]["tools"]}
    assert upstream.forwarded[0][:2] == ("alice", "fixture-upstream-token-1")
    with app.app_context():
        connection = Connection.query.one()
        assert "fixture-upstream-token-1" not in connection.encrypted_token
        token = Token.query.one()
        assert token.access_token == digest(tokens["access_token"])
        assert token.refresh_token == digest(tokens["refresh_token"])
        assert Code.query.one().code == digest(code)
        assert registration.get("client_secret", "not-a-secret") != Client.query.one().client_secret
    assert exchange(client, registration, code).status_code == 400


@pytest.mark.parametrize("callback", APPROVED_CALLBACKS[2:])
def test_claude_flow_binds_registered_callback(environment, callback):
    _, client, upstream, _ = environment
    registration = register(client, client_name="Claude", redirect_uris=[callback])
    for other in APPROVED_CALLBACKS:
        if other == callback:
            continue
        params = dict(client_id=registration["client_id"], response_type="code", redirect_uri=other,
                      code_challenge=CHALLENGE, code_challenge_method="S256", resource=RESOURCE)
        assert call(client, "get", "/mcp-oauth/authorize?" + urlencode(params)).status_code == 400
    assert upstream.created == []
    code = authorize(client, registration)["code"][0]
    assert exchange(client, registration, code, verifier="wrong" * 10).status_code == 400
    response = call(client, "post", "/mcp-oauth/token", data=dict(
        grant_type="authorization_code", code=code, client_id=registration["client_id"],
        redirect_uri=CALLBACK, code_verifier=VERIFIER, resource=RESOURCE,
    ))
    assert response.status_code == 400
    assert exchange(client, registration, code).status_code == 200


@pytest.mark.parametrize("callback", LOOPBACK_CALLBACKS)
def test_loopback_oauth_flow(environment, callback):
    _, client, upstream, _ = environment
    registration = register(client, client_name="pi", redirect_uris=[callback])
    substitutes = [
        next(uri for uri in LOOPBACK_CALLBACKS if uri != callback),
        callback.replace(":8765/", ":8766/"),
        callback + "/other",
    ]
    params = dict(client_id=registration["client_id"], response_type="code", redirect_uri=callback,
                  code_challenge=CHALLENGE, code_challenge_method="S256", resource=RESOURCE)
    for changes in [*(dict(redirect_uri=uri) for uri in substitutes), {"code_challenge_method": "plain"}]:
        response = call(client, "get", "/mcp-oauth/authorize?" + urlencode(params | changes))
        assert response.status_code == 400
    assert authorize(client, registration, decision="deny")["error"] == ["access_denied"]
    assert upstream.created == []

    code = authorize(client, registration)["code"][0]
    assert exchange(client, registration, code, verifier="wrong" * 10).status_code == 400
    for uri in substitutes:
        response = call(client, "post", "/mcp-oauth/token", data=dict(
            grant_type="authorization_code", code=code, client_id=registration["client_id"],
            redirect_uri=uri, code_verifier=VERIFIER, resource=RESOURCE,
        ))
        assert response.status_code == 400
    granted = exchange(client, registration, code)
    assert granted.status_code == 200
    assert mcp(client, granted.json["access_token"]).status_code == 200

    refreshed = call(client, "post", "/mcp-oauth/token", data=dict(
        grant_type="refresh_token", refresh_token=granted.json["refresh_token"],
        client_id=registration["client_id"], resource=RESOURCE,
    ))
    assert refreshed.status_code == 200
    assert refreshed.json["refresh_token"] != granted.json["refresh_token"]
    assert mcp(client, granted.json["access_token"]).status_code == 401
    assert mcp(client, refreshed.json["access_token"]).status_code == 200
    assert len(upstream.created) == 1
    assert upstream.methods == ["initialize", "notifications/initialized", "tools/list", "DELETE"] * 2
    assert {request[:2] for request in upstream.forwarded} == {("alice", "fixture-upstream-token-1")}


def test_login_redirect_uses_existing_jenkins(environment):
    _, client, upstream, _ = environment
    upstream.username = None
    registration = register(client)
    query = urlencode(dict(client_id=registration["client_id"], response_type="code", redirect_uri=CALLBACK,
                           code_challenge=CHALLENGE, code_challenge_method="S256"))
    response = call(client, "get", "/mcp-oauth/authorize?" + query)
    assert response.status_code == 302
    assert response.location.startswith(ORIGIN + "/login?from=")
    assert upstream.created == []


@pytest.mark.parametrize("changes", [{"code_challenge_method": "plain"}, {"code_challenge": "bad"}, {"redirect_uri": "https://evil.example/cb"}, {"resource": "https://evil.example/mcp"}])
def test_authorize_rejects_invalid_requests(environment, changes):
    _, client, upstream, _ = environment
    registration = register(client)
    params = dict(client_id=registration["client_id"], response_type="code", redirect_uri=CALLBACK,
                  code_challenge=CHALLENGE, code_challenge_method="S256", resource=RESOURCE)
    params.update(changes)
    assert call(client, "get", "/mcp-oauth/authorize?" + urlencode(params)).status_code == 400
    assert upstream.created == []


@pytest.mark.parametrize("changes", [
    {"redirect_uri": HOSTED_CALLBACK.replace("8443", "8444")},
    {"redirect_uri": HOSTED_CALLBACK.replace("return", "other")},
    {"redirect_uri": HOSTED_CALLBACK.replace("tenant=a", "tenant=b")},
    {"redirect_uri": HOSTED_CALLBACK.replace("tenant=a", "tenant=%61")},
    {"code_challenge": None}, {"code_challenge_method": None}, {"code_challenge_method": "plain"},
])
def test_hosted_authorization_requires_exact_callback_and_s256(environment, changes):
    app, client, upstream, _ = environment
    registration = register(client, redirect_uris=[HOSTED_CALLBACK])
    params = dict(client_id=registration["client_id"], response_type="code", redirect_uri=HOSTED_CALLBACK,
                  code_challenge=CHALLENGE, code_challenge_method="S256", resource=RESOURCE)
    params.update(changes)
    query = urlencode({key: value for key, value in params.items() if value is not None})
    response = call(client, "get", "/mcp-oauth/authorize?" + query)
    assert response.status_code == 400
    assert not response.location
    assert not upstream.created
    with app.app_context():
        assert Code.query.count() == Token.query.count() == 0


def test_hosted_exchange_binds_selected_callback_client_resource_and_verifier(environment):
    app, client, _, _ = environment
    callbacks = [HOSTED_CALLBACK, "https://other.example"]
    registration = register(client, redirect_uris=callbacks)
    other = register(client, redirect_uris=callbacks)
    code = authorize(client, registration)["code"][0]
    data = dict(grant_type="authorization_code", client_id=registration["client_id"], code=code,
                redirect_uri=HOSTED_CALLBACK, code_verifier=VERIFIER, resource=RESOURCE)
    for change in [
        {"redirect_uri": callbacks[1]}, {"client_id": other["client_id"]},
        {"resource": RESOURCE + "/other"}, {"code_verifier": "wrong" * 10},
    ]:
        response = call(client, "post", "/mcp-oauth/token", data=data | change)
        assert response.status_code == 400
        assert not {"access_token", "refresh_token"}.intersection(response.json)
        with app.app_context():
            assert Token.query.count() == 0
    assert exchange(client, registration, code).status_code == 200
    replay = exchange(client, registration, code)
    assert replay.status_code == 400
    assert not {"access_token", "refresh_token"}.intersection(replay.json)
    with app.app_context():
        assert Token.query.count() == 1


@pytest.mark.parametrize("metadata, expected_name", [
    ({"client_name": "ChatGPT"}, "ChatGPT"), ({}, "Unnamed client"),
])
def test_hosted_consent_denial_and_csrf(environment, metadata, expected_name):
    app, client, upstream, _ = environment
    payload = dict(redirect_uris=["https://other.example", HOSTED_CALLBACK],
                   token_endpoint_auth_method="none", **metadata)
    registration = call(client, "post", "/mcp-oauth/register", json=payload)
    assert registration.status_code == 201
    params = dict(client_id=registration.json["client_id"], response_type="code", redirect_uri=HOSTED_CALLBACK,
                  code_challenge=CHALLENGE, code_challenge_method="S256", resource=RESOURCE)
    path = "/mcp-oauth/authorize?" + urlencode(params)
    page = call(client, "get", path)
    assert page.status_code == 200
    text = " ".join(re.sub(r"<[^>]+>", " ", page.get_data(as_text=True)).split())
    assert "Unverified client name" in text and expected_name in text
    assert "Callback destination" in text and "https://client.example:8443" in text
    assert "Only approve" in text and "Jenkins permissions" in text
    response = call(client, "post", path, data={"csrf": "bad", "decision": "allow"})
    assert response.status_code == 400
    denied = authorize(client, registration.json, decision="deny", changes={"redirect_uri": HOSTED_CALLBACK})
    assert denied["error"] == ["access_denied"]
    assert not {"code", "access_token", "refresh_token"}.intersection(denied)
    assert upstream.created == []
    with app.app_context():
        assert Code.query.count() == Token.query.count() == 0


def test_refresh_rotation_and_replay_revokes_family(environment):
    _, client, upstream, _ = environment
    registration, tokens = connect(client)
    data = dict(grant_type="refresh_token", refresh_token=tokens["refresh_token"], client_id=registration["client_id"], resource=RESOURCE)
    refreshed = call(client, "post", "/mcp-oauth/token", data=data)
    assert refreshed.status_code == 200, refreshed.get_data(as_text=True)
    assert refreshed.json["refresh_token"] != tokens["refresh_token"]
    assert mcp(client, tokens["access_token"]).status_code == 401
    assert mcp(client, refreshed.json["access_token"]).status_code == 200
    assert call(client, "post", "/mcp-oauth/token", data=data).status_code == 400
    assert mcp(client, refreshed.json["access_token"]).status_code == 401
    assert len(upstream.revoked) == 1


def test_client_cannot_refresh_or_revoke_other_connection(environment):
    _, client, upstream, _ = environment
    _, tokens = connect(client)
    other = register(client)
    assert call(client, "post", "/mcp-oauth/token", data=dict(grant_type="refresh_token", refresh_token=tokens["refresh_token"], client_id=other["client_id"])).status_code == 400
    assert call(client, "post", "/mcp-oauth/revoke", data=dict(token=tokens["access_token"], client_id=other["client_id"])).status_code in (400, 401)
    assert upstream.revoked == []
    assert mcp(client, tokens["access_token"]).status_code == 200


def test_revocation_and_expiry(environment):
    app, client, upstream, _ = environment
    registration, tokens = connect(client)
    response = call(client, "post", "/mcp-oauth/revoke", data=dict(token=tokens["refresh_token"], client_id=registration["client_id"]))
    assert response.status_code == 200, response.get_data(as_text=True)
    assert len(upstream.revoked) == 1
    assert mcp(client, tokens["access_token"]).status_code == 401
    _, tokens = connect(client)
    with app.app_context():
        token = Token.query.filter_by(access_token=digest(tokens["access_token"])).one()
        token.issued_at = int(time.time()) - 7200
        db.session.commit()
    assert mcp(client, tokens["access_token"]).status_code == 401


@pytest.mark.parametrize("version", ["2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"])
def test_local_lifecycle_without_jenkins(environment, version):
    app, client, upstream, _ = environment
    token = connect(client)[1]["access_token"]
    app.extensions["jenkins"] = None
    response = initialize(client, token, {}, version)
    assert response.status_code == 200 and response.mimetype == "application/json"
    assert response.json["id"] == "init-id"
    result = response.json["result"]
    assert result["protocolVersion"] == version
    assert set(result["capabilities"]) == {"tools"}
    assert result["serverInfo"]["name"] not in ("", "fixture")
    notified = rpc(client, token, "notifications/initialized", request_id=None, version=version)
    assert notified.status_code == 202 and not notified.data
    for identifier in (0, "001"):
        ping = rpc(client, token, "ping", request_id=identifier, version=version)
        assert ping.json == {"jsonrpc": "2.0", "id": identifier, "result": {}}
    assert not upstream.forwarded


def test_local_rejections(environment):
    _, client, upstream, _ = environment
    token = connect(client)[1]["access_token"]
    path = "/mcp-oauth/mcp"
    headers = {"Authorization": "Bearer " + token, "Accept": ACCEPT}
    for verb in ("get", "delete"):
        assert call(client, verb, path, headers=headers).status_code == 405
    # Flask rejects foreign hostnames before MCP admission checks the origin and port.
    for header, status in [({"Origin": "https://bad.example"}, 403), ({"Host": "bad.example"}, 400),
                           ({"Host": "jenkins.example.com:8443"}, 403),
                           ({"MCP-Protocol-Version": "2099-12-01"}, 400), ({"Accept": "text/plain"}, 406)]:
        assert mcp(client, token, **header).status_code == status
    payload = b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
    insecure = client.post(path, base_url=ORIGIN.replace("https:", "http:"), headers=headers,
                           data=payload, content_type="application/json")
    assert 400 <= insecure.status_code < 500
    for body, media, status in [(b"{", "application/json", 400), (b"[" + payload + b"]", "application/json", 400),
                                (payload, "text/plain", 415)]:
        assert call(client, "post", path, data=body, content_type=media, headers=headers).status_code == status
    cursor = rpc(client, token, "tools/list", {"cursor": "not-issued"})
    assert cursor.json["error"]["code"] == -32602
    unknown = rpc(client, token, "unknown/method")
    assert unknown.json["error"]["code"] == -32601
    assert not upstream.forwarded


def test_tool_error_is_not_logged_as_success(environment, monkeypatch, caplog):
    _, client, _, _ = environment
    token = connect(client)[1]["access_token"]
    monkeypatch.setitem(CALL_RESULT, "isError", True)
    response = rpc(client, token, "tools/call", {"name": "getJobs", "arguments": {}})
    assert response.json["result"]["isError"] is True
    events = [json.loads(r.getMessage()) for r in caplog.records if r.name == "gateway.mcp"]
    assert events[-1]["stage"] == "result" and events[-1]["outcome"] == "failure"


def test_direct_call_private_wire_contract(environment):
    _, client, upstream, _ = environment
    token = connect(client)[1]["access_token"]
    params = {"name": "getJobs", "arguments": {"folder": "fixture"}}
    response = rpc(client, token, "tools/call", params, request_id="client-id")
    assert response.json == {"jsonrpc": "2.0", "id": "client-id", "result": CALL_RESULT}
    assert upstream.methods == ["initialize", "notifications/initialized", "tools/list", "tools/call", "DELETE"]
    init, initialized, listing, invocation, _ = upstream.messages
    assert init["params"]["protocolVersion"] == PRIVATE_VERSION
    assert "id" not in initialized
    assert not listing.get("params", {}).get("cursor")
    assert invocation["params"] == params
    for index, (user, secret, verb, raw, body) in enumerate(upstream.forwarded):
        assert (user, secret) == ("alice", "fixture-upstream-token-1")
        assert token not in str(raw) and token not in str(body)
        headers = requests.structures.CaseInsensitiveDict(raw)
        assert verb == ("DELETE" if index == 4 else "POST")
        if verb == "POST":
            assert headers["Accept"] == ACCEPT
            assert headers["Content-Type"] == "application/json"
        assert headers.get("Mcp-Session-Id") == (upstream.sessions[0] if index else None)
        if index:
            assert headers["MCP-Protocol-Version"] == PRIVATE_VERSION
    assert all(r.closed for r in upstream.responses)
    for access in (token, connect(client)[1]["access_token"]):
        assert mcp(client, access, **{"Mcp-Session-Id": upstream.sessions[0]}).status_code == 400
    assert len(upstream.forwarded) == 5


@pytest.mark.parametrize("failure", [401, 403, "lost", "challenge"])
def test_upstream_failure_has_no_retry_or_interactive_relay(environment, failure):
    _, client, upstream, _ = environment
    token = connect(client)[1]["access_token"]
    upstream.failure = failure
    response = rpc(client, token, "tools/call", {"name": "getJobs", "arguments": {}})
    assert b"private-prompt" not in response.data and b"fixture lost reply" not in response.data
    assert response.status_code >= 400 or "error" in response.json or response.json["result"]["isError"]
    assert upstream.methods == ["initialize", "notifications/initialized", "tools/list", "tools/call", "DELETE"]
    if failure == 401:
        assert len(upstream.revoked) == 1
        assert mcp(client, token).status_code == 401
    else:
        assert not upstream.revoked


def test_state_persists_across_app_restart(environment):
    app, client, upstream, settings = environment
    _, tokens = connect(client)
    app2 = create_app(settings)
    app2.extensions["jenkins"] = upstream
    assert mcp(app2.test_client(), tokens["access_token"]).status_code == 200


def test_cleanup_revokes_abandoned_authorizations(environment):
    app, client, upstream, _ = environment
    registration = register(client)
    authorize(client, registration)
    with app.app_context():
        Code.query.one().auth_time = int(time.time()) - 500
        db.session.commit()
    result = app.test_cli_runner().invoke(args=["cleanup"])
    assert result.exit_code == 0, result.output
    assert len(upstream.revoked) == 1

@pytest.mark.parametrize("data", [{"grant_types": None}, {"grant_types": [None]}, {"redirect_uris": "x"}, {"scope": None}, {"token_endpoint_auth_method": []}])
def test_malformed_registration_is_rejected(environment, data):
    _, client, _, _ = environment
    payload = dict(redirect_uris=[CALLBACK])
    payload.update(data)
    assert call(client, "post", "/mcp-oauth/register", json=payload).status_code == 400


def test_expired_connection_rejects_access_and_refresh(environment):
    app, client, _, _ = environment
    registration, tokens = connect(client)
    with app.app_context():
        Connection.query.one().expires_at = int(time.time()) - 1
        db.session.commit()
    assert mcp(client, tokens["access_token"]).status_code == 401
    assert call(client, "post", "/mcp-oauth/token", data=dict(grant_type="refresh_token", client_id=registration["client_id"], refresh_token=tokens["refresh_token"])).status_code == 400


def test_expired_code_and_wrong_resource(environment):
    app, client, _, _ = environment
    registration = register(client)
    code = authorize(client, registration)["code"][0]
    with app.app_context():
        Code.query.one().auth_time = int(time.time()) - 500
        db.session.commit()
    assert exchange(client, registration, code).status_code == 400
    assert call(client, "post", "/mcp-oauth/token", data={"resource": "https://evil.example"}).status_code == 400


def test_missing_bearer_and_wrong_session_do_not_reach_jenkins(environment):
    _, client, upstream, _ = environment
    assert mcp(client, "invalid").status_code == 401
    _, tokens = connect(client)
    assert mcp(client, "invalid", **{"Mcp-Session-Id": "unbound"}).status_code == 401
    assert mcp(client, tokens["access_token"], **{"Mcp-Session-Id": "unbound"}).status_code == 400
    assert upstream.forwarded == []
