"""Request admission, verified grant routing and redacted MCP lifecycle events."""
import json
import logging
import re
import secrets
import time

from flask import Response, current_app, request
from sqlalchemy import update
from sqlalchemy.dialects.sqlite import insert
from werkzeug.exceptions import HTTPException

import job_tools
import mcp_server
import mcp_tools
from jenkins import JenkinsError
from models import ConfigTransfer, Connection, GrantRouting, JobAction, Token, db, digest


LOG = logging.getLogger('gateway.mcp')
LOG.setLevel(logging.INFO)
if not LOG.handlers:
    LOG.addHandler(logging.StreamHandler())
# HTTP pool debug logs can contain private job and approval URLs.
logging.getLogger('urllib3.connectionpool').disabled = True
# Authlib emits the entire token response at DEBUG on issue and refresh.
for name in ('authorization_code', 'refresh_token'):
    logging.getLogger('authlib.oauth2.rfc6749.grants.' + name).disabled = True


class Trace:
    def __init__(self):
        self.started = time.monotonic()
        self.operation = secrets.token_hex(16)
        self.grant = None
        self.version = None
        self.failure = None
        self.invalid_upstream_token = False

    def event(self, stage, side='gateway', *, category=None, status=None, framing=None, version=None, **counts):
        if category and category not in {'authorization', 'protocol', 'limit', 'timeout', 'upstream'}:
            category = 'internal'
        version = version or self.version
        fields = dict(operation=self.operation, stage=stage, side=side,
                      version=version if version in {'2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'} else None,
                      status=status if type(status) is int else None,
                      framing=framing if framing in {'json', 'sse', 'none'} else None,
                      latency_ms=round((time.monotonic() - self.started) * 1000, 2),
                      outcome='failure' if category else 'success')
        if self.grant:
            fields['grant'] = self.grant
        if category:
            fields['category'] = category
        for key in ('page', 'pages', 'unique', 'local', 'published'):
            if type(counts.get(key)) is int:
                fields[key] = counts[key]
        level = logging.DEBUG if stage == 'page' else logging.INFO
        if category:
            level = logging.ERROR if category == 'internal' else logging.WARNING
        LOG.log(level, json.dumps(fields, separators=(',', ':')))


def verified(key):
    # End the previous SQLite snapshot before rechecking a concurrent revocation.
    db.session.rollback()
    token = Token.query.filter_by(access_token=key).first()
    if not token or token.is_revoked() or token.is_expired() or 'mcp' not in (token.scope or '').split():
        return None
    grant = db.session.get(Connection, token.connection_id)
    if grant and grant.is_active() and grant.client_id == token.client_id:
        return grant
    return None


def grant_tag(grant):
    key = grant.id
    if not db.session.get(GrantRouting, key):
        db.session.execute(insert(GrantRouting).values(
            connection_id=key, tag=secrets.token_hex(16), expires_at=grant.expires_at
        ).on_conflict_do_nothing())
        db.session.commit()
    return db.session.get(GrantRouting, key).tag


def pin(key, names):
    # The first complete resolution wins, even across gunicorn workers.
    names = sorted(names)
    row = db.session.get(GrantRouting, key)
    if row.local_names is None:
        db.session.execute(update(GrantRouting).where(
            GrantRouting.connection_id == key, GrantRouting.local_names.is_(None)
        ).values(local_names=names))
        db.session.commit()
    if row.local_names != names:
        raise mcp_tools.Failure('protocol')


def protect_handles(arguments):
    # A plugin may legitimately use an argument named 'action'. Reject actual
    # gateway references even when nested or supplied under another name.
    candidates = set()
    for match in re.finditer(r'(?=([A-Za-z0-9_-]{32}))', json.dumps(arguments, ensure_ascii=False)):
        candidates.add(digest(match[1]))
        if len(candidates) > 512:
            raise mcp_tools.Failure('limit')
    if candidates and any(model.query.filter(model.id.in_(candidates)).first()
                          for model in (ConfigTransfer, JobAction)):
        raise mcp_tools.Failure('protocol')


