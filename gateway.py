"""Jenkins-backed OAuth authorization server and transparent MCP gateway."""
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import idna
import requests
from authlib.common.urls import add_params_to_qs
from authlib.integrations.flask_oauth2 import AuthorizationServer
from authlib.oauth2.rfc6749 import InvalidGrantError, OAuth2Error
from authlib.oauth2.rfc6749.grants import AuthorizationCodeGrant, RefreshTokenGrant
from authlib.oauth2.rfc7009 import RevocationEndpoint
from authlib.oauth2.rfc7636 import CodeChallenge
from cryptography.fernet import Fernet
from flask import (
    Flask, Response, current_app, g, jsonify, redirect, render_template,
    request, session, stream_with_context,
)
from sqlalchemy import event, update
from werkzeug.middleware.proxy_fix import ProxyFix

from jenkins import Jenkins, JenkinsError
import job_tools
import mcp_tools
from models import Client, Code, ConfigTransfer, Connection, JobAction, McpSession, Token, ToolSession, User, db, digest


PREFIX = "/mcp-oauth"
SCOPES = {"mcp", "offline_access"}
LOOPBACK_CALLBACK = re.compile(r"http://(?:127\.0\.0\.1|\[::1\]):([0-9]{1,5})/callback")


def valid_https_callback(uri):
    # Check before urlsplit can strip controls or lose an empty fragment.
    if re.search(r"[^A-Za-z0-9._~:/?\[\]@!$&'()*+,;=%-]|%(?![0-9a-fA-F]{2})", uri):
        return False
    try:
        parsed = urlsplit(uri)
        if parsed.scheme != "https" or not parsed.hostname:
            return False
        if not re.fullmatch(r"(?:\[[0-9a-fA-F:.]+\]|[A-Za-z0-9.-]+)(?::[0-9]+)?", parsed.netloc):
            return False
        if parsed.port == 0:  # urlsplit raises for out-of-range ports
            return False
        if not parsed.netloc.startswith("["):
            idna.encode(parsed.hostname)
        return not re.search(r"[\[\]]", parsed.path + parsed.query)
    except (ValueError, idna.IDNAError):
        return False


def authorization_response(server, grant, user):
    response = server.create_authorization_response(grant_user=user, grant=grant)
    uri = grant.request.payload.redirect_uri
    if response.status_code == 302 and "?" in uri:
        # Authlib re-encodes existing fields on both approval and denial. Keep
        # only its appended parameters, attached to the original URI verbatim.
        original = urlsplit(uri).query
        encoded = add_params_to_qs(original, [])
        query = urlsplit(response.headers["Location"]).query
        params = query.removeprefix(encoded + "&" if encoded else "")
        response.headers["Location"] = uri + ("&" if original else "") + params
    return response


def revoke_connection(connection):
    if connection is None:
        return
    connection.revoked = True
    db.session.commit()
    if not connection.upstream_revoked:
        token = current_app.extensions["cipher"].decrypt(connection.encrypted_token.encode()).decode()
        if current_app.extensions["jenkins"].revoke_token(
            connection.username, token, connection.token_uuid
        ):
            connection.upstream_revoked = True
            connection.encrypted_token = ""
            db.session.commit()


class S256Challenge(CodeChallenge):
    SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]


class CodeGrant(AuthorizationCodeGrant):
    TOKEN_ENDPOINT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]

    def save_authorization_code(self, code, oauth_request):
        data = oauth_request.payload.data
        record = Code(
            code=digest(code), client_id=oauth_request.client.client_id,
            redirect_uri=oauth_request.payload.redirect_uri, scope=oauth_request.scope,
            connection_id=g.connection_id, code_challenge=data["code_challenge"],
            code_challenge_method="S256",
        )
        db.session.add(record)
        db.session.commit()

    def query_authorization_code(self, code, client):
        record = Code.query.filter_by(code=digest(code), client_id=client.client_id).first()
        if record is None or record.consumed or record.is_expired():
            return None
        connection = db.session.get(Connection, record.connection_id)
        return record if connection and connection.is_active() else None

    def delete_authorization_code(self, code):
        # The atomic consume is performed by save_token, in the same transaction.
        pass

    def authenticate_user(self, code):
        connection = db.session.get(Connection, code.connection_id)
        return db.session.get(User, connection.username)


