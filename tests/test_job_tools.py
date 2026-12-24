import base64
import hashlib
import json
import re
from urllib.parse import urlsplit

import pytest

from test_gateway import ORIGIN, FakeJenkins, UpstreamResponse, call, connect, environment, mcp
from gateway import create_app
from jenkins import JenkinsError, JobOutcomeUnknown
from job_tools import CHUNK_BYTES, CREATE
from models import ConfigTransfer, Connection, JobAction, ToolSession, db

JOB = "folder/sample"
SESSION = "fixture-jobs-session"
NATIVE_XML = b"<flow-definition><definition><unknown.plugin>" + b"x" * (CHUNK_BYTES + 301) + b"</unknown.plugin></definition></flow-definition>"


class JobResponse(UpstreamResponse):
    def __init__(self, message, headers, stream=False):
        super().__init__(headers=headers)
        self.message = message
        self.stream = stream

    def iter_content(self, chunk_size):
        data = json.dumps(self.message).encode()
        if self.stream:
            middle = data.index(b",", data.index(b'"id"')) + 1
            yield b": heartbeat\r\ndata: " + data[:middle] + b"\r\n"
            yield b"data: " + data[middle:] + b"\r\n\r\n"
            raise AssertionError("gateway read past the SSE catalog response")
        else:
            yield data


class FakeJobs(FakeJenkins):
    def __init__(self):
        super().__init__()
        self.session_id = SESSION
        self.xml = NATIVE_XML
        self.edits = []
        self.catalog = {None: ([{"name": "getJobs"}], None)}
        self.responses = []
        self.sse = False
        self.has_configure = True
        self.uncertain = False
        self.collisions = set()
        self.folders = {"target"}

    def proxy(self, username, token, method, headers, body):
        self.forwarded.append((username, token, method, headers, body))
        msg = json.loads(body) if body else {}
        params = msg.get("params", {})
        if msg.get("method") == "tools/list":
            tools, cursor = self.catalog[params.get("cursor")]
            result = {"tools": tools}
            if cursor:
                result["nextCursor"] = cursor
        else:
            result = {"upstream": True}
        stream = self.sse and msg.get("method") == "tools/list"
        headers = {"Content-Type": "text/event-stream" if stream else "application/json",
                   "Mcp-Session-Id": self.session_id}
        response = JobResponse({"jsonrpc": "2.0", "id": msg.get("id"), "result": result}, headers, stream)
        self.responses.append(response)
        return response

    def verify_full_job_config_access(self, username, token, job):
        if not self.has_configure or username != "alice" or job != JOB:
            raise JenkinsError("Cannot verify Job/Configure for this job.")

    def read_full_job_config(self, username, token, job):
        self.verify_full_job_config_access(username, token, job)
        return self.xml

    def check_job_action(self, username, token, name, job, destination):
        if job != JOB:
            raise JenkinsError("Unsupported Jenkins item type.")
        if destination in self.collisions:
            raise JenkinsError("Destination already exists.")
        if name == "moveJob" and destination.rpartition("/")[0] not in self.folders | {""}:
            raise JenkinsError("Destination folder does not exist.")

    def check_destination(self, username, token, job):
        if job in self.collisions:
            raise JenkinsError("Destination already exists.")

    def create_job(self, username, token, job, xml):
        self.check_destination(username, token, job)
        self.edits.append((username, token, CREATE, job, xml))
        if self.uncertain:
            raise JobOutcomeUnknown("Check Jenkins before retrying.")

    def change_job(self, username, token, name, job, destination):
        self.check_job_action(username, token, name, job, destination)
        self.edits.append((username, token, name, job, destination))
        if self.uncertain:
            raise JobOutcomeUnknown("Check Jenkins before retrying.")

    def replace_job_config(self, username, token, job, xml):
        self.verify_full_job_config_access(username, token, job)
        self.edits.append((username, token, "setJobConfig", job, xml))
        if self.uncertain:
            raise JobOutcomeUnknown("Check Jenkins before retrying.")
        self.xml = xml


def rpc(client, token, method, params=None, session_id=SESSION):
    body = {"jsonrpc": "2.0", "method": method, "id": 1}
    if params is not None:
        body["params"] = params
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": "2025-11-25"}
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    return call(client, "post", "/mcp-oauth/mcp", json=body, headers=headers)


