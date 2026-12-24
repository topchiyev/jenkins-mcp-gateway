import base64
import hashlib
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gateway import create_app
from models import Client, Code, Connection, Token, db, digest

ORIGIN = "https://jenkins.example.com"
RESOURCE = ORIGIN + "/mcp-oauth/mcp"
CALLBACK = "https://chatgpt.com/connector/oauth/test-callback"
APPROVED_CALLBACKS = [
    CALLBACK,
    "https://chatgpt.com/connector_platform_oauth_redirect",
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
]
LOOPBACK_CALLBACKS = ["http://127.0.0.1:8765/callback", "http://[::1]:8765/callback"]
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


class UpstreamResponse:
    def __init__(self, status=200, headers=None):
        self.status_code = status
        self.headers = headers or {"Content-Type": "application/json", "Mcp-Session-Id": "upstream-session"}
        self.closed = False

    def iter_content(self, chunk_size):
        yield b'{"jsonrpc":"2.0","id":1,"result":{"tools":[]}}'

    def close(self):
        self.closed = True


class FakeJenkins:
    def __init__(self):
        self.username = "alice"
        self.created = []
        self.revoked = []
        self.forwarded = []
        self.status = 200
        self.response_headers = None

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
        return UpstreamResponse(self.status, self.response_headers)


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
    query = parse_qs(redirected.query)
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
                headers={"Authorization": "Bearer " + token, **headers})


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


@pytest.mark.parametrize("uri", ["https://evil.example/cb", "http://chatgpt.com/connector/oauth/test", "https://chatgpt.com.evil.example/cb", "https://chatgpt.com/other", "https://chatgpt.com/connector/oauth/x#fragment", "https://user@chatgpt.com/connector/oauth/x"])
def test_registration_rejects_other_callbacks(environment, uri):
    _, client, _, _ = environment
    response = call(client, "post", "/mcp-oauth/register", json={"redirect_uris": [uri]})
    assert response.status_code == 400


@pytest.mark.parametrize("host", ["claude.ai", "claude.com"])
@pytest.mark.parametrize("template", [
    "http://{host}/api/mcp/auth_callback",
    "https://{host}.evil.example/api/mcp/auth_callback",
    "https://sub.{host}/api/mcp/auth_callback",
    "https://{host}:443/api/mcp/auth_callback",
    "https://user@{host}/api/mcp/auth_callback",
    "https://{host}/api/mcp/auth_callback/",
    "https://{host}/api/mcp/auth_callback/other",
    "https://{host}/other",
    "https://{host}/api/mcp/auth_callback?next=evil",
    "https://{host}/api/mcp/auth_callback?",
    "https://{host}/api/mcp/auth_callback#fragment",
    "https://{host}/api/mcp/auth_callback#",
])
def test_registration_rejects_claude_callback_lookalikes(environment, host, template):
    app, client, _, _ = environment
    response = call(client, "post", "/mcp-oauth/register", json={
        "redirect_uris": ["https://" + host + "/api/mcp/auth_callback", template.format(host=host)],
    })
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
    "https://127.0.0.1:8765/callback",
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


@pytest.mark.parametrize("callback", APPROVED_CALLBACKS)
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
    assert [call[:2] for call in upstream.forwarded] == [("alice", "fixture-upstream-token-1")] * 2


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


def test_bad_pkce_and_wrong_client_rejected(environment):
    _, client, _, _ = environment
    registration = register(client)
    code = authorize(client, registration)["code"][0]
    assert exchange(client, registration, code, "wrong" * 10).status_code == 400
    other = register(client)
    assert exchange(client, other, code).status_code == 400
    assert exchange(client, registration, code).status_code == 200


def test_denial_and_csrf(environment):
    _, client, upstream, _ = environment
    registration = register(client)
    assert authorize(client, registration, decision="deny")["error"] == ["access_denied"]
    params = dict(client_id=registration["client_id"], response_type="code", redirect_uri=CALLBACK,
                  code_challenge=CHALLENGE, code_challenge_method="S256")
    response = call(client, "post", "/mcp-oauth/authorize?" + urlencode(params), data={"csrf": "bad", "decision": "allow"})
    assert response.status_code == 400
    assert upstream.created == []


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


def test_mcp_sessions_isolated_and_jenkins_permissions_preserved(environment):
    _, client, upstream, _ = environment
    _, first = connect(client)
    assert mcp(client, first["access_token"]).status_code == 200
    _, second = connect(client)
    assert mcp(client, second["access_token"], **{"Mcp-Session-Id": "upstream-session"}).status_code == 403
    assert mcp(client, first["access_token"], **{"Mcp-Session-Id": "upstream-session"}).status_code == 200
    upstream.status = 403
    assert mcp(client, first["access_token"]).status_code == 403
    upstream.status = 401
    assert mcp(client, first["access_token"]).status_code == 401
    assert len(upstream.revoked) == 1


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
    assert mcp(client, tokens["access_token"], **{"Mcp-Session-Id": "unbound"}).status_code == 403
    assert upstream.forwarded == []
