import json
import time
from unittest.mock import AsyncMock, patch

import pytest

from gway_webos_tv import mcp_stdio as mcp
from gway_webos_tv.state import Device, save_state


def call(tool="read", **args):
    if tool == "read":
        args.setdefault("operation", "status")
    return mcp.handle({"id": 1, "jsonrpc": "2.0", "method": "tools/call",
                       "params": {"name": tool, "arguments": args}})["result"]


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv("GWAY_TV_TARGETS", str(tmp_path))
    entries = {}
    for i, name in enumerate(["east", "west"], 1):
        pin = str(i) * 64
        save_state(tmp_path / f"{name}.json", Device(f"192.0.2.{i}", f"fixture{i}", pin, "TV"))
        entries[name] = dict(pin=pin, model="TV", allow=["status"])
    policy = tmp_path / "targets.json"
    policy.write_text(json.dumps(dict(default="east", targets=entries)))
    policy.chmod(0o600)
    return tmp_path


def test_isolation_and_move(registry):
    tv = AsyncMock()
    tv.status.return_value = {"connected": True}
    with patch("gway_webos_tv.client.TV", return_value=tv) as factory:
        assert not call().get("isError")
        assert not call(target="west").get("isError")
        save_state(registry / "east.json", Device("192.0.2.3", "fixture1", "1"*64, "TV"))
        assert not call(target="east").get("isError")
    assert [(c.args[0].host, c.args[0].client_key) for c in factory.call_args_list] == [
        ("192.0.2.1", "fixture1"), ("192.0.2.2", "fixture2"), ("192.0.2.3", "fixture1")]
    assert all(c.kwargs == {"pair": False} for c in tv.connect.await_args_list)


def test_reject_before_loading_and_latency(registry):
    with patch("gway_webos_tv.targets.load_state") as load:
        start = time.monotonic()
        for _ in range(100):
            assert "target_denied" in str(call(target="unknown"))
        assert time.monotonic() - start < 3
        assert "target_denied" in str(call("capture", target="east"))
        assert "target_denied" in str(call("execute", target="west", operation="screen.capture"))
        for bad in ("../east", None, "192.0.2.1", [], ""):
            assert "invalid_arguments" in str(call(target=bad))
        load.assert_not_called()


def test_wrong_identity_and_duplicate_policy(registry):
    with patch("gway_webos_tv.client.TV") as factory:
        save_state(registry / "west.json", Device("192.0.2.1", "fixture1", "1"*64, "TV"))
        assert "tv_identity_mismatch" in str(call(target="west"))
        policy = registry / "targets.json"
        policy.write_text(policy.read_text().replace('"default":', '"default":"west","default":'))
        assert "target_denied" in str(call())
        factory.assert_not_called()


def test_no_registry_no_fallback(monkeypatch):
    monkeypatch.delenv("GWAY_TV_TARGETS", raising=False)
    with patch.object(mcp, "load_state") as load:
        assert "target_denied" in str(call(target="east"))
        load.assert_not_called()


def test_native_capture_independent_of_file_capture(registry):
    policy = registry / "targets.json"
    config = json.loads(policy.read_text())
    config["targets"]["west"]["allow"].append("capture")
    policy.write_text(json.dumps(config))
    tv = AsyncMock()
    tv.capture.return_value = (b"fixture", ".jpg")
    with patch("gway_webos_tv.client.TV", return_value=tv) as factory, \
            patch("gway_webos_tv.preview.jpeg_preview", return_value=b"fixture"):
        result = call("capture", target="west")
        assert result["content"][0]["mimeType"] == "image/jpeg"
        assert factory.call_args.args[0].host == "192.0.2.2"
        assert "target_denied" in str(call("execute", target="west", operation="screen.capture"))
        factory.assert_called_once()


@pytest.mark.parametrize("key", ["subject", "principal", "scope", "authorization", "host", "state"])
def test_caller_cannot_assert_authority(registry, key):
    with patch("gway_webos_tv.targets.load_state") as load:
        for name in ("read", "capture"):
            assert "invalid_arguments" in str(call(name, target="east", **{key: "fake"}))
        load.assert_not_called()


def test_default_has_no_implicit_grant(registry):
    with patch("gway_webos_tv.targets.load_state") as load:
        assert "target_denied" in str(call("capture"))
        config = registry / "targets.json"
        config.write_text(json.dumps({"targets": json.loads(config.read_text())["targets"]}))
        assert "target_denied" in str(call())
        load.assert_not_called()


def test_one_operator_different_tv_grants(registry):
    policy = registry / "targets.json"
    config = json.loads(policy.read_text())
    config["targets"]["west"]["allow"] = ["apps.launch"]
    policy.write_text(json.dumps(config))
    with patch("gway_webos_tv.targets.load_state") as load:
        assert "target_denied" in str(call(target="west"))
        for args in ({}, {"target": "east"}):
            assert "target_denied" in str(call("execute", operation="apps.launch",
                                               app_id="fixture", **args))
        load.assert_not_called()
    tv = AsyncMock()
    tv.launch.return_value = {"verified": True}
    with patch("gway_webos_tv.client.TV", return_value=tv) as factory:
        assert not call("execute", target="west", operation="apps.launch",
                        app_id="fixture").get("isError")
        assert factory.call_args.args[0].host == "192.0.2.2"
        tv.launch.assert_awaited_once()


def test_duplicate_target_on_wire_is_rejected(registry, capsys):
    from io import BytesIO
    from types import SimpleNamespace

    raw = (b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"read",'
           b'"arguments":{"target":"west","target":"east","operation":"status"}}}')
    with patch.object(mcp.sys, "stdin", SimpleNamespace(buffer=BytesIO(raw))), \
            patch("gway_webos_tv.targets.load_state") as load:
        mcp.main()
        load.assert_not_called()
    assert json.loads(capsys.readouterr().out)["error"]["code"] == -32600
