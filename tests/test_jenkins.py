import base64
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jenkins import Jenkins, JenkinsError


@pytest.fixture
def upstream():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, data, status=200):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append((self.path, dict(self.headers), b""))
            if self.path == "/whoAmI/api/json":
                self.send_json({"authenticated": "JSESSIONID.fixture=valid" in self.headers.get("Cookie", ""), "name": "alice"})
            elif self.path == "/crumbIssuer/api/json":
                self.send_json({"crumbRequestField": "Jenkins-Crumb", "crumb": "fixture-crumb"})
            else:
                self.send_json({}, 404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append((self.path, dict(self.headers), body))
            if self.path.endswith("/generateNewToken"):
                if self.headers.get("Jenkins-Crumb") != "fixture-crumb" or self.headers.get("Cookie") != "JSESSIONID.fixture=valid":
                    self.send_json({}, 403)
                else:
                    self.send_json({"status": "ok", "data": {"tokenValue": "fixture-api-token", "tokenUuid": "fixture-uuid"}})
            elif self.path.endswith("/revoke"):
                self.send_json({"status": "ok"})
            else:
                self.send_json({"result": {"tools": []}})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Jenkins("http://127.0.0.1:" + str(server.server_port), "https://jenkins.example.com"), seen
    server.shutdown()
    thread.join(timeout=2)
    server.server_close()


def test_browser_session_and_crumb_use_only_jenkins_cookie(upstream):
    jenkins, seen = upstream
    with jenkins.browser_session("jenkins_mcp_consent=private; JSESSIONID.fixture=valid; other=secret") as browser:
        assert jenkins.identity(browser) == "alice"
        assert jenkins.create_token(browser, "alice", "ChatGPT MCP fixture") == ("fixture-api-token", "fixture-uuid")
    for _, headers, _ in seen:
        assert headers["Cookie"] == "JSESSIONID.fixture=valid"
        assert headers["Host"] == "jenkins.example.com"
    assert seen[-1][1]["Jenkins-Crumb"] == "fixture-crumb"


def test_basic_api_token_is_used_only_upstream(upstream):
    jenkins, seen = upstream
    response = jenkins.proxy("alice", "fixture-api-token", "POST", {"Accept": "application/json"}, b"{}")
    assert response.status_code == 200
    response.close()
    assert seen[-1][0] == "/mcp-server/mcp"
    assert seen[-1][1]["Authorization"] == "Basic " + base64.b64encode(b"alice:fixture-api-token").decode()
    assert jenkins.revoke_token("alice", "fixture-api-token", "fixture-uuid")
    assert seen[-1][0].endswith("/revoke")


def test_anonymous_jenkins_identity_does_not_authenticate(upstream):
    jenkins, _ = upstream
    with jenkins.browser_session("") as browser:
        assert jenkins.identity(browser) is None
