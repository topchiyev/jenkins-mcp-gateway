import base64
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jenkins import FOLDER_CLASS, MAX_JOB_CONFIG, Jenkins, JenkinsError, JobOutcomeUnknown, job_path


XML = b'<?xml version="1.0"?><flow-definition><unknown.plugin /></flow-definition>'
FORM = b'<form method="post" action="configSubmit" name="config">%s</form>'
CONTROLS = (
    b'<input type="hidden" name="core:apply" value="" />'
    b'<button type="button" class="jenkins-button apply-button" name="Apply">Apply</button>'
)
JOB = "team folder/build"
PATH = "/job/team%20folder/job/build"


@pytest.fixture
def upstream():
    seen = []
    job = dict(version="2.580.2", form=FORM % CONTROLS, after_form=None,
               class_name="org.jenkinsci.plugins.workflow.job.WorkflowJob", config=XML, status=200,
               destinations={}, post_status=302, location=None, posted=[])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            if self.path == PATH + "/api/json?tree=fullName":
                body = json.dumps({"_class": job["class_name"], "fullName": JOB}).encode()
                self.respond(body, "application/json")
            elif self.path == PATH + "/configure":
                self.respond(job["form"], "text/html;charset=UTF-8", job["status"])
            elif self.path == PATH + "/config.xml":
                if job["after_form"] is not None:
                    job["form"] = job["after_form"]
                self.respond(job["config"], "application/xml")
            elif self.path in job["destinations"]:
                name, clazz = job["destinations"][self.path]
                self.respond(json.dumps({"_class": clazz, "fullName": name}).encode(), "application/json")
            else:
                self.respond(b"", "text/plain", 404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            job["posted"].append((self.path, dict(self.headers), body))
            self.respond(b"", "text/plain", job["post_status"])

        def respond(self, body, content_type, status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if job["version"]:
                self.send_header("X-Jenkins", job["version"])
            if status == 302:
                self.send_header("Location", job["location"] or "/unexpected")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            jenkins = Jenkins(f"http://127.0.0.1:{server.server_port}", "https://jenkins.example.com")
            yield jenkins, seen, job
        finally:
            server.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize("parent", ["", "team folder/sub"])
def test_create_job(upstream, parent):
    jenkins, seen, job = upstream
    prefix = job_path(parent) if parent else ""
    if parent:
        job["destinations"][prefix + "/api/json?tree=fullName"] = (parent, FOLDER_CLASS)
    job["post_status"] = 200
    xml = b"<project><builders/></project>"
    jenkins.create_job("alice", "fixture", (parent + "/" if parent else "") + "my job", xml)
    (url, headers, body), = job["posted"]
    assert url == prefix + "/createItem?name=my+job"
    assert body == xml
    assert headers["Content-Type"] == "application/xml; charset=UTF-8"
    for request_headers in [headers, *(h for _, h in seen)]:
        assert request_headers["Authorization"] == "Basic " + base64.b64encode(b"alice:fixture").decode()


@pytest.mark.parametrize("target", ["../bad", "/bad", "x//y", "missing/child", JOB + "/child", JOB])
def test_create_rejects_bad_destination(upstream, target):
    jenkins, _, job = upstream
    job["destinations"]["/job/team%20folder/api/json?tree=fullName"] = ("team folder", FOLDER_CLASS)
    with pytest.raises(JenkinsError):
        jenkins.create_job("alice", "fixture", target, b"<project/>")
    assert not job["posted"]


@pytest.mark.parametrize("status, error", [(403, JenkinsError), (409, JenkinsError),
                                           (302, JobOutcomeUnknown), (500, JobOutcomeUnknown)])
def test_create_never_retries(upstream, status, error):
    jenkins, _, job = upstream
    job["post_status"] = status
    with pytest.raises(error) as failure:
        jenkins.create_job("alice", "fixture", "new", b"<project/>")
    assert type(failure.value) is error
    assert [url for url, _, _ in job["posted"]] == ["/createItem?name=new"]


def test_full_config_requires_configure_and_preserves_native_xml(upstream):
    jenkins, seen, _ = upstream
    assert jenkins.read_full_job_config("alice", "fixture-api-token", JOB) == XML
    assert [path for path, _ in seen] == [
        PATH + "/api/json?tree=fullName", PATH + "/configure",
        PATH + "/config.xml", PATH + "/configure",
    ]
    for _, headers in seen:
        assert headers["Authorization"] == "Basic " + base64.b64encode(b"alice:fixture-api-token").decode()
        assert "Cookie" not in headers


@pytest.mark.parametrize("settings", [
    {"form": FORM % b""},  # Extended Read: config.xml would still return 200.
    {"form": (FORM % CONTROLS) * 2},
    {"form": b"<!--" + (FORM % CONTROLS) + b"-->"},
    {"form": FORM % CONTROLS.replace(b'name="Apply"', b'name="Apply" disabled')},
    {"version": "2.999.0"}, {"version": None},
    {"status": 302}, {"status": 403},
    {"class_name": "com.cloudbees.hudson.plugins.folder.Folder"},
])
def test_unverified_permission_denies_full_config(upstream, settings):
    jenkins, seen, job = upstream
    job.update(settings)
    with pytest.raises(JenkinsError):
        jenkins.read_full_job_config("alice", "fixture-api-token", JOB)
    assert all(not path.endswith("/config.xml") for path, _ in seen)
    assert all(path != "/unexpected" for path, _ in seen)


def test_config_is_discarded_when_permission_changes(upstream):
    jenkins, seen, job = upstream
    job.update(after_form=FORM % b"", config=b"<flow-definition>redacted</flow-definition>")
    with pytest.raises(JenkinsError, match="Cannot verify Job/Configure"):
        jenkins.read_full_job_config("alice", "fixture-api-token", JOB)
    assert seen[-1][0] == PATH + "/configure"


@pytest.mark.parametrize("xml", [b"", b"<flow-definition><token>********</token></flow-definition>"])
def test_ambiguous_xml_is_not_returned_even_with_configure_access(upstream, xml):
    jenkins, _, job = upstream
    job["config"] = xml
    with pytest.raises(JenkinsError, match="Cannot verify that Jenkins returned the full job config"):
        jenkins.read_full_job_config("alice", "fixture-api-token", JOB)


def test_full_config_read_is_bounded(upstream):
    jenkins, _, job = upstream
    job["config"] = b"x" * (MAX_JOB_CONFIG + 1)
    with pytest.raises(JenkinsError, match="size limit"):
        jenkins.read_full_job_config("alice", "fixture-api-token", JOB)


@pytest.mark.parametrize("name", ["", "team//job", "/job", "../job", "team/..", "team/%2e%2e", "a\\b", "a\nb", "job "])
def test_job_path_rejects_ambiguous_paths(name):
    with pytest.raises(JenkinsError, match="exact job path"):
        job_path(name)


@pytest.mark.parametrize("tool,endpoint,destination,params,target", [
    ("enableJob", "enable", None, {}, "."),
    ("disableJob", "disable", None, {}, "."),
    ("renameJob", "confirmRename", "team folder/renamed", {"newName": ["renamed"]}, "../renamed"),
    ("moveJob", "move/move", "destination/build", {"destination": ["/destination"]}, "/job/destination/job/build/"),
    ("moveJob", "move/move", "build", {"destination": ["/"]}, "/job/build/"),
    ("deleteJob", "doDelete", None, {}, "/job/team%20folder/"),
])
def test_native_mutations_use_exact_job_and_delegated_auth(upstream, tool, endpoint, destination, params, target):
    jenkins, _, job = upstream
    job["destinations"]["/job/destination/api/json?tree=fullName"] = ("destination", FOLDER_CLASS)
    job["location"] = target
    jenkins.change_job("alice", "fixture-api-token", tool, JOB, destination)
    [(url, headers, body)] = job["posted"]
    assert urlsplit(url).path == PATH + "/" + endpoint
    assert parse_qs(urlsplit(url).query) == params
    assert headers["Authorization"] == "Basic " + base64.b64encode(b"alice:fixture-api-token").decode()
    assert body == b""


def test_native_job_config_post_preserves_xml_document(upstream):
    jenkins, _, job = upstream
    job["post_status"] = 200
    jenkins.replace_job_config("alice", "fixture-api-token", JOB, XML)
    [(url, headers, body)] = job["posted"]
    assert url == PATH + "/config.xml"
    assert headers["Content-Type"] == "application/xml; charset=UTF-8"
    assert body == XML


@pytest.mark.parametrize("status,location,error,match", [
    (403, None, JenkinsError, "denied permission"),
    (404, None, JenkinsError, "not available"),
    (302, "https://wrong.invalid/job/team%20folder/job/build", JobOutcomeUnknown, "did not confirm"),
    (302, "/login", JobOutcomeUnknown, "did not confirm"),
    (500, None, JobOutcomeUnknown, "did not confirm"),
])
def test_failed_native_mutation_is_never_followed_or_retried(upstream, status, location, error, match):
    jenkins, seen, job = upstream
    job.update(post_status=status, location=location)
    with pytest.raises(error, match=match):
        jenkins.change_job("alice", "fixture-api-token", "enableJob", JOB)
    assert len(job["posted"]) == 1
    assert [path for path, _ in seen] == [PATH + "/api/json?tree=fullName"]


def test_native_destination_collision_rejected_before_mutation(upstream):
    jenkins, _, job = upstream
    job["destinations"]["/job/team%20folder/job/renamed/api/json?tree=fullName"] = (
        "team folder/renamed", "hudson.model.FreeStyleProject",
    )
    with pytest.raises(JenkinsError, match="already exists"):
        jenkins.change_job("alice", "fixture-api-token", "renameJob", JOB, "team folder/renamed")
    assert not job["posted"]
