"""Offline MCP races and diagnostic contracts, using the OAuth integration fixture."""
import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import requests

from test_gateway import GET_JOBS, PRIVATE_VERSION, call, connect, environment, rpc
from jenkins import Jenkins
from mcp_gateway import Trace
from mcp_tools import Conversation
from models import Connection


@pytest.fixture
def diagnostics(caplog):
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger="gateway.mcp")
    return caplog


def events(log):
    result = []
    for record in log.records:
        if record.name != "gateway.mcp":
            continue
        event = json.loads(record.getMessage())
        assert event["operation"] and event["stage"]
        assert event["side"] in {"gateway", "client", "jenkins"}
        assert event["latency_ms"] >= 0
        assert {"version", "status", "framing"} <= event.keys()
        if event["outcome"] == "success":
            assert record.levelno == (logging.DEBUG if event["stage"] == "page" else logging.INFO)
        else:
            assert event["outcome"] == "failure"
            assert record.levelno == (logging.ERROR if event["category"] == "internal" else logging.WARNING)
        result.append(event)
    assert result
    return result


def one(records, stage):
    match, = [event for event in records if event["stage"] == stage]
    return match


def assert_private(log, upstream, *seeds):
    # Include other libraries, exception tracebacks and arguments, not just Trace events.
    output = log.text + repr([vars(record) for record in log.records])
    for seed in (*seeds, *upstream.sessions, upstream.username, "fixture-upstream-token-", "fixture-uuid-"):
        assert seed not in output


def test_pending_list_revoked_before_delayed_cleanup_and_reconnect(environment, monkeypatch, diagnostics):
    app, client, upstream, _ = environment
    registration, tokens = connect(client)
    token = tokens["access_token"]
    pending, resume, cleaning, finish = (Event() for _ in range(4))
    proxy = upstream.proxy

    def pause(user, secret, method, headers, body):
        response = proxy(user, secret, method, headers, body)
        if upstream.methods[-1] == "tools/list":
            pending.set()
            assert resume.wait(10)
        elif method == "DELETE":
            cleaning.set()
            assert finish.wait(10)
        return response

    monkeypatch.setattr(upstream, "proxy", pause)
    diagnostics.clear()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(rpc, app.test_client(), token, "tools/list", request_id="old-request-canary")
        try:
            assert pending.wait(10)
            revoked = call(client, "post", "/mcp-oauth/revoke", data={
                "client_id": registration["client_id"], "token": tokens["refresh_token"]})
            assert revoked.status_code == 200 and upstream.revoked
            resume.set()
            assert cleaning.wait(10)
            assert not future.done()
            _, fresh = connect(client)
            assert rpc(client, fresh["access_token"], "ping").status_code == 200
        finally:
            resume.set()
            finish.set()
        response = future.result(timeout=10)
    assert response.status_code == 401 and b"getJobs" not in response.data
    assert rpc(client, token, "tools/list").status_code == 401
    assert upstream.methods == ["initialize", "notifications/initialized", "tools/list", "DELETE"]
    assert upstream.forwarded[-1][3]["Mcp-Session-Id"] == upstream.sessions[0]
    assert upstream.forwarded[-1][:2] == upstream.forwarded[0][:2]
    assert all(r.closed for r in upstream.responses)
    assert upstream.sessions[0] not in str(response.headers)

    records = events(diagnostics)
    old, new, denied = [e for e in records if e["stage"] == "admission"]
    assert len({old["operation"], new["operation"], denied["operation"]}) == 3
    assert old["grant"] != new["grant"] and "grant" not in denied
    assert denied["category"] == "authorization"
    previous = [e for e in records if e["operation"] == old["operation"]]
    assert all(e["grant"] == old["grant"] for e in previous)
    assert one(previous, "cleanup")["status"] == 204
    assert one(previous, "discovery")["published"] == 0
    assert one(previous, "result")["status"] == 401
    assert one(records, "ping")["grant"] == new["grant"]
    assert_private(diagnostics, upstream, token, fresh["access_token"], "old-request-canary")


