"""One authenticated Flask POST, one stateless MCP server and transport."""
import json
import logging
from pathlib import Path

import anyio
from flask import Response, request
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import McpError
from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS
from werkzeug.exceptions import RequestEntityTooLarge

import mcp_tools

VERSION = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()
MAX_BODY = 10 * 1024 * 1024

# SDK 1.30 logs entire messages and validation errors. shared.session also
# uses the root logger directly. Filter at the emitting loggers, not handlers
# or a temporary global level (requests may overlap).
for module in ("lowlevel.server", "streamable_http", "streamable_http_manager", "transport_security", "session"):
    logging.getLogger("mcp.server." + module).disabled = True
logging.getLogger().addFilter(lambda record: not record.pathname.endswith("/mcp/shared/session.py"))


class GatewayServer(Server):
    def create_initialization_options(self):
        options = super().create_initialization_options()
        options.capabilities.experimental = None
        return options


def _server(trace, resolve):
    server = GatewayServer("Jenkins MCP Gateway", version=VERSION)

    async def dispatch(message):
        try:
            if isinstance(message, types.ListToolsRequest):
                if message.params and message.params.cursor is not None:
                    raise McpError(types.ErrorData(code=types.INVALID_PARAMS, message="Invalid cursor"))
                result = types.ListToolsResult(tools=resolve(None, {}))
            else:
                params = message.params
                result = types.CallToolResult.model_validate(resolve(params.name, params.arguments or {}))
                if result.isError:
                    trace.failure = trace.failure or "upstream"
            return types.ServerResult(result)
        except McpError:
            raise
        except Exception as exc:
            category = exc.category if isinstance(exc, mcp_tools.Failure) else "internal"
            trace.failure = category
            trace.event("dispatch", category=category)
            raise McpError(types.ErrorData(code=types.INTERNAL_ERROR, message="Tool operation failed")) from None

    # The SDK call_tool decorator refreshes its tool cache via list_tools.
    # Use typed handlers instead: resolve already obtains a complete catalog
    # and binds the destination in the same private operation as the call.
    server.request_handlers[types.ListToolsRequest] = dispatch
    server.request_handlers[types.CallToolRequest] = dispatch
    return server


async def _exchange(server, body, version):
    # Never copy authorization, cookies, query strings or private headers.
    scope = {
        "type": "http", "http_version": "1.1", "method": "POST", "scheme": "https",
        "path": request.path, "query_string": b"",
        "headers": [(b"content-type", b"application/json"), (b"accept", b"application/json"),
                    (b"mcp-protocol-version", version.encode("ascii"))],
    }
    frames = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(frame):
        frames.append(frame)

    manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
    async with manager.run():
        await manager.handle_request(scope, receive, send)
    start, end = frames
    return start["status"], end["body"]


def _error(trace, status, code=types.INVALID_REQUEST, rpc_id=None, category="invalid_request"):
    if category == "invalid_request":
        category = "limit" if status == 413 else "protocol"
    trace.failure = trace.failure or category
    trace.event("protocol", status=int(status), category=trace.failure)
    error = types.ErrorData(code=code, message={
        types.PARSE_ERROR: "Parse error", types.INVALID_REQUEST: "Invalid request",
        types.METHOD_NOT_FOUND: "Method not found", types.INVALID_PARAMS: "Invalid parameters",
        types.INTERNAL_ERROR: "Operation failed",
    }.get(code, "Operation failed"))
    return Response(json.dumps({"jsonrpc": "2.0", "id": rpc_id, "error": error.model_dump(exclude_none=True)}),
                    status=status, mimetype="application/json")


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate member")
    return obj


def serve(trace, resolve):
    """Called after authentication, host, origin, method and session checks."""
    if request.mimetype != "application/json" or request.content_encoding not in (None, "identity"):
        return _error(trace, 415)
    # SDK JSON mode requires explicit JSON; don't accept prefix matches or q=0.
    if not any(media.lower() == "application/json" and quality > 0 for media, quality in request.accept_mimetypes):
        return _error(trace, 406)
    version = request.headers.get("MCP-Protocol-Version", types.DEFAULT_NEGOTIATED_VERSION)
    if version not in SUPPORTED_PROTOCOL_VERSIONS:
        return _error(trace, 400)
    trace.version = version
    try:
        body = request.stream.read(MAX_BODY + 1)
    except RequestEntityTooLarge:
        return _error(trace, 413)
    if len(body) > MAX_BODY:
        return _error(trace, 413)

    # Preflight with the SDK before its permissive notification fallback
    # (e.g. invalid request IDs can otherwise become 202 notifications).
    try:
        raw = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object)
        json.dumps(raw, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        return _error(trace, 400, types.PARSE_ERROR)
    try:
        message = types.JSONRPCMessage.model_validate(raw).root
        if "result" in raw or "error" in raw:
            return _error(trace, 400)
        if isinstance(message, types.JSONRPCNotification) and "id" not in raw:
            types.ClientNotification.model_validate(raw)
            stage = "notification"
        elif isinstance(message, types.JSONRPCRequest):
            if message.method not in ("initialize", "ping", "tools/list", "tools/call"):
                return _error(trace, 200, types.METHOD_NOT_FOUND, message.id)
            try:
                types.ClientRequest.model_validate(raw)
            except ValueError:
                return _error(trace, 200, types.INVALID_PARAMS, message.id)
            stage = {"initialize": "negotiation", "ping": "ping"}.get(message.method)
        else:
            return _error(trace, 400)
    except ValueError:
        return _error(trace, 400)

    rpc_id = raw.get("id")
    try:
        status, payload = anyio.run(_exchange, _server(trace, resolve), body, version)
        if stage == "notification" and status == 202 and not payload:
            trace.event(stage, status=status)
            return Response(status=status, mimetype="application/json")
        reply = types.JSONRPCMessage.model_validate_json(payload).root
        if status != 200 or reply.id != rpc_id:
            raise ValueError("Invalid transport reply")
        if isinstance(reply, types.JSONRPCError):
            code = reply.error.code if reply.error.code == types.INVALID_PARAMS else types.INTERNAL_ERROR
            category = "protocol" if code == types.INVALID_PARAMS else "internal"
            return _error(trace, status, code, rpc_id, category)
        if stage == "negotiation":
            negotiated = reply.result["protocolVersion"]
            if negotiated not in SUPPORTED_PROTOCOL_VERSIONS:
                raise ValueError("Invalid negotiated version")
            trace.version = negotiated
        if stage:
            trace.event(stage, status=status, framing="json", version=trace.version)
        return Response(payload, status=status, mimetype="application/json")
    except Exception:
        return _error(trace, 500, types.INTERNAL_ERROR, rpc_id, "internal")