class RefreshGrant(RefreshTokenGrant):
    TOKEN_ENDPOINT_AUTH_METHODS = CodeGrant.TOKEN_ENDPOINT_AUTH_METHODS
    INCLUDE_NEW_REFRESH_TOKEN = True

    def authenticate_refresh_token(self, refresh_token):
        token = Token.query.filter_by(refresh_token=digest(refresh_token)).first()
        if token is None:
            return None
        connection = db.session.get(Connection, token.connection_id)
        # Check the requesting client before changing any connection state.
        if not token.check_client(self.request.client):
            return None
        if token.refresh_token_revoked_at:
            revoke_connection(connection)
            return None
        return token if connection and connection.is_active() else None

    def authenticate_user(self, token):
        connection = db.session.get(Connection, token.connection_id)
        return db.session.get(User, connection.username)

    def revoke_old_credential(self, token):
        # Rotation is atomically recorded alongside the new token by save_token.
        pass


class RevokeEndpoint(RevocationEndpoint):
    CLIENT_AUTH_METHODS = CodeGrant.TOKEN_ENDPOINT_AUTH_METHODS

    def query_token(self, value, token_type_hint):
        hashed = digest(value)
        return Token.query.filter(
            (Token.access_token == hashed) | (Token.refresh_token == hashed)
        ).first()

    def revoke_token(self, token, oauth_request):
        revoke_connection(db.session.get(Connection, token.connection_id))


def save_token(payload, oauth_request):
    now = int(time.time())
    if oauth_request.payload.grant_type == "authorization_code":
        code = oauth_request.authorization_code
        connection_id = code.connection_id
        changed = db.session.execute(
            update(Code).where(Code.id == code.id, Code.consumed.is_(False))
            .values(consumed=True)
        ).rowcount
    else:
        previous = oauth_request.refresh_token
        connection_id = previous.connection_id
        changed = db.session.execute(
            update(Token).where(Token.id == previous.id, Token.refresh_token_revoked_at == 0)
            .values(refresh_token_revoked_at=now, access_token_revoked_at=now)
        ).rowcount
    if changed != 1:
        db.session.rollback()
        raise InvalidGrantError()
    db.session.add(Token(
        client_id=oauth_request.client.client_id, connection_id=connection_id,
        token_type=payload["token_type"], access_token=digest(payload["access_token"]),
        refresh_token=digest(payload["refresh_token"]) if payload.get("refresh_token") else None,
        scope=payload.get("scope", "mcp"), issued_at=now, expires_in=payload["expires_in"],
    ))
    db.session.commit()