def run_tool(client, token, name, args, session_id=SESSION):
    return rpc(client, token, "tools/call", {"name": name, "arguments": args}, session_id).json


def data(client, token, name, args, session_id=SESSION):
    response = run_tool(client, token, name, args, session_id)
    return response["result"]["structuredContent"]


def assert_tool_error(client, token, name, args, fragment, session_id=SESSION):
    result = run_tool(client, token, name, args, session_id)["result"]
    assert result["isError"]
    assert fragment in result["content"][0]["text"]


def linked(client, jenkins, *, elicitation=False, session_id=SESSION):
    _, tokens = connect(client)
    jenkins.session_id = session_id
    token = tokens["access_token"]
    caps = {"elicitation": {"url": {}}} if elicitation else {}
    assert rpc(client, token, "initialize", {"capabilities": caps}, session_id=None).status_code == 200
    assert rpc(client, token, "tools/list", session_id=session_id).status_code == 200
    return token


@pytest.fixture
def linked_jobs(environment):
    app, client, _, _ = environment
    jenkins = FakeJobs()
    app.extensions["jenkins"] = jenkins
    return app, client, jenkins, linked(client, jenkins)


def approval(client, pending, *, decision="approve", confirm=None, csrf=None):
    path = urlsplit(pending["approvalUrl"]).path
    page = call(client, "get", path)
    assert page.status_code == 200
    nonce = re.search(r'name="csrf" value="([^"]+)"', page.get_data(as_text=True))[1]
    result = call(client, "post", path, data={"csrf": csrf or nonce, "decision": decision,
                                               "confirm_path": confirm or ""})
    return page, result


def setup_upload(client, token, xml):
    original = data(client, token, "getJobConfig", {"job": JOB})
    new = data(client, token, "setJobConfig", {"baseTransfer": original["transfer"], "size": len(xml),
                                              "sha256": hashlib.sha256(xml).hexdigest()})
    return original, new["transfer"]


def upload(client, token, handle, xml, tool="setJobConfig"):
    for offset in range(0, len(xml), CHUNK_BYTES):
        result = data(client, token, tool, {"transfer": handle, "offset": offset,
                     "dataBase64": base64.b64encode(xml[offset:offset + CHUNK_BYTES]).decode()})
    assert result["complete"]


@pytest.mark.parametrize("sse", [False, True])
def test_paginated_discovery_preserves_upstream_collision_and_session(linked_jobs, sse):
    _, client, jenkins, token = linked_jobs
    jenkins.catalog = {None: ([{"name": "getJobs"}], "two"),
                       "two": ([{"name": "enableJob", "description": "upstream"}], None)}
    jenkins.sse = sse
    response = rpc(client, token, "tools/list")
    assert response.headers["Mcp-Session-Id"] == SESSION
    if sse:
        assert response.mimetype == "text/event-stream"
        message = json.loads(response.get_data().split(b"data: ", 1)[1])
    else:
        message = response.json
    result = message["result"]
    assert "nextCursor" not in result
    names = [t["name"] for t in result["tools"]]
    assert len(names) == len(set(names)) == 9
    assert {"getJobs", "setJobConfig", "deleteJob"} <= set(names)
    assert all(page.closed for page in jenkins.responses[-2:])
    assert json.loads(jenkins.forwarded[-1][-1])["params"]["cursor"] == "two"
    assert run_tool(client, token, "enableJob", {"job": JOB})["result"]["upstream"]
    assert run_tool(client, token, "getJobs", {})["result"]["upstream"]
    assert not jenkins.edits
    assert rpc(client, "not-an-oauth-token", "tools/list").status_code == 401
    _, other = connect(client)
    assert rpc(client, other["access_token"], "tools/list").status_code == 403


def test_unmergeable_catalog_leaves_native_pages_available(linked_jobs):
    _, client, jenkins, token = linked_jobs
    jenkins.catalog = {None: ([{"name": "getJobs"}], "loop"),
                       "loop": ([{"name": "getBuild"}], "loop")}
    first = rpc(client, token, "tools/list").json["result"]
    assert first == {"tools": [{"name": "getJobs"}], "nextCursor": "loop"}
    second = rpc(client, token, "tools/list", {"cursor": "loop"}).json["result"]
    assert second["tools"] == [{"name": "getBuild"}]
    assert run_tool(client, token, "enableJob", {"job": JOB})["result"]["upstream"]
    assert not jenkins.edits


