"""One private Jenkins MCP conversation per gateway operation."""
import json
import re
from contextlib import closing, contextmanager
from time import monotonic

import requests
from mcp import types
from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS

OFFER = "2025-06-18"
MAX_CATALOG_BYTES = 512 * 1024
MAX_CATALOG_PAGES = 16
MAX_CALL_BYTES = 16 * 1024 * 1024


class Failure(Exception):
    def __init__(self, category, *, invalid_token=False):
        self.invalid_token = invalid_token
        self.category = category
        super().__init__(category)


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise Failure("protocol")
    return value


def _decode(data):
    message = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise Failure("protocol")
    # Reject non-finite numbers and lone surrogates before crossing the bridge.
    json.dumps(message, allow_nan=False, ensure_ascii=False).encode()
    return message


def _read(response, framing, remaining, deadline):
    """Count framing and notifications too; an SSE connection need not reach EOF."""
    body = bytearray()
    event = []
    used = 0
    for chunk in response.iter_content(chunk_size=1 if framing == "sse" else 8192):
        if monotonic() > deadline:
            raise Failure("timeout")
        used += len(chunk)
        if used > remaining:
            raise Failure("limit")
        if framing == "json":
            body.extend(chunk)
            continue
        for byte in chunk:
            if byte != 10:
                body.append(byte)
                continue
            line = bytes(body).removesuffix(b"\r")
            body.clear()
            if line.startswith(b"data:"):
                event.append(line[5:].removeprefix(b" "))
            elif not line and event:
                data = b"\n".join(event)
                event.clear()
                if not data:
                    continue
                message = _decode(data)
                if ("id" not in message and "result" not in message and "error" not in message
                        and isinstance(message.get("method"), str)
                        and message["method"].startswith("notifications/")):
                    continue
                return message, used
    if framing == "json":
        return _decode(body), used
    raise Failure("protocol")


class Conversation:
    def __init__(self, upstream, username, api_token, trace):
        self._upstream = upstream
        self._username = username
        self._token = api_token
        self._trace = trace
        self._session = None
        self._version = None
        self._id = 0
        self.pages = self.unique = 0

    def __enter__(self):
        try:
            with self._exchange("initialize", "initialize", {
                "protocolVersion": OFFER, "capabilities": {},
                "clientInfo": {"name": "jenkins-mcp-gateway", "version": "1.0"},
            }) as (result, _):
                info = types.InitializeResult.model_validate(result, strict=True)
                if info.protocolVersion not in SUPPORTED_PROTOCOL_VERSIONS:
                    raise Failure("protocol")
                self._version = info.protocolVersion
                if info.capabilities.tools is None:
                    raise Failure("protocol")
            with self._exchange("initialized", "notifications/initialized"):
                pass
            return self
        except BaseException:
            # Python does not invoke __exit__ if initialization itself fails.
            self._close()
            raise

    def __exit__(self, *exc):
        self._close()

    def _close(self):
        if self._session is None:
            return
        try:
            with self._exchange("cleanup", None):
                pass
        except Failure:
            # Already diagnosed. Never obscure a completed or uncertain call.
            pass
        finally:
            self._session = None

    @contextmanager
    def _exchange(self, stage, method, params=None, remaining=MAX_CATALOG_BYTES, deadline=None):
        """Keep result validation inside the per-exchange diagnostic boundary."""
        status = category = None
        framing = "none"
        try:
            headers = {"Accept": "application/json, text/event-stream"}
            if self._session:
                headers["Mcp-Session-Id"] = self._session
            if self._version:
                headers["MCP-Protocol-Version"] = self._version
            body = b""
            if method:
                headers["Content-Type"] = "application/json"
                payload = {"jsonrpc": "2.0", "method": method}
                if stage != "initialized":
                    self._id += 1
                    payload["id"] = self._id
                    payload["params"] = params
                body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
            if deadline is None:
                deadline = monotonic() + 300
            if monotonic() >= deadline:
                raise Failure("timeout")
            response = self._upstream.proxy(self._username, self._token,
                                            "POST" if method else "DELETE", headers, body)
            with closing(response):
                status = response.status_code
                media = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                framing = {"application/json": "json", "text/event-stream": "sse"}.get(media, "none")
                if status in (401, 403):
                    raise Failure("authorization", invalid_token=status == 401)
                if not 200 <= status < 300:
                    raise Failure("upstream")
                session = response.headers.get("Mcp-Session-Id")
                if session is not None:
                    if not re.fullmatch(r"[!-~]{1,4096}", session):
                        raise Failure("protocol")
                    if stage == "initialize":
                        self._session = session
                    elif session != self._session:
                        raise Failure("protocol")
                if monotonic() > deadline:
                    raise Failure("timeout")
                if stage == "cleanup":
                    yield None
                    return
                if stage == "initialized":
                    if status != 202:
                        raise Failure("protocol")
                    yield None
                    return
                if status != 200 or framing == "none":
                    raise Failure("protocol")
                message, used = _read(response, framing, remaining, deadline)
                if (type(message.get("id")) is not int or message["id"] != self._id
                        or "method" in message or "params" in message):
                    raise Failure("protocol")
                if "error" in message:
                    if "result" in message:
                        raise Failure("protocol")
                    types.ErrorData.model_validate(message["error"], strict=True)
                    raise Failure("upstream")
                if not isinstance(message.get("result"), dict):
                    raise Failure("protocol")
                yield message["result"], used
        except Failure as error:
            category = error.category
            raise
        except (requests.Timeout, TimeoutError):
            category = "timeout"
            raise Failure(category) from None
        except (requests.RequestException, OSError):
            category = "upstream"
            raise Failure(category) from None
        except (ValueError, RecursionError):
            category = "protocol"
            raise Failure(category) from None
        except Exception:
            category = "internal"
            raise Failure(category) from None
        finally:
            counts = {"pages": self.pages, "unique": self.unique} if stage == "page" else {}
            self._trace.event(stage, side="jenkins", category=category, status=status,
                              framing=framing, version=self._version, **counts)

    def catalog(self):
        tools = {}
        seen = set()
        params = {}
        remaining = MAX_CATALOG_BYTES
        deadline = monotonic() + 300
        while True:
            self.pages += 1
            with self._exchange("page", "tools/list", params, remaining, deadline) as (result, used):
                remaining -= used
                page = types.ListToolsResult.model_validate(result, strict=True)
                for tool in page.tools:
                    if not tool.name.strip() or tool.inputSchema.get("type") != "object":
                        raise Failure("protocol")
                for raw in result["tools"]:
                    tools.setdefault(raw["name"], raw)
                self.unique = len(tools)
                cursor = page.nextCursor
                if cursor is None:
                    return list(tools.values())
                if not cursor or cursor in seen:
                    raise Failure("protocol")
                if len(cursor) > 4096 or self.pages >= MAX_CATALOG_PAGES or not remaining:
                    raise Failure("limit")
                seen.add(cursor)
                params = {"cursor": cursor}

    def call(self, name, arguments):
        params = {"name": name, "arguments": arguments}
        with self._exchange("call", "tools/call", params, MAX_CALL_BYTES) as (result, _):
            types.CallToolResult.model_validate(result, strict=True)
            return result