def test_cancel_pending_stream_attempts_one_bounded_delete(environment, diagnostics, monkeypatch):
    _, _, upstream, _ = environment
    pending, cancel = Event(), Event()
    proxy = upstream.proxy
    transport = Jenkins("https://internal.invalid", "https://public.invalid")
    deletes = []

    def timeout(method, url, **kwargs):
        deletes.append((method, kwargs))
        raise requests.Timeout("cleanup-exception-canary")

    def read(chunk_size):
        pending.set()
        assert cancel.wait(10)
        raise asyncio.CancelledError("cancellation-canary")

    def interrupt(user, token, method, headers, body):
        if method == "DELETE":
            return transport.proxy(user, token, method, headers, body)
        response = proxy(user, token, method, headers, body)
        if upstream.methods[-1] == "tools/list":
            response.iter_content = read
        return response

    def discover():
        with Conversation(upstream, upstream.username, "api-canary", Trace()) as conversation:
            return conversation.catalog()

    monkeypatch.setattr(requests, "request", timeout)
    monkeypatch.setattr(upstream, "proxy", interrupt)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(discover)
        try:
            assert pending.wait(10)
        finally:
            cancel.set()
        with pytest.raises(asyncio.CancelledError):
            future.result(timeout=10)
    (method, options), = deletes
    assert method == "DELETE" and options["allow_redirects"] is False
    assert all(0 < bound <= 300 for bound in options["timeout"])
    assert options["headers"]["Mcp-Session-Id"] == upstream.sessions[0]
    assert all(r.closed for r in upstream.responses)
    assert one(events(diagnostics), "cleanup")["category"] == "timeout"
    assert_private(diagnostics, upstream, "api-canary", "cleanup-exception-canary", "cancellation-canary")


@pytest.mark.parametrize("failure", [None, "protocol", "timeout", "internal"])
def test_catalog_diagnostics(environment, diagnostics, monkeypatch, failure):
    app, client, upstream, _ = environment
    registration, tokens = connect(client)
    with app.app_context():
        connection_id = Connection.query.one().id
    cursor = "opaque-cursor-canary"
    tool = dict(GET_JOBS, name="privateToolCanary", description="payload-canary")
    upstream.catalog = {None: ([tool], cursor), cursor: ([tool, GET_JOBS], None)}
    upstream.sse_pages.add(cursor)
    proxy = upstream.proxy

    def second_page(user, token, method, headers, body):
        response = proxy(user, token, method, headers, body)
        if cursor.encode() in body:
            if failure == "protocol":
                response.message["id"] = "wrong-id-canary"
            elif failure:
                def broken(chunk_size):
                    error = requests.Timeout if failure == "timeout" else RuntimeError
                    raise error("exception-text-canary")
                response.iter_content = broken
        return response

    monkeypatch.setattr(upstream, "proxy", second_page)
    diagnostics.clear()
    token = tokens["access_token"]
    response = rpc(client, token, "tools/list", request_id="rpc-id-canary")
    records = events(diagnostics)
    admission = one(records, "admission")
    assert admission["side"] == "client"
    assert {e["operation"] for e in records} == {admission["operation"]}
    assert {e["grant"] for e in records} == {admission["grant"]}
    assert admission["grant"] != admission["operation"]
    first, last = [e for e in records if e["stage"] == "page"]
    assert [first["framing"], last["framing"]] == ["json", "sse"]
    for page in (first, last):
        assert page["side"] == "jenkins" and page["version"] == PRIVATE_VERSION
        assert page["status"] == 200
    summary = one(records, "discovery")
    assert summary["side"] == "gateway" and summary["pages"] == 2
    result = one(records, "result")
    assert result["version"] == "2025-11-25" and result["framing"] == "json"
    assert result["status"] == response.status_code == 200
    assert one(records, "cleanup")["status"] == 204
    assert all(r.closed for r in upstream.responses)
    if failure:
        assert "error" in response.json and "result" not in response.json
        assert summary["published"] == 0 and summary["unique"] == 1
        assert all(e["category"] == failure for e in (last, summary, result))
    else:
        assert summary["unique"] == 2 and summary["local"] > 0
        assert summary["published"] == len(response.json["result"]["tools"]) == summary["local"] + 2
        assert all(e["outcome"] == "success" for e in records)
        diagnostics_before_call = len(records)
        reply = rpc(client, token, "tools/call", {"name": tool["name"], "arguments": {"folder": "arg-canary"}})
        assert "result" in reply.json
        invocation = events(diagnostics)[diagnostics_before_call:]
        assert one(invocation, "dispatch")["side"] == "jenkins"
        assert {e["grant"] for e in invocation} == {admission["grant"]}
        assert one(invocation, "admission")["operation"] != admission["operation"]
    assert_private(diagnostics, upstream, token, registration["client_id"], connection_id, cursor,
                   "rpc-id-canary", "wrong-id-canary", "payload-canary", tool["name"], "arg-canary",
                   "fixture jobs", "exception-text-canary")