def test_empty_creation_with_elicitation(environment):
    app, client, _, _ = environment
    jenkins = FakeJobs()
    jenkins.catalog = {None: ([{"name": "createPipeline"}], None)}
    app.extensions["jenkins"] = jenkins
    token = linked(client, jenkins, elicitation=True)
    tools = rpc(client, token, "tools/list").json["result"]["tools"]
    assert {CREATE, "createPipeline"} <= {tool["name"] for tool in tools}
    assert run_tool(client, token, "createPipeline", {})["result"]["upstream"]
    prompt = run_tool(client, token, CREATE, {"job": "new"})["error"]["data"]["elicitations"][0]
    assert prompt["mode"] == "url"
    page, response = approval(client, {"approvalUrl": prompt["url"]})
    assert b"no build steps or triggers" in page.data and response.status_code == 200
    assert not jenkins.edits
    result = data(client, token, CREATE, {"action": prompt["elicitationId"]})
    assert result == {"status": "succeeded", "job": "new"}
    assert jenkins.edits == [("alice", "fixture-upstream-token-1", CREATE, "new", b"<project/>")]


def test_configured_creation_with_browser_approval(linked_jobs, caplog):
    _, client, jenkins, token = linked_jobs
    xml = (b'<?xml version="1.0" encoding="UTF-8"?><project><builders><unknown.plugin>'
           + b"x" * CHUNK_BYTES + b"sensitive-value</unknown.plugin></builders></project>")
    handle = start_creation(client, token, xml)
    upload(client, token, handle, xml, CREATE)
    pending = data(client, token, CREATE, {"transfer": handle})
    action = {"action": pending["action"]}
    assert data(client, token, CREATE, action)["status"] == "pending"
    page, response = approval(client, pending)
    assert response.status_code == 200 and not jenkins.edits
    for value in ("builders", "target/new", "triggers", hashlib.sha256(xml).hexdigest()):
        assert value in page.get_data(as_text=True)
    result = data(client, token, CREATE, action)
    assert result == {"status": "succeeded", "job": "target/new"}
    assert data(client, token, CREATE, action) == result
    assert jenkins.edits == [("alice", "fixture-upstream-token-1", CREATE, "target/new", xml)]
    for output in (str(pending), str(result), page.get_data(as_text=True), caplog.text):
        assert "sensitive-value" not in output and "unknown.plugin" not in output


def start_creation(client, token, xml):
    return data(client, token, CREATE, {"job": "target/new", "size": len(xml),
                                      "sha256": hashlib.sha256(xml).hexdigest()})["transfer"]


@pytest.mark.parametrize("xml", [
    b"<project>", b"<flow-definition/>", b"<project class='other'/>", b"<project xmlns='other'/>",
    b"<!DOCTYPE project><project/>", b"<project><secret>********</secret></project>",
    b'<?xml version="1.0" encoding="ISO-8859-1"?><project/>',
])
def test_creation_requires_freestyle_xml(linked_jobs, xml):
    _, client, jenkins, token = linked_jobs
    handle = start_creation(client, token, xml)
    assert_tool_error(client, token, CREATE, {"transfer": handle, "offset": 0,
                      "dataBase64": base64.b64encode(xml).decode()}, "")
    assert_tool_error(client, token, CREATE, {"transfer": handle}, "entire")
    assert not jenkins.edits


def test_creation_transfer_limits_and_isolation(linked_jobs):
    app, client, jenkins, token = linked_jobs
    xml = b"<project/>"
    for size in (0, True, 2 * 1024 * 1024 + 1):
        assert_tool_error(client, token, CREATE, {"job": "new", "size": size, "sha256": "0"*64}, "size")
    handle = start_creation(client, token, xml)
    for payload, reason in [(b"x" * len(xml), "checksum"), (b"x" * (CHUNK_BYTES + 1), "size")]:
        assert_tool_error(client, token, CREATE, {"transfer": handle, "offset": 0,
                          "dataBase64": base64.b64encode(payload).decode()}, reason)
    upload(client, token, handle, xml, CREATE)
    _, replacement = setup_upload(client, token, xml)
    assert_tool_error(client, token, CREATE, {"transfer": replacement}, "not found")
    assert_tool_error(client, token, "setJobConfig", {"transfer": handle}, "not found")
    second = linked(client, jenkins, session_id="other-session")
    assert_tool_error(client, second, CREATE, {"transfer": handle}, "not found", "other-session")
    with app.app_context():
        transfer = ConfigTransfer.query.filter_by(kind="create").one()
        assert xml not in transfer.payload
        transfer.expires_at = 0
        db.session.commit()
    assert_tool_error(client, token, CREATE, {"transfer": handle}, "expired")
    assert not jenkins.edits


