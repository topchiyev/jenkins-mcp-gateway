"""Join a bounded upstream MCP catalog with gateway-owned tools."""
import json
from dataclasses import dataclass

import requests
from sqlalchemy.dialects.sqlite import insert

from models import ToolSession, db, digest

MAX_CATALOG_BYTES = 512 * 1024
MAX_CATALOG_PAGES = 16


def request_message(method, body):
    if method == "POST":
        try:
            message = json.loads(body)
            if isinstance(message, dict) and message.get("jsonrpc") == "2.0" and "id" in message:
                return message
        except (ValueError, RecursionError):
            pass
    return {}


def reply(message, content_type="application/json"):
    payload = json.dumps(message, separators=(",", ":"), ensure_ascii=True)
    if content_type == "text/event-stream":
        return ("event: message\ndata: " + payload + "\n\n").encode()
    return payload.encode()


def session_key(connection_id, session_id):
    return digest(connection_id + ":" + (session_id or ""))


def save_session(connection, session_id, **values):
    key = session_key(connection.id, session_id)
    db.session.execute(insert(ToolSession).values(
        key=key, expires_at=connection.expires_at, **values,
    ).on_conflict_do_update(index_elements=[ToolSession.key], set_=values))
    db.session.commit()


def allows_url_elicitation(message):
    params = message.get("params")
    capabilities = params.get("capabilities") if isinstance(params, dict) else None
    elicitation = capabilities.get("elicitation") if isinstance(capabilities, dict) else None
    return isinstance(elicitation, dict) and isinstance(elicitation.get("url"), dict)


@dataclass
class CatalogResponse:
    message: dict
    content_type: str


def read_catalog_page(response, request_id, remaining):
    """Read a list reply; on SSE stop after our response, not at end of stream."""
    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
    body = bytearray()
    if content_type == "application/json":
        for chunk in response.iter_content(chunk_size=8192):
            body.extend(chunk)
            if len(body) > remaining:
                raise ValueError("Jenkins tool catalog is too large.")
        message = json.loads(body)
        if not isinstance(message, dict) or message.get("id") != request_id:
            raise ValueError("Jenkins tool catalog response did not match the request.")
        return CatalogResponse(message, content_type), len(body)
    if content_type != "text/event-stream":
        raise ValueError("Unexpected Jenkins tool catalog format.")
    event = []
    line_buffer = bytearray()
    used = 0
    # SSE replies can remain open after a message. Read complete LF/CRLF lines
    # and stop at the response event rather than waiting for EOF.
    for chunk in response.iter_content(chunk_size=1):
        for byte in chunk:
            used += 1
            if used > remaining:
                raise ValueError("Jenkins tool catalog is too large.")
            if byte != 10:
                line_buffer.append(byte)
                continue
            line = bytes(line_buffer).removesuffix(b"\r")
            line_buffer.clear()
            if line.startswith(b"data:"):
                event.append(line[5:].removeprefix(b" "))
            elif not line and event:
                message = json.loads(b"\n".join(event))
                event.clear()
                if isinstance(message, dict) and "id" in message and message["id"] == request_id:
                    return CatalogResponse(message, content_type), used
    raise ValueError("Jenkins did not send a tool catalog response.")


def merge_catalog(first, request, next_page, local_tools):
    """Consume upstream nextCursor pages once; expose one complete MCP page."""
    remaining = MAX_CATALOG_BYTES
    response = first
    tools = {}
    first_page = None
    seen_cursors = set()
    try:
        for index in range(MAX_CATALOG_PAGES):
            try:
                if response.status_code != 200:
                    raise ValueError("Jenkins rejected tool discovery.")
                page, used = read_catalog_page(response, request["id"], remaining)
                remaining -= used
            finally:
                response.close()
            if first_page is None:
                first_page = page
            result = page.message.get("result")
            if (not isinstance(result, dict) or not isinstance(result.get("tools"), list)
                    or any(not isinstance(tool, dict) or not isinstance(tool.get("name"), str)
                           for tool in result["tools"])):
                raise ValueError("Jenkins returned an invalid tool catalog.")
            for tool in result["tools"]:
                tools.setdefault(tool["name"], tool)
            cursor = result.get("nextCursor")
            if cursor is None:
                break
            if (not isinstance(cursor, str) or len(cursor) > 4096 or cursor in seen_cursors
                    or index + 1 == MAX_CATALOG_PAGES):
                raise ValueError("Jenkins returned an invalid tool catalog cursor.")
            seen_cursors.add(cursor)
            response = next_page(cursor)
    except (ValueError, requests.RequestException):
        # Fall back to native tool discovery if merging isn't possible. Don't
        # advertise local names when we cannot check the full upstream catalog.
        if first_page is None:
            raise
        return first_page, []
    owned = [tool for tool in local_tools if tool["name"] not in tools]
    merged = first_page.message["result"]
    merged.pop("nextCursor", None)
    merged["tools"] = list(tools.values()) + owned
    return first_page, [tool["name"] for tool in owned]
