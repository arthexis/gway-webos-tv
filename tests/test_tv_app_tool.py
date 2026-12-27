import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "tv_app_tool", Path(__file__).parents[1] / "scripts/tv-app.py"
)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.test",
        "wss://user:pass@example.test",
        "wss://example.test/?token=secret",
        "wss://example.test/#fragment",
        "wss://example.test:bad",
    ],
)
def test_bridge_endpoint_rejects_unprotected_or_secret_bearing_urls(tmp_path, url):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"bridge_url": url}))
    with pytest.raises(ValueError):
        tool.endpoint_from_config(path)


def test_device_profile_mismatch_fails_before_network(tmp_path, monkeypatch):
    device_file = tmp_path / ".webos/tv/novacom-devices.json"
    device_file.parent.mkdir(parents=True)
    device_file.write_text(json.dumps([{"name": "lab-tv", "host": "192.0.2.4"}]))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(tool, "tv_status", lambda host: pytest.fail("network must not be called"))
    with pytest.raises(ValueError, match="profile address"):
        tool.verify_device("lab-tv", "192.0.2.5")


@pytest.fixture
def offline_install(tmp_path, monkeypatch):
    import sys

    config = tmp_path / "config.json"
    config.write_text(json.dumps({"bridge_url": "wss://example.test"}))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(tool.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(tool, "verify_device", lambda *args: None)
    monkeypatch.setattr(tool, "paired_pin", lambda: "b" * 64)
    monkeypatch.setattr(tool, "revision", lambda: "a" * 40)
    monkeypatch.setattr(sys, "argv", [
        "tv-app.py", "--install", "--host", "192.0.2.4", "--config", str(config),
    ])
    meta = json.loads((tool.ROOT / "apps/remote-test/appinfo.json").read_text())
    directory = tmp_path / "gway-webos-tv/installs" / ("b" * 64) / meta["id"]
    calls = []

    def command(name, *args):
        if name == "ares-package":
            root = args[1]
            (root / f"{meta['id']}_{meta['version']}_all.ipk").write_bytes(b"fixture")
            return
        assert name == "ares-install"
        calls.append(args[-1])
        assert args[-1].read_bytes() == b"fixture"
        if outcome[0] == "failure":
            raise ValueError("install failed")
        if outcome[0] == "cancel":
            raise KeyboardInterrupt
        return "upload acknowledged"

    outcome = ["success"]

    def installed(host, app_id):
        assert host == "192.0.2.4" and app_id == meta["id"]
        if outcome[0] == "already":
            return meta["version"]
        if not calls or outcome[0] == "upload":
            return None
        return "0.0.0" if outcome[0] == "mismatch" else meta["version"]

    monkeypatch.setattr(tool, "command", command)
    monkeypatch.setattr(tool, "installed_version", installed)
    return directory, calls, outcome, meta


@pytest.mark.parametrize("mode", ["success", "failure", "cancel", "upload", "mismatch", "already"])
def test_install_lifecycle(offline_install, tmp_path, mode):
    import hashlib

    directory, calls, outcome, meta = offline_install
    outcome[0] = mode
    protected = [tmp_path / name for name in ("capture.jpg", "deployed.sha", "webos.json")]
    for path in protected:
        path.write_bytes(b"existing")
    if mode == "cancel":
        with pytest.raises(KeyboardInterrupt):
            tool.main()
    else:
        assert tool.main() == (0 if mode == "success" else 1)
    assert not list(tmp_path.rglob("gway-webos-build-*"))
    assert not list(tmp_path.rglob(".webos-output-*"))
    assert all(path.read_bytes() == b"existing" for path in protected)
    if mode == "already":
        assert not calls
        return
    if mode != "success":
        assert calls[0].read_bytes() == b"fixture"
        assert not list(directory.glob("receipt-*"))
        assert json.loads((directory / "pending.json").read_text())["result"] == "unconfirmed"
        calls.clear()
        outcome[0] = "success"
        assert tool.main() == 0
    assert not list(directory.glob("*.ipk"))
    assert not (directory / "pending.json").exists()
    receipt, = directory.glob("receipt-*")
    record = json.loads(receipt.read_text())
    assert receipt.stat().st_mode & 0o777 == 0o600
    assert record["sha256"] == hashlib.sha256(b"fixture").hexdigest()
    assert record["result"] == "verified" and record["revision"] == "a" * 40
    assert record["version"] == meta["version"] and record["app_id"] == meta["id"]


def test_active_install_and_unsafe_state(offline_install, tmp_path):
    directory, calls, _, _ = offline_install
    directory.mkdir(parents=True, mode=0o700)
    with (directory / "lock").open("wb") as lock:
        tool.fcntl.flock(lock, tool.fcntl.LOCK_EX)
        assert tool.main() == 1
    (directory / "lock").unlink()
    directory.rmdir()
    directory.symlink_to(tmp_path)
    assert tool.main() == 1
    assert not calls


def test_receipt_failure_keeps_install_and_explicit_output(offline_install, tmp_path, monkeypatch):
    import sys

    directory, calls, _, _ = offline_install
    output = tmp_path / "requested"
    monkeypatch.setattr(sys, "argv", sys.argv + ["--output-dir", str(output)])
    publish = tool.publish

    def fail_receipt(source, destination, *args, **kwargs):
        if destination.name.startswith("receipt-"):
            raise OSError("disk full")
        publish(source, destination, *args, **kwargs)

    monkeypatch.setattr(tool, "publish", fail_receipt)
    assert tool.main() == 1
    assert calls[0].read_bytes() == (output / calls[0].name).read_bytes() == b"fixture"


def test_partial_copy_never_published(tmp_path, monkeypatch):
    source = tmp_path / "input"
    source.write_bytes(b"fixture")

    def interrupted(src, dst):
        dst.write(b"partial")
        raise KeyboardInterrupt

    monkeypatch.setattr(tool.shutil, "copyfileobj", interrupted)
    with pytest.raises(KeyboardInterrupt):
        tool.publish(source, tmp_path / "output")
    assert list(tmp_path.iterdir()) == [source]


def test_untracked_package_is_never_claimed(offline_install):
    directory, calls, _, meta = offline_install
    directory.mkdir(parents=True, mode=0o700)
    package = directory / f"{meta['id']}_{meta['version']}_all.ipk"
    package.write_bytes(b"fixture")
    assert tool.main() == 1
    assert package.read_bytes() == b"fixture" and not calls


@pytest.mark.parametrize("mode", ["ok", "wrong_tv", "wrong_ipk", "upload", "replay", "changed_pin", "echo", "mismatch", "wrong_release", "duplicate"])
def test_authorized_reinstall(offline_install, monkeypatch, mode):
    import hashlib
    import sys
    from types import SimpleNamespace

    directory, calls, outcome, meta = offline_install
    outcome[0] = "already"
    checksum = hashlib.sha256(b"fixture").hexdigest()
    monkeypatch.setattr(sys, "argv", sys.argv + [
        "--tv-pin", ("c" if mode == "wrong_tv" else "b") * 64,
        "--reinstall-sha256", "0"*64 if mode == "wrong_ipk" else checksum,
    ])
    source = directory.parents[3]
    package = source / f"{meta['id']}_{meta['version']}_all.ipk"
    package.write_bytes(b"fixture")
    monkeypatch.setattr(sys, "argv", sys.argv + ["--reinstall-ipk", str(package)])
    adapter = Path("/usr/local/libexec/gway-webos-verified-install")
    payload = hashlib.sha256(b"approved file inventory").hexdigest()
    approval = source / (checksum + ".json")
    approval.write_text(json.dumps(dict(
        app_id=meta["id"], version=meta["version"], sha256=checksum,
        revision=("c" if mode == "wrong_release" else "a")*40, payload_sha256=payload,
    )))
    monkeypatch.setattr(tool, "RELEASES", source)

    def trusted(path):
        assert path in (adapter, approval)

    monkeypatch.setattr(tool, "trusted_file", trusted)
    attempts = []

    def run(command, **kwargs):
        assert command == [str(adapter)]
        request = json.loads(kwargs["input"])
        assert Path(request.pop("package")).read_bytes() == b"fixture"
        assert request.pop("host") == "192.0.2.4"
        request.pop("device")
        attempts.append(request["attempt"])
        if mode == "changed_pin":
            monkeypatch.setattr(tool, "paired_pin", lambda: "c"*64)
        if mode == "replay":
            request["attempt"] = "old"
        request["result"] = "uploaded" if mode == "upload" else "installed_and_read_back"
        assert "payload_sha256" not in request
        if mode != "echo":
            request["readback_sha256"] = "0"*64 if mode == "mismatch" else payload
        output = json.dumps(request)
        if mode == "duplicate":
            output = '{"result":"failed",' + output[1:]
        return SimpleNamespace(stdout=output)

    monkeypatch.setattr(tool.subprocess, "run", run)
    assert tool.main() == (0 if mode == "ok" else 1)
    assert not calls and package.read_bytes() == b"fixture"
    if mode in ("wrong_tv", "wrong_ipk", "wrong_release"):
        assert not attempts
    elif mode == "ok":
        receipt, = directory.glob("receipt-*")
        data = json.loads(receipt.read_text())
        assert data["readback_sha256"] == data["payload_sha256"] == payload
        assert data["attempt"] == attempts[0] and data["tv_pin"] == "b"*64
        assert data["sha256"] == checksum and data["verification"] == "installed_and_read_back"
        assert not list(directory.glob("*.ipk"))
    else:
        assert list(directory.glob("*.ipk")) and not list(directory.glob("receipt-*"))


def test_other_tv_lock_does_not_block_install(offline_install, monkeypatch):
    directory, calls, _, meta = offline_install
    directory.mkdir(parents=True, mode=0o700)
    with (directory / "lock").open("wb") as lock:
        tool.fcntl.flock(lock, tool.fcntl.LOCK_EX)
        monkeypatch.setattr(tool, "paired_pin", lambda: "c"*64)
        assert tool.main() == 0
    assert calls[0].parent == directory.parent.parent / ("c"*64) / meta["id"]
    assert not list(directory.glob("receipt-*"))


def test_payload_readback_inventory(tmp_path):
    import hashlib
    import runpy

    inventory = runpy.run_path(str(tool.ROOT / "scripts/webos-payload.py"))["inventory"]
    (tmp_path / "assets").mkdir()
    asset = tmp_path / "assets/file"
    asset.write_bytes(b"v1")
    (tmp_path / "appinfo.json").write_bytes(b"{}")
    expected = hashlib.sha256(b"appinfo.json\0" + hashlib.sha256(b"{}").digest()
                              + b"assets/file\0" + hashlib.sha256(b"v1").digest()).hexdigest()
    assert inventory(tmp_path) == expected
    asset.write_bytes(b"v2")
    assert inventory(tmp_path) != expected
    (tmp_path / "alias").symlink_to(asset)
    with pytest.raises(ValueError):
        inventory(tmp_path)