def test_large_config_round_trip_and_one_time_approval(linked_jobs, caplog):
    app, client, jenkins, token = linked_jobs
    xml = NATIVE_XML.replace(b"<definition>", b"<definition><sensitive>fixture-not-for-approval-page</sensitive>")
    original, handle = setup_upload(client, token, xml)
    chunk = data(client, token, "getJobConfig", {"transfer": original["transfer"], "offset": original["nextOffset"]})
    assert base64.b64decode(original["dataBase64"]) + base64.b64decode(chunk["dataBase64"]) == NATIVE_XML
    upload(client, token, handle, xml)
    assert not jenkins.edits
    with app.app_context():
        assert all(b"unknown.plugin" not in row.payload for row in ConfigTransfer.query.all())
    pending = data(client, token, "setJobConfig", {"transfer": handle})
    action = {"action": pending["action"]}
    assert data(client, token, "setJobConfig", action)["status"] == "pending"
    page, response = approval(client, pending)
    assert response.status_code == 200
    assert b"definition" in page.data and b"fixture-not-for-approval-page" not in page.data
    assert not jenkins.edits
    completed = data(client, token, "setJobConfig", action)
    assert completed["status"] == "succeeded"
    assert data(client, token, "setJobConfig", action) == completed
    assert jenkins.edits == [("alice", "fixture-upstream-token-1", "setJobConfig", JOB, xml)]
    backup = data(client, token, "getJobConfig", {"transfer": completed["backupTransfer"], "offset": 0})
    assert base64.b64decode(backup["dataBase64"]) == NATIVE_XML[:CHUNK_BYTES]
    assert "fixture-not-for-approval-page" not in caplog.text


@pytest.mark.parametrize("xml", [b"<incomplete>", b"<!DOCTYPE foo><foo/>", b"<foo>&#42;*******</foo>"])
def test_reject_invalid_xml(linked_jobs, xml):
    _, client, jenkins, token = linked_jobs
    _, handle = setup_upload(client, token, xml)
    assert_tool_error(client, token, "setJobConfig", {"transfer": handle, "offset": 0,
                      "dataBase64": base64.b64encode(xml).decode()}, "unredacted UTF-8 XML")
    assert_tool_error(client, token, "setJobConfig", {"transfer": handle}, "entire replacement")
    assert not jenkins.edits


def test_config_permission_transfer_integrity_and_isolation(linked_jobs):
    app, client, jenkins, token = linked_jobs
    xml = b"<flow-definition/>"
    original, handle = setup_upload(client, token, xml)
    assert_tool_error(client, token, "setJobConfig", {"transfer": handle, "offset": 0,
                      "dataBase64": base64.b64encode(xml.replace(b"flow", b"fake")).decode()}, "checksum")
    second = linked(client, jenkins, session_id="other-session")
    assert_tool_error(client, second, "getJobConfig", {"transfer": original["transfer"], "offset": 0},
                      "not found", "other-session")
    assert_tool_error(client, second, "setJobConfig", {"transfer": handle}, "not found", "other-session")
    jenkins.has_configure = False
    assert_tool_error(client, token, "getJobConfig", {"transfer": original["transfer"], "offset": 0}, "Job/Configure")
    assert_tool_error(client, token, "getJobConfig", {"job": JOB}, "Job/Configure")
    jenkins.has_configure = True
    with app.app_context():
        ConfigTransfer.query.update({"expires_at": 1})
        db.session.commit()
    assert_tool_error(client, token, "setJobConfig", {"transfer": handle}, "expired")
    assert not jenkins.edits


