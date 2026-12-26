"""Offline contract tests for the federated MCP tools."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gway_webos_tv import mcp_stdio as mcp
from gway_webos_tv.dispatcher import Operation


def test_catalog_exactly_three_tools_and_scopes():
    assert [tool["name"] for tool in mcp.TOOLS] == ["read", "execute", "capture"]
    assert [tool["required_scope"] for tool in mcp.TOOLS] == ["gway:read", "gway:execute", "gway:execute"]
    response = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = response["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["read", "execute", "capture"]
    assert tools[0]["annotations"]["readOnlyHint"] is True
    assert tools[1]["annotations"]["readOnlyHint"] is False
    assert tools[2]["annotations"]["readOnlyHint"] is False


@pytest.mark.parametrize(("tool", "args"), [
    ("read", {"operation": "pair"}),
    ("execute", {"operation": "pair.code"}),
    ("execute", {"operation": "status"}),
    ("read", {"operation": "inputs.select", "number": 1}),
    ("execute", {"operation": "shell", "command": "id"}),
    ("execute", {"operation": "apps.launch", "app_id": "browser", "command": "id"}),
    ("execute", {"operation": "inputs.select", "number": True}),
    ("execute", {"operation": "inputs.select", "number": 9}),
    ("execute", {"operation": "apps.launch", "app_id": ""}),
    ("execute", {"operation": "youtube.search", "query": ""}),
    ("execute", {"operation": "youtube.open", "wait": 0}),
    ("execute", {"operation": "screen.capture", "output": "unsafe.jpg"}),
])
def test_negative_authorization_and_schema(tool, args):
    with pytest.raises(ValueError):
        mcp.validate(tool, args)


@pytest.mark.parametrize(("tool", "args", "name"), [
    ("read", {"operation": "status"}, "status"),
    ("read", {"operation": "inputs.list"}, "inputs.list"),
    ("read", {"operation": "apps.list"}, "apps.list"),
    ("execute", {"operation": "inputs.select", "number": 2}, "inputs.select"),
    ("execute", {"operation": "apps.launch", "app_id": "browser"}, "apps.launch"),
    ("execute", {"operation": "screen.capture"}, "screen.capture"),
    ("execute", {"operation": "youtube.open"}, "youtube.open"),
    ("execute", {"operation": "youtube.search", "query": "openai"}, "youtube.search"),
])
def test_operation_parity(tool, args, name):
    operation = mcp.validate(tool, args)
    assert isinstance(operation, Operation)
    assert operation.name == name


def test_jsonrpc_parity_and_no_tv_on_rejection():
    with patch.object(mcp, "execute_operation", new_callable=AsyncMock) as execute:
        response = mcp.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                               "params": {"name": "execute", "arguments": {"operation": "pair"}}})
        assert response["result"]["isError"] is True
        assert json.loads(response["result"]["content"][0]["text"]) == {"error": "operation_not_allowed"}
        execute.assert_not_awaited()


def test_structured_result_uses_shared_dispatcher():
    tv = MagicMock()
    tv.status = AsyncMock(return_value={"model": "test"})
    from gway_webos_tv.dispatcher import dispatch
    op = mcp.validate("read", {"operation": "status"})
    assert asyncio.run(dispatch(tv, op)) == {"model": "test"}


@pytest.mark.parametrize(("code", "expected", "is_error"), [
    ("tv_unreachable", {"connected": False, "state": "unreachable"}, False),
    ("tv_identity_mismatch", {"error": "tv_identity_mismatch"}, True),
    ("tv_permission_denied", {"error": "tv_permission_denied"}, True),
    ("tv_pairing_required", {"error": "tv_pairing_required"}, True),
    ("tv_tls_failed", {"error": "tv_tls_failed"}, True),
    ("tv_timeout", {"error": "tv_timeout"}, True),
])
def test_status_distinguishes_availability_and_identity(code, expected, is_error):
    from gway_webos_tv.state import TVError

    with patch.object(mcp, "execute_operation", new_callable=AsyncMock,
                      side_effect=TVError("private details", code=code)):
        response = mcp.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "read", "arguments": {"operation": "status"}},
        })["result"]
    assert bool(response.get("isError")) == is_error
    assert json.loads(response["content"][0]["text"]) == expected
    assert "private details" not in json.dumps(response)


def test_unreachable_nonstatus_remains_error():
    from gway_webos_tv.state import TVError

    with patch.object(mcp, "execute_operation", new_callable=AsyncMock,
                      side_effect=TVError("private details", code="tv_unreachable")):
        response = mcp.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "read", "arguments": {"operation": "apps.list"}},
        })["result"]
    assert response["isError"] is True
    assert json.loads(response["content"][0]["text"]) == {"error": "tv_unreachable"}


@pytest.mark.parametrize("args", [{"output": "x"}, {"host": "x"}, None, []])
def test_capture_no_parameters(args):
    with pytest.raises(ValueError):
        mcp.validate("capture", args)


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "large", "broken"])
def test_capture_stdio(fmt, monkeypatch, capsys):
    import base64
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    if fmt == "large":
        Image.effect_noise((960, 540), 90).save(buf, "JPEG", quality=95)
        assert buf.tell() > 140_000
    elif fmt == "broken":
        buf.write(b"private invalid data")
    else:
        Image.new("RGB", (960, 540)).save(buf, fmt)
    tv = AsyncMock()
    tv.capture.return_value = (buf.getvalue(), ".jpg")
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "capture", "arguments": {}}}
    monkeypatch.setattr(mcp.sys, "stdin", MagicMock(buffer=[json.dumps(request).encode()]))
    with patch.object(mcp, "load_state"), patch("gway_webos_tv.client.TV", return_value=tv):
        mcp.main()
    tv.connect.assert_awaited_once_with(pair=False)
    tv.capture.assert_awaited_once_with()
    tv.close.assert_awaited_once()
    raw = capsys.readouterr().out
    result = json.loads(raw)["result"]
    if fmt == "broken":
        assert result["isError"] and "private" not in raw
        return
    item, = result["content"]
    assert item["type"] == "image" and item["mimeType"] == "image/jpeg"
    data = base64.b64decode(item["data"], validate=True)
    assert len(data) <= 140_000
    assert Image.open(BytesIO(data)).format == "JPEG"
    if fmt == "JPEG":
        assert data == buf.getvalue()


def test_list_lazy_in_fresh_process():
    import subprocess
    import sys

    subprocess.run([sys.executable, "-c", """