def local_call(grant, token, name, arguments, trace):
    if 'action' in arguments:
        trace.event('approval_resume')
    try:
        result = job_tools.call_tool(grant, token, name, arguments)
    except JenkinsError as error:
        trace.event('job_rejected', category='upstream')
        return {'isError': True, 'content': [{'type': 'text', 'text': str(error)}]}
    if result.get('status') == 'approval_required':
        # No client capability proof carries over to a stateless call.
        trace.event('approval_browser')
    elif 'action' in arguments:
        trace.event('approval_result', category='upstream' if result.get('status') in {'failed', 'uncertain'} else None)
    return {'structuredContent': result, 'content': [{'type': 'text', 'text': json.dumps(result)}],
            'isError': result.get('status') in {'failed', 'uncertain'}}


def resolve(key, trace, name, arguments):
    grant = verified(key)
    if not grant:
        raise mcp_tools.Failure('authorization')
    token = current_app.extensions['cipher'].decrypt(grant.encrypted_token.encode()).decode()
    conversation = mcp_tools.Conversation(current_app.extensions['jenkins'], grant.username, token, trace)
    db.session.rollback()
    discovered = False
    try:
        with conversation:
            catalog = {tool['name']: tool for tool in conversation.catalog()}
            local = {tool['name']: tool for tool in job_tools.TOOLS if tool['name'] not in catalog}
            catalog.update(local)
            grant = verified(key)
            if not grant:
                raise mcp_tools.Failure('authorization')
            pin(grant.id, local)
            grant = verified(key)
            if not grant:
                raise mcp_tools.Failure('authorization')
            discovered = True
            trace.event('discovery', pages=conversation.pages, unique=conversation.unique,
                        local=len(local), published=len(catalog) if name is None else 0)
            if name is None:
                return list(catalog.values())
            if name not in catalog:
                raise mcp_tools.Failure('protocol')
            if name in local:
                trace.event('dispatch')
                return local_call(grant, token, name, arguments or {}, trace)
            protect_handles(arguments)
            trace.event('dispatch', 'jenkins')
            return conversation.call(name, arguments or {})
    except Exception as error:
        category = error.category if isinstance(error, mcp_tools.Failure) else 'internal'
        if not discovered:
            trace.event('discovery', category=category, pages=conversation.pages,
                        unique=conversation.unique, local=0, published=0)
        trace.invalid_upstream_token = isinstance(error, mcp_tools.Failure) and error.invalid_token
        trace.failure = category
        raise mcp_tools.Failure(category) from None


def handle(origin, challenge, revoke):
    trace = Trace()
    try:
        if (request.host_url.rstrip('/') != origin or request.headers.get('Origin', origin) != origin):
            trace.event('admission', 'client', status=403, category='protocol')
            return Response(status=403)
        scheme, _, value = request.headers.get('Authorization', '').partition(' ')
        key = digest(value.strip()) if scheme.lower() == 'bearer' and value.strip() else None
        grant = verified(key) if key else None
        if not grant:
            trace.event('admission', 'client', status=401, category='authorization')
            return challenge('invalid_token' if key else None)
        trace.grant = grant_tag(grant)
        db.session.rollback()
        trace.event('admission', 'client')
        if request.method != 'POST':
            response = Response(status=405, headers={'Allow': 'POST'})
        elif 'Mcp-Session-Id' in request.headers:
            response = Response(status=400)
        else:
            response = mcp_server.serve(trace, lambda name, arguments: resolve(key, trace, name, arguments))
            grant = verified(key)
            if trace.invalid_upstream_token and grant:
                revoke(grant)
                grant = None
            if not grant:
                trace.event('result', category='authorization', status=401)
                return challenge('invalid_token')
        trace.event('result', status=response.status_code, framing='json' if response.is_json else 'none',
                    category=trace.failure or ('protocol' if response.status_code >= 400 else None))
        return response
    except HTTPException as error:
        trace.event('result', status=error.code, category='limit' if error.code == 413 else 'protocol')
        return Response(status=error.code)
    except Exception:
        trace.event('result', status=500, category='internal')
        return Response(status=500)