def test_config_revision_change_and_uncertain_outcome(linked_jobs):
    _, client, jenkins, token = linked_jobs
    xml = b"<flow-definition><definition>changed</definition></flow-definition>"
    _, handle = setup_upload(client, token, xml)
    upload(client, token, handle, xml)
    pending = data(client, token, "setJobConfig", {"transfer": handle})
    assert approval(client, pending)[1].status_code == 200
    jenkins.xml = b"<flow-definition/>"
    result = data(client, token, "setJobConfig", {"action": pending["action"]})
    assert result["status"] == "failed" and "changed after review" in result["message"]
    assert not jenkins.edits
    jenkins.xml = NATIVE_XML
    pending = data(client, token, "setJobConfig", {"transfer": handle})
    assert approval(client, pending)[1].status_code == 200
    jenkins.uncertain = True
    for _ in range(2):
        assert data(client, token, "setJobConfig", {"action": pending["action"]})["status"] == "uncertain"
    assert len(jenkins.edits) == 1


@pytest.mark.parametrize("name,args,destination", [
    ("enableJob", {}, None), ("disableJob", {}, None),
    ("renameJob", {"newName": "new"}, "folder/new"),
    ("moveJob", {"folder": "target"}, "target/sample"),
    ("moveJob", {"folder": ""}, "sample"),
    ("deleteJob", {}, None),
])
def test_only_approved_individual_job_action_runs(linked_jobs, name, args, destination):
    _, client, jenkins, token = linked_jobs
    pending = data(client, token, name, {"job": JOB, **args})
    path = urlsplit(pending["approvalUrl"]).path
    assert call(client, "post", path, data={"decision": "approve"}).status_code == 400
    assert data(client, token, name, {"action": pending["action"]})["status"] == "pending"
    if name == "deleteJob":
        page, rejected = approval(client, pending, confirm="sample")
        assert b"Build history and artifacts" in page.data
        assert rejected.status_code == 400
        assert not jenkins.edits
    assert approval(client, pending, confirm=JOB)[1].status_code == 200
    assert call(client, "get", path).status_code == 404
    assert not jenkins.edits  # Browser approval does not perform the action.
    result = data(client, token, name, {"action": pending["action"]})
    assert result == {"status": "succeeded", "job": destination or JOB}
    assert data(client, token, name, {"action": pending["action"]}) == result
    assert jenkins.edits == [("alice", "fixture-upstream-token-1", name, JOB, destination)]


def test_approval_cannot_be_forged_retargeted_or_used_by_other_user(linked_jobs):
    _, client, jenkins, token = linked_jobs
    pending = data(client, token, "disableJob", {"job": JOB})
    path = urlsplit(pending["approvalUrl"]).path
    jenkins.username = "bob"
    assert call(client, "get", path).status_code == 403
    jenkins.username = "alice"
    assert approval(client, pending, csrf="invented")[1].status_code == 400
    assert_tool_error(client, token, "disableJob", {"action": pending["action"], "job": "elsewhere"}, "exact job path")
    assert_tool_error(client, token, "deleteJob", {"action": pending["action"]}, "not found")
    assert approval(client, pending, decision="deny")[1].status_code == 200
    assert data(client, token, "disableJob", {"action": pending["action"]})["status"] == "denied"
    assert not jenkins.edits


def test_reject_folders_rename_collisions_and_missing_move_destination(linked_jobs):
    _, client, jenkins, token = linked_jobs
    jenkins.collisions.add("folder/taken")
    assert_tool_error(client, token, "renameJob", {"job": JOB, "newName": "taken"}, "already exists")
    assert_tool_error(client, token, "renameJob", {"job": JOB, "newName": "other/name"}, "one job name")
    assert_tool_error(client, token, "moveJob", {"job": JOB, "folder": "missing"}, "does not exist")
    assert_tool_error(client, token, "deleteJob", {"job": "folder"}, "Unsupported Jenkins item type")
    assert not jenkins.edits