import sys
from gway_webos_tv.mcp_stdio import handle
for method in ("initialize", "tools/list"):
    assert handle({"jsonrpc":"2.0", "method":method, "id":1})["result"]
assert not {"gway_webos_tv.client", "bscpylgtv", "PIL.Image"} & sys.modules.keys()
"""], check=True)


@pytest.mark.parametrize("failure, code", [
    (TimeoutError("private"), None),
    (PermissionError("private"), "provider_unavailable"),
    (OSError("private"), "provider_unavailable"),
    (ImportError("private"), "provider_unavailable"),
])
def test_tcp_status_stdio(failure, code, monkeypatch, capsys):
    from gway_webos_tv.state import Device

    request = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
               "params": {"name": "read", "arguments": {"operation": "status"}}}
    monkeypatch.setattr(mcp.sys, "stdin", MagicMock(buffer=[json.dumps(request).encode()]))
    with patch.object(mcp, "load_state", return_value=Device("192.0.2.1", "fixture")), \
            patch("socket.create_connection", side_effect=failure) as tcp:
        mcp.main()
    tcp.assert_called_once_with(("192.0.2.1", 3001), timeout=2)
    reply = json.loads(capsys.readouterr().out)
    assert reply["id"] == 7
    assert bool(reply["result"].get("isError")) == bool(code)
    assert json.loads(reply["result"]["content"][0]["text"]) == (
        {"error": code} if code else {"connected": False, "state": "unreachable"}
    )


def test_capture_connect_deadline(monkeypatch):
    async def stall(*, pair):
        assert not pair
        await asyncio.sleep(30)

    tv = AsyncMock()
    tv.connect.side_effect = stall
    monkeypatch.setattr(mcp, "CONNECT_BUDGET", 0.02)
    with patch.object(mcp, "load_state"), patch("gway_webos_tv.client.TV", return_value=tv):
        result = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                             "params": {"name": "capture"}})["result"]
    assert result["isError"]
    assert json.loads(result["content"][0]["text"]) == {"error": "tv_timeout"}
    tv.capture.assert_not_awaited()
    tv.close.assert_awaited_once()


@pytest.mark.parametrize("kind, code", [
    ("401", "tv_permission_denied"), ("403", "tv_permission_denied"),
    ("tls", "tv_tls_failed"), ("pair", "tv_pairing_required"),
    ("unrelated 401", "provider_unavailable"),
])
def test_sdk_failures(kind, code):
    import ssl
    from bscpylgtv.exceptions import PyLGTVCmdError, PyLGTVPairException
    from gway_webos_tv.client import TV
    from gway_webos_tv.state import Device

    error = {"tls": ssl.SSLError("private"), "pair": PyLGTVPairException("private")}.get(
        kind, PyLGTVCmdError({"error": kind + " private"}))
    tv = TV(Device("192.0.2.1"))
    with patch.object(mcp, "load_state"), patch("gway_webos_tv.client.TV", return_value=tv), \
            patch.object(tv, "connect") as connect:
        async def reject(**kwargs):
            await tv.call(AsyncMock(side_effect=error)())
        connect.side_effect = reject
        result = mcp.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                             "params": {"name": "read", "arguments": {"operation": "status"}}})["result"]
    assert result["isError"]
    assert json.loads(result["content"][0]["text"]) == {"error": code}
