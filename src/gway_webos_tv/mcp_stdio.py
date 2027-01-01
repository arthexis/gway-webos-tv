"""Federated MCP stdio provider; Watchtower owns authenticated transport and scopes.

The node publishes only scoped tools. No arbitrary command, pairing or shell API.
Deployment registration is owned by gway-remote's existing federation machinery.
"""

import base64
import json
import sys
import os
import re

from .targets import TARGET, select_device, unique

from .dispatcher import Operation, dispatch
from .state import TVError, load_state

CONNECT_BUDGET = 4
MAX_MESSAGE = 65536
READ = frozenset({"status", "inputs.list", "apps.list"})
EXECUTE = frozenset({"inputs.select", "apps.launch", "screen.capture", "youtube.open", "youtube.search", "youtube.random"})
TOOLS = (
    {"name": "read", "description": "Read webOS TV status, inputs or installed applications.",
     "inputSchema": {"type": "object", "properties": {"operation": {"type": "string", "enum": sorted(READ)}},
                     "required": ["operation"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True}, "required_scope": "gway:read"},
    {"name": "execute", "description": "Execute a validated webOS TV action; requires gway:execute.",
     "inputSchema": {"type": "object", "properties": {
         "operation": {"type": "string", "enum": sorted(EXECUTE)},
         "number": {"type": "integer", "minimum": 1, "maximum": 8},
         "app_id": {"type": "string", "minLength": 1, "maxLength": 256},
         "wait": {"type": "number", "exclusiveMinimum": 0, "maximum": 120},
         "query": {"type": "string", "minLength": 1, "maxLength": 120},
         "service": {"type": "string", "enum": ["random-video", "ytroulette", "obscuretube"]},
         "category": {"type": "string", "enum": ["music", "sports", "gaming", "zero"]},
         },
         "required": ["operation"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False}, "required_scope": "gway:execute"},
    {"name": "capture", "description": "Capture the paired TV screen as one JPEG. May contain private data.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False}, "required_scope": "gway:execute"},
)


def validate(name, arguments):
    if name == "capture":
        if type(arguments) is not dict or arguments:
            raise ValueError("invalid_arguments")
        return Operation("screen.capture")
    if name not in ("read", "execute") or type(arguments) is not dict:
        raise ValueError("invalid_tool")
    operation = arguments.get("operation")
    allowed = READ if name == "read" else EXECUTE
    if type(operation) is not str or operation not in allowed:
        raise ValueError("operation_not_allowed")
    expected = {
        "status": set(), "inputs.list": set(), "apps.list": set(),
        "inputs.select": {"number", "wait"}, "apps.launch": {"app_id", "wait"},
        "screen.capture": set(), "youtube.open": {"wait"},
        "youtube.search": {"query", "wait"},
        "youtube.random": {"service", "category", "wait"},
    }[operation]
    supplied = set(arguments) - {"operation"}
    if not supplied <= expected:
        raise ValueError("invalid_arguments")
    params = {key: value for key, value in arguments.items() if key != "operation"}
    if operation == "inputs.select":
        if type(params.get("number")) is not int or not 1 <= params["number"] <= 8:
            raise ValueError("invalid_arguments")
    if operation == "apps.launch":
        app = params.get("app_id")
        if type(app) is not str or not 1 <= len(app) <= 256 or any(ord(ch) < 32 for ch in app):
            raise ValueError("invalid_arguments")
    if "wait" in expected:
        wait = params.get("wait", 30)
        if type(wait) not in (int, float) or not 0 < wait <= 120:
            raise ValueError("invalid_arguments")
        params["wait"] = wait
    if operation == "youtube.search":
        query = params.get("query")
        if type(query) is not str or not 1 <= len(query) <= 120:
            raise ValueError("invalid_arguments")
    if operation == "youtube.random":
        from .randomizers import randomizer_url

        try:
            randomizer_url(params.get("service", "random-video"), params.get("category"))
        except TVError:
            raise ValueError("invalid_arguments") from None
    return Operation(operation, params)


async def execute_operation(operation, *, inline=False, target=None):
    """Use saved pairing only; never silently pair or override the TV host."""
    import asyncio
    from .state import default_state_path
    if target is not None or "GWAY_TV_TARGETS" in os.environ:
        device = select_device(target, "capture" if inline else operation.name)
    else:
        device = load_state(default_state_path(), required=True)
    from .client import TV
    from .images import save_image

    tv = TV(device, timeout=2)
    try:
        try:
            async with asyncio.timeout(CONNECT_BUDGET):
                await tv.connect(pair=False)
        except TimeoutError:
            raise TVError("TV connection timed out.", code="tv_timeout") from None
        tv.timeout = 3 if operation.name == "status" else 10
        if inline:
            from .preview import jpeg_preview
            data, _ = await tv.capture()
            return jpeg_preview(data)
        youtube_factory = None
        if operation.name in ("youtube.open", "youtube.search"):
            from .youtube import YouTube, validate_query
            if operation.name == "youtube.search":
                operation.params["query"] = validate_query(operation.params["query"])
            YouTube.check_dependencies()
            youtube_factory = YouTube
        return await dispatch(tv, operation, save_capture=save_image, youtube_factory=youtube_factory)
    finally:
        await tv.close()


def call_tool(name, arguments):
    target = None
    if type(arguments) is dict and "target" in arguments:
        arguments = arguments.copy()
        target = arguments.pop("target")
        if not isinstance(target, str) or not re.fullmatch(TARGET, target):
            raise ValueError("invalid_arguments")
    operation = validate(name, arguments)
    import asyncio
    return asyncio.run(execute_operation(operation, inline=name == "capture", target=target))


def handle(request):
    if type(request) is not dict or request.get("jsonrpc") != "2.0":
        raise ValueError("invalid_request")
    method = request.get("method")
    if method == "notifications/initialized":
        return None
    if "id" not in request:
        raise ValueError("invalid_request")
    if method == "initialize":
        result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "gway-webos-tv", "version": "1"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        # Gateway classifies by annotations and enforces OAuth before forwarding.
        result = {"tools": [{key: val for key, val in tool.items() if key != "required_scope"} for tool in TOOLS]}
        if "GWAY_TV_TARGETS" in os.environ:
            for tool in result["tools"]:
                schema = tool["inputSchema"]
                tool["inputSchema"] = dict(schema, properties={
                    **schema["properties"], "target": {"type": "string", "pattern": f"^{TARGET}$"},
                })
    elif method == "tools/call":
        params = request.get("params")
        if type(params) is not dict or type(params.get("name")) is not str:
            raise ValueError("invalid_arguments")
        try:
            data = call_tool(params["name"], params.get("arguments", {}))
            if params["name"] == "capture":
                result = {"content": [{"type": "image", "mimeType": "image/jpeg",
                                       "data": base64.b64encode(data).decode("ascii")}]}
            else:
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}
        except Exception as exc:
            # Keep the stdio session alive even for unexpected SDK/import failures.
            safe_codes = {
                "target_denied", "tv_unreachable", "tv_tls_failed", "tv_identity_mismatch",
                "tv_pairing_required", "tv_permission_denied", "tv_timeout", "tv_unsupported",
            }
            code = "provider_unavailable"
            if isinstance(exc, TVError) and exc.code in safe_codes:
                code = exc.code
            elif type(exc) is ValueError and str(exc) in {
                "invalid_tool", "operation_not_allowed", "invalid_arguments"
            }:
                code = str(exc)
            # A status check can legitimately report no reachable TV. Do not
            # misrepresent a failed identity or pairing check as powered off.
            if (code == "tv_unreachable" and params["name"] == "read"
                    and params["arguments"].get("operation") == "status"):
                data = {"connected": False, "state": "unreachable"}
                result = {"content": [{"type": "text", "text": json.dumps(data)}]}
            else:
                result = {"content": [{"type": "text", "text": json.dumps({"error": code})}],
                          "isError": True}
    else:
        raise ValueError("method_not_found")
    return {"jsonrpc": "2.0", "id": request["id"], "result": result}


def main():
    for raw in sys.stdin.buffer:
        if len(raw) > MAX_MESSAGE:
            continue
        try:
            reply = handle(json.loads(raw, object_pairs_hook=unique))
        except (ValueError, TypeError, UnicodeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if reply is not None:
            encoded = json.dumps(reply, ensure_ascii=False, separators=(",", ":"))
            content = reply.get("result", {}).get("content", [])
            image = content and content[0].get("type") == "image"
            if len(encoded.encode("utf-8")) > (190_000 if image else MAX_MESSAGE):
                encoded = json.dumps({"jsonrpc": "2.0", "id": reply.get("id"),
                                      "error": {"code": -32603, "message": "Response too large"}})
            sys.stdout.write(encoded + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