def test_url_elicitation_and_expired_approval(environment):
    app, client, _, _ = environment
    jenkins = FakeJobs()
    app.extensions["jenkins"] = jenkins
    token = linked(client, jenkins, elicitation=True)
    reply = run_tool(client, token, "disableJob", {"job": JOB})
    assert reply["error"]["code"] == -32042
    elicitation = reply["error"]["data"]["elicitations"][0]
    assert elicitation["mode"] == "url" and elicitation["url"].startswith(ORIGIN + "/mcp-oauth/job-approval/")
    assert elicitation["elicitationId"] == reply["error"]["data"]["action"]
    with app.app_context():
        JobAction.query.update({"expires_at": 1})
        db.session.commit()
    assert call(client, "get", urlsplit(elicitation["url"]).path).status_code == 404
    assert_tool_error(client, token, "disableJob", {"action": elicitation["elicitationId"]}, "expired")
    assert not jenkins.edits


@pytest.mark.parametrize("event", ["deny", "expired", "collision", "tamper", "uncertain"])
def test_creation_approval_races_and_replay(linked_jobs, event):
    app, client, jenkins, token = linked_jobs
    pending = data(client, token, CREATE, {"job": "new"})
    action = {"action": pending["action"]}
    decision = "deny" if event == "deny" else "approve"
    assert approval(client, pending, decision=decision)[1].status_code == 200
    assert_tool_error(client, token, CREATE, {**action, "job": "other"}, "job alone")
    assert_tool_error(client, token, "disableJob", action, "not found")
    other = linked(client, jenkins, session_id="second")
    assert_tool_error(client, other, CREATE, action, "not found", "second")
    if event == "expired":
        with app.app_context():
            JobAction.query.update({"expires_at": 1})
            db.session.commit()
        assert_tool_error(client, token, CREATE, action, "expired")
        assert not jenkins.edits
        return
    if event == "collision":
        jenkins.collisions.add("new")
    if event == "tamper":
        with app.app_context():
            ConfigTransfer.query.one().payload = b"corrupted"
            db.session.commit()
    jenkins.uncertain = event == "uncertain"
    result = data(client, token, CREATE, action)
    assert result["status"] == {"deny": "denied", "uncertain": "uncertain"}.get(event, "failed")
    assert data(client, token, CREATE, action) == result
    assert len(jenkins.edits) == (1 if event == "uncertain" else 0)


@pytest.mark.parametrize("tool", ["disableJob", CREATE])
def test_approved_action_cannot_run_after_grant_revocation(linked_jobs, tool):
    app, client, jenkins, token = linked_jobs
    pending = data(client, token, tool, {"job": JOB})
    assert approval(client, pending)[1].status_code == 200
    with app.app_context():
        Connection.query.update({"revoked": True})
        db.session.commit()
    result = rpc(client, token, "tools/call", {"name": tool, "arguments": {"action": pending["action"]}})
    assert result.status_code == 401
    assert not jenkins.edits


def test_same_job_waits_while_another_action_executes(linked_jobs):
    app, client, jenkins, token = linked_jobs
    first = data(client, token, "enableJob", {"job": JOB})
    second = data(client, token, "disableJob", {"job": JOB})
    assert approval(client, first)[1].status_code == 200
    assert approval(client, second)[1].status_code == 200
    with app.app_context():
        JobAction.query.filter_by(tool="enableJob").update({"status": "executing"})
        db.session.commit()
    assert data(client, token, "disableJob", {"action": second["action"]})["status"] == "busy"
    assert not jenkins.edits
    with app.app_context():
        JobAction.query.filter_by(tool="enableJob").update({"status": "succeeded"})
        db.session.commit()
    assert data(client, token, "disableJob", {"action": second["action"]})["status"] == "succeeded"
    assert len(jenkins.edits) == 1


def test_existing_grant_and_session_survive_job_tool_schema_upgrade(environment):
    old_app, client, upstream, settings = environment
    _, tokens = connect(client)
    token = tokens["access_token"]
    assert mcp(client, token).status_code == 200
    with old_app.app_context():
        for model in (ToolSession, ConfigTransfer, JobAction):
            model.__table__.drop(db.engine)
        db.session.remove()
        db.engine.dispose()
    new_app = create_app(settings)
    new_app.extensions["jenkins"] = upstream
    listed = mcp(new_app.test_client(), token, **{"Mcp-Session-Id": "upstream-session"})
    assert listed.status_code == 200
    assert "deleteJob" in {tool["name"] for tool in listed.json["result"]["tools"]}
    assert upstream.forwarded[-1][:2] == ("alice", "fixture-upstream-token-1")
    assert len(upstream.created) == 1
    with new_app.app_context():
        db.session.remove()
        db.engine.dispose()