def create_app(overrides=None):
    app = Flask(__name__)
    version = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()
    state_dir = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/jenkins-mcp-oauth"))
    app.config.update(
        PUBLIC_ORIGIN=os.environ.get("PUBLIC_ORIGIN", ""),
        JENKINS_URL=os.environ.get("JENKINS_URL", "http://127.0.0.1:8080"),
        SQLALCHEMY_DATABASE_URI="sqlite:///" + str(state_dir / "oauth.sqlite"),
        SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"timeout": 30}},
        SECRET_KEY=os.environ.get("SESSION_SECRET"),
        ENCRYPTION_KEY=os.environ.get("ENCRYPTION_KEY"),
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        SESSION_COOKIE_NAME="jenkins_mcp_consent", SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_PATH=PREFIX, PERMANENT_SESSION_LIFETIME=600,
        OAUTH2_ACCESS_TOKEN_GENERATOR=True, OAUTH2_REFRESH_TOKEN_GENERATOR=True,
        OAUTH2_TOKEN_EXPIRES_IN={"authorization_code": 3600, "refresh_token": 3600},
        OAUTH2_SCOPES_SUPPORTED=["mcp", "offline_access"],
        CONNECTION_LIFETIME=7 * 24 * 3600,
    )
    if overrides:
        app.config.update(overrides)
    if not app.config["SECRET_KEY"] or not app.config["ENCRYPTION_KEY"]:
        raise RuntimeError("SESSION_SECRET and ENCRYPTION_KEY must be configured.")
    origin = app.config["PUBLIC_ORIGIN"].rstrip("/")
    if urlsplit(origin).scheme != "https":
        raise RuntimeError("PUBLIC_ORIGIN must use HTTPS.")
    app.config["TRUSTED_HOSTS"] = [urlsplit(origin).hostname]
    app.config["ISSUER"] = origin + PREFIX
    app.config["RESOURCE"] = origin + PREFIX + "/mcp"
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.extensions["cipher"] = Fernet(app.config["ENCRYPTION_KEY"])
    app.extensions["jenkins"] = Jenkins(app.config["JENKINS_URL"], origin)
    db.init_app(app)
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def configure_sqlite(connection, record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        db.create_all()
    server = AuthorizationServer(
        app, query_client=lambda client_id: Client.query.filter_by(client_id=client_id).first(),
        save_token=save_token,
    )
    server.register_grant(CodeGrant, [S256Challenge(required=True)])
    server.register_grant(RefreshGrant)
    server.register_endpoint(RevokeEndpoint)

    @app.after_request
    def secure_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.errorhandler(JenkinsError)
    def jenkins_error(error):
        return render_template("error.html", message=str(error)), 502

    @app.route(PREFIX + "/health")
    def health():
        return jsonify(status="ok", version=version)

    @app.route("/.well-known/oauth-authorization-server/mcp-oauth")
    @app.route(PREFIX + "/.well-known/oauth-authorization-server")
    def metadata():
        issuer = app.config["ISSUER"]
        return jsonify(
            issuer=issuer, authorization_endpoint=issuer + "/authorize",
            token_endpoint=issuer + "/token", registration_endpoint=issuer + "/register",
            revocation_endpoint=issuer + "/revoke", response_types_supported=["code"],
            grant_types_supported=["authorization_code", "refresh_token"],
            token_endpoint_auth_methods_supported=CodeGrant.TOKEN_ENDPOINT_AUTH_METHODS,
            code_challenge_methods_supported=["S256"], scopes_supported=sorted(SCOPES),
        )

    @app.route("/.well-known/oauth-protected-resource/mcp-oauth/mcp")
    @app.route(PREFIX + "/.well-known/oauth-protected-resource")
    def resource_metadata():
        return jsonify(
            resource=app.config["RESOURCE"], authorization_servers=[app.config["ISSUER"]],
            scopes_supported=sorted(SCOPES), bearer_methods_supported=["header"],
        )

    @app.route(PREFIX + "/register", methods=["POST"])
    def register():
        if request.content_length and request.content_length > 16384:
            return jsonify(error="invalid_client_metadata"), 413
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="invalid_client_metadata"), 400
        redirects = data.get("redirect_uris")
        if not isinstance(redirects, list) or not 1 <= len(redirects) <= 10:
            return jsonify(error="invalid_redirect_uri"), 400
        method = data.get("token_endpoint_auth_method", "client_secret_basic")
        for uri in redirects:
            if not isinstance(uri, str) or len(uri) > 2048:
                return jsonify(error="invalid_redirect_uri"), 400
            if method == "none":
                loopback = LOOPBACK_CALLBACK.fullmatch(uri)
                if loopback and 1 <= int(loopback[1]) <= 65535:
                    continue
            if not valid_https_callback(uri):
                return jsonify(error="invalid_redirect_uri"), 400
        if method not in CodeGrant.TOKEN_ENDPOINT_AUTH_METHODS:
            return jsonify(error="invalid_client_metadata"), 400
        grant_types = data.get("grant_types", ["authorization_code", "refresh_token"])
        if not isinstance(grant_types, list) or not all(isinstance(value, str) for value in grant_types):
            return jsonify(error="invalid_client_metadata"), 400
        if not set(grant_types).issubset(
            {"authorization_code", "refresh_token"}
        ) or data.get("response_types", ["code"]) != ["code"]:
            return jsonify(error="invalid_client_metadata"), 400
        if not isinstance(data.get("scope", "mcp offline_access"), str):
            return jsonify(error="invalid_client_metadata"), 400
        scopes = data.get("scope", "mcp offline_access").split()
        if not set(scopes).issubset(SCOPES) or "mcp" not in scopes:
            return jsonify(error="invalid_client_metadata"), 400
        if Client.query.count() >= 10000:
            return jsonify(error="temporarily_unavailable"), 503
        secret = secrets.token_urlsafe(32) if method != "none" else ""
        info = dict(
            client_name=str(data.get("client_name") or "").strip()[:100] or "Unnamed client",
            redirect_uris=redirects,
            grant_types=["authorization_code", "refresh_token"], response_types=["code"],
            scope=" ".join(scopes), token_endpoint_auth_method=method,
        )
        client = Client(
            client_id=secrets.token_urlsafe(24), client_secret=digest(secret) if secret else "",
            client_id_issued_at=int(time.time()),
        )
        client.set_client_metadata(info)
        db.session.add(client)
        db.session.commit()
        output = dict(info, client_id=client.client_id, client_id_issued_at=client.client_id_issued_at)
        if secret:
            output.update(client_secret=secret, client_secret_expires_at=0)
        return jsonify(output), 201

    @app.route(PREFIX + "/authorize", methods=["GET", "POST"])
    def authorize():
        for key in request.args:
            if len(request.args.getlist(key)) != 1:
                return jsonify(error="invalid_request"), 400
        if request.args.get("resource", app.config["RESOURCE"]) != app.config["RESOURCE"]:
            return jsonify(error="invalid_target"), 400
        if (request.args.get("code_challenge_method") != "S256"
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", request.args.get("code_challenge", ""))):
            return jsonify(error="invalid_request", error_description="S256 PKCE is required."), 400
        if not request.args.get("redirect_uri"):
            return jsonify(error="invalid_request"), 400
        try:
            grant = server.get_consent_grant(end_user=None)
        except OAuth2Error as error:
            return jsonify(error=error.error, error_description=error.description), 400
        query_hash = digest(request.query_string.decode())
        upstream = app.extensions["jenkins"]
        with upstream.browser_session(request.headers.get("Cookie", "")) as browser:
            username = upstream.identity(browser)
            if not username:
                target = PREFIX + "/authorize?" + request.query_string.decode()
                return redirect(origin + "/login?from=" + quote(target, safe=""))
            if request.method == "GET":
                nonce = secrets.token_urlsafe(32)
                session["consent"] = dict(nonce=nonce, query=query_hash, username=username, at=time.time())
                session.permanent = True
                callback = urlsplit(grant.request.payload.redirect_uri)
                return render_template(
                    "consent.html", client_name=grant.request.client.client_name or "Unnamed client",
                    destination=f"{callback.scheme}://{callback.netloc}",
                    username=username, nonce=nonce,
                )
            pending = session.pop("consent", {})
            if (pending.get("query") != query_hash or pending.get("username") != username
                    or time.time() - pending.get("at", 0) > 600
                    or not hmac.compare_digest(pending.get("nonce", ""), request.form.get("csrf", ""))):
                return jsonify(error="invalid_request", error_description="Consent expired. Restart connection."), 400
            if request.form.get("decision") != "allow":
                return authorization_response(server, grant, None)
            connection_id = secrets.token_urlsafe(24)
            api_token, token_uuid = upstream.create_token(
                browser, username, "ChatGPT MCP " + connection_id
            )
        if not db.session.get(User, username):
            db.session.add(User(id=username))
        connection = Connection(
            id=connection_id, client_id=grant.request.client.client_id, username=username,
            encrypted_token=app.extensions["cipher"].encrypt(api_token.encode()).decode(),
            token_uuid=token_uuid, expires_at=int(time.time()) + app.config["CONNECTION_LIFETIME"],
        )
        db.session.add(connection)
        db.session.commit()
        g.connection_id = connection_id
        response = authorization_response(server, grant, db.session.get(User, username))
        if response.status_code != 302 or "code=" not in response.headers.get("Location", ""):
            revoke_connection(connection)
        return response

    @app.route(PREFIX + "/token", methods=["POST"])
    def token():
        if request.form.get("resource", app.config["RESOURCE"]) != app.config["RESOURCE"]:
            return jsonify(error="invalid_target"), 400
        return server.create_token_response()

    @app.route(PREFIX + "/revoke", methods=["POST"])
    def revoke():
        return server.create_endpoint_response("revocation")

    def challenge(error=None):
        value = 'Bearer resource_metadata="' + origin + '/.well-known/oauth-protected-resource/mcp-oauth/mcp"'
        if error:
            value += ', error="' + error + '"'
        response = jsonify(error=error or "authentication_required")
        response.status_code = 401
        response.headers["WWW-Authenticate"] = value
        return response

    app.add_url_rule(PREFIX + "/job-approval/<handle>", view_func=job_tools.approval_page, methods=["GET", "POST"])

    @app.route(PREFIX + "/mcp", methods=["GET", "POST", "DELETE"])
    def mcp():
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return challenge()
        credential = Token.query.filter_by(access_token=digest(header[7:])).first()
        if credential is None or credential.is_revoked() or credential.is_expired():
            return challenge("invalid_token")
        connection = db.session.get(Connection, credential.connection_id)
        if not connection or not connection.is_active() or "mcp" not in credential.scope.split():
            return challenge("invalid_token")
        session_id = request.headers.get("Mcp-Session-Id")
        if session_id:
            bound = db.session.get(McpSession, session_id)
            if not bound or bound.connection_id != connection.id or bound.expires_at < time.time():
                return jsonify(error="invalid_mcp_session"), 403
        allowed = ["Accept", "Content-Type", "Mcp-Session-Id", "MCP-Protocol-Version", "Last-Event-ID"]
        headers = {name: request.headers[name] for name in allowed if name in request.headers}
        api_token = app.extensions["cipher"].decrypt(connection.encrypted_token.encode()).decode()
        body = request.get_data()
        message = mcp_tools.request_message(request.method, body)
        method = message.get("method")
        params = message.get("params")
        if method == "tools/call" and isinstance(params, dict):
            tool = params.get("name")
            if isinstance(tool, str) and any(desc["name"] == tool for desc in job_tools.TOOLS):
                catalog = db.session.get(ToolSession, mcp_tools.session_key(connection.id, session_id))
                if catalog and tool in catalog.owned_tools:
                    reply = {"jsonrpc": "2.0", "id": message["id"]}
                    try:
                        result = job_tools.call_tool(connection, api_token, tool, params.get("arguments", {}))
                    except JenkinsError as error:
                        reply["result"] = {"isError": True, "content": [{"type": "text", "text": str(error)}]}
                    else:
                        protocol = request.headers.get("MCP-Protocol-Version", "")
                        if (result.get("status") == "approval_required" and catalog.allows_url
                                and re.fullmatch(r"\d{4}-\d{2}-\d{2}", protocol) and protocol >= "2025-11-25"):
                            reply["error"] = {"code": -32042, "message": "Human approval is required.", "data": {
                                "elicitations": [{"mode": "url", "message": "Review and approve this Jenkins job action.",
                                                  "elicitationId": result["action"], "url": result["approvalUrl"]}],
                                "action": result["action"],
                            }}
                        else:
                            reply["result"] = {"structuredContent": result,
                                               "content": [{"type": "text", "text": json.dumps(result)}]}
                            if result.get("status") in {"failed", "uncertain"}:
                                reply["result"]["isError"] = True
                    return Response(mcp_tools.reply(reply), mimetype="application/json")
        upstream = app.extensions["jenkins"]
        try:
            response = upstream.proxy(connection.username, api_token, request.method, headers, body)
        except requests.RequestException:
            return jsonify(error="jenkins_unavailable"), 502
        if response.status_code == 401:
            response.close()
            revoke_connection(connection)
            return challenge("invalid_token")
        new_id = response.headers.get("Mcp-Session-Id")
        if new_id and response.status_code < 400:
            existing = db.session.get(McpSession, new_id)
            if existing and existing.connection_id != connection.id:
                response.close()
                return jsonify(error="invalid_mcp_session"), 403
            if not existing:
                db.session.add(McpSession(id=new_id, connection_id=connection.id, expires_at=connection.expires_at))
                db.session.commit()
        effective_session = new_id or session_id
        if method == "initialize" and effective_session and response.status_code == 200:
            mcp_tools.save_session(connection, effective_session, allows_url=mcp_tools.allows_url_elicitation(message))
        if (method == "tools/list" and response.status_code == 200
                and (params is None or isinstance(params, dict) and params.get("cursor") is None)):
            def next_page(cursor):
                page_headers = dict(headers)
                if effective_session:
                    page_headers["Mcp-Session-Id"] = effective_session
                payload = {**message, "params": {**(params or {}), "cursor": cursor}}
                page = upstream.proxy(connection.username, api_token, "POST", page_headers, mcp_tools.reply(payload))
                if page.headers.get("Mcp-Session-Id") not in (None, effective_session):
                    page.close()
                    raise ValueError("Jenkins returned an unexpected MCP session.")
                return page

            try:
                catalog, owned = mcp_tools.merge_catalog(response, message, next_page, job_tools.TOOLS)
            except (ValueError, RecursionError, requests.RequestException):
                mcp_tools.save_session(connection, effective_session, owned_tools=[])
                return jsonify(jsonrpc="2.0", id=message["id"],
                               error={"code": -32603, "message": "Jenkins tool discovery failed."})
            mcp_tools.save_session(connection, effective_session, owned_tools=owned)
            output = Response(mcp_tools.reply(catalog.message, catalog.content_type), mimetype=catalog.content_type)
            if new_id:
                output.headers["Mcp-Session-Id"] = new_id
            return output
        if request.method == "DELETE" and session_id and response.status_code < 400:
            db.session.delete(db.session.get(McpSession, session_id))
            ToolSession.query.filter_by(key=mcp_tools.session_key(connection.id, session_id)).delete()
            db.session.commit()
        excluded = {"connection", "transfer-encoding", "content-length", "content-encoding", "set-cookie", "keep-alive", "upgrade", "authorization"}
        output_headers = {key: value for key, value in response.headers.items() if key.lower() not in excluded}

        def chunks():
            try:
                yield from response.iter_content(chunk_size=8192)
            finally:
                response.close()

        return Response(stream_with_context(chunks()), status=response.status_code, headers=output_headers)

    @app.cli.command("cleanup")
    def cleanup():
        for connection in Connection.query.filter(
            (Connection.expires_at <= int(time.time())) | Connection.revoked.is_(True)
        ).all():
            revoke_connection(connection)
        # An unredeemed authorization code must not leave a usable upstream token indefinitely.
        for code in Code.query.filter(Code.consumed.is_(False), Code.auth_time < int(time.time()) - 120).all():
            revoke_connection(db.session.get(Connection, code.connection_id))
            code.consumed = True
        now = int(time.time())
        McpSession.query.filter(McpSession.expires_at < now).delete()
        ToolSession.query.filter(ToolSession.expires_at < now).delete()
        JobAction.query.filter(JobAction.expires_at < now, (
            (JobAction.status != "executing") | (JobAction.expires_at < now - 600)
        )).delete()
        ConfigTransfer.query.filter(ConfigTransfer.expires_at < now).delete()
        db.session.commit()

    return app
