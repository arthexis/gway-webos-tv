#!/usr/bin/env python3
"""Package a webOS app and optionally install or launch it on a paired TV."""

import argparse
import fcntl
import hashlib
import signal
import secrets
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
NODE = Path(
    os.environ.get(
        "WEBOS_NODE_BIN", Path.home() / ".local/opt/webos-node24/node_modules/node/bin/node"
    )
)
CLI = Path(
    os.environ.get(
        "WEBOS_CLI_DIR", Path.home() / ".local/opt/webos-tools/node_modules/@webos-tools/cli/bin"
    )
)


def command(tool, *args):
    env = os.environ.copy()
    env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + " --no-addons").strip()
    if not NODE.is_file() or not (CLI / f"{tool}.js").is_file():
        raise ValueError("webOS CLI unavailable; configure WEBOS_NODE_BIN and WEBOS_CLI_DIR")
    result = subprocess.run(
        [str(NODE), str(CLI / f"{tool}.js"), *map(str, args)],
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    if result.returncode:
        raise ValueError(f"{tool} failed; inspect the device and CLI before retrying")
    return result.stdout


def endpoint_from_config(path):
    config = json.loads(path.read_text())
    url = config.get("bridge_url") if isinstance(config, dict) else None
    if not isinstance(url, str):
        raise ValueError("Local configuration must contain bridge_url")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "wss"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Bridge URL must be WSS with no credentials, query, or fragment")
    try:
        parsed.port
    except ValueError:
        raise ValueError("Invalid bridge URL port") from None
    return url



MANIFEST_SCHEMA = "gway-webos-tv/app-build/v1"
INJECTION_POINT = "var url = localStorage.getItem('gway.bridge.url') || '';"
APP_NAME = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
APP_ID = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)+\Z")
VERSION = re.compile(r"\d+\.\d+\.\d+\Z")


def discover_apps(apps_root=None):
    """Discover only directories with a valid build manifest."""
    root = apps_root or ROOT / "apps"
    return sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and not p.is_symlink() and (p / "manifest.json").is_file()
    )


def safe_relative_path(value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("Invalid manifest relative path")
    candidate = Path(value)
    if candidate.is_absolute() or any(p in (".", "..") for p in value.split("/")):
        raise ValueError("Unsafe manifest relative path")
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in value.split("/")):
        raise ValueError("Invalid manifest path component")
    return candidate


def load_manifest(source):
    """Validate local build metadata independently from webOS appinfo.json."""
    if not source.is_dir() or source.is_symlink():
        raise ValueError("App directory missing")
    if any(p.is_symlink() for p in source.rglob("*")):
        raise ValueError("App directory contains symlinks")
    path = source / "manifest.json"
    manifest = json.loads(path.read_text())
    if not isinstance(manifest, dict) or set(manifest) != {"schema", "entry", "bridge"}:
        raise ValueError("Invalid build manifest fields")
    if manifest["schema"] != MANIFEST_SCHEMA:
        raise ValueError("Unsupported build manifest schema")
    entry = safe_relative_path(manifest["entry"])
    if not (source / entry).is_file():
        raise ValueError("Manifest entry file missing")
    bridge = manifest["bridge"]
    if not isinstance(bridge, dict) or bridge.get("mode") not in ("none", "inject"):
        raise ValueError("Invalid bridge configuration")
    if bridge["mode"] == "none":
        if set(bridge) != {"mode"}:
            raise ValueError("Unexpected bridge fields")
    else:
        if set(bridge) != {"mode", "file", "config_key"} or bridge["config_key"] != "bridge_url":
            raise ValueError("Invalid bridge injection contract")
        target = source / safe_relative_path(bridge["file"])
        if not target.is_file() or target.suffix != ".js":
            raise ValueError("Bridge injection target missing")
        if target.read_text().count(INJECTION_POINT) != 1:
            raise ValueError("App endpoint injection point is missing or ambiguous")
    meta = json.loads((source / "appinfo.json").read_text())
    if not isinstance(meta, dict) or not isinstance(meta.get("id"), str) or not APP_ID.fullmatch(meta["id"]):
        raise ValueError("Invalid app ID")
    if not isinstance(meta.get("version"), str) or not VERSION.fullmatch(meta["version"]):
        raise ValueError("Invalid app version")
    if meta.get("main") != manifest["entry"]:
        raise ValueError("Manifest entry does not match webOS main")
    return manifest, meta


def stage_app(source, staged, manifest, config):
    shutil.copytree(source, staged)
    (staged / "manifest.json").unlink()
    icon_spec = importlib.util.spec_from_file_location("launcher_icons", ROOT / "scripts/launcher_icons.py")
    icon_module = importlib.util.module_from_spec(icon_spec)
    icon_spec.loader.exec_module(icon_module)
    icon_module.generate_icon(source.name, staged / "icon.png")
    bridge = manifest["bridge"]
    if bridge["mode"] == "inject":
        url = endpoint_from_config(config.expanduser())
        target = staged / safe_relative_path(bridge["file"])
        contents = target.read_text()
        if contents.count(INJECTION_POINT) != 1:
            raise ValueError("App endpoint injection point is missing or ambiguous")
        target.write_text(contents.replace(
            INJECTION_POINT,
            "var url = localStorage.getItem('gway.bridge.url') || " + json.dumps(url) + ";"
        ))


def tv_status(host):
    result = subprocess.run(
        ["tv", "--host", host, "--timeout", "10", "--json", "status"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if result.returncode:
        raise ValueError("Paired TV status failed; verify the address and certificate pin")
    status = json.loads(result.stdout)
    if not status.get("connected") or not status.get("paired"):
        raise ValueError("TV is not connected and paired")
    return status


def verify_device(device, host):
    profile = json.loads((Path.home() / ".webos/tv/novacom-devices.json").read_text())
    matches = [x for x in profile if isinstance(x, dict) and x.get("name") == device]
    if len(matches) != 1 or matches[0].get("host") != host:
        raise ValueError("Device profile address does not match --host")
    status = tv_status(host)
    system = command("ares-device", "--device", device, "--system-info")
    match = re.search(r"^modelName\s*:\s*(.+)$", system, re.M)
    if not match or match.group(1).strip() != status.get("model"):
        raise ValueError("Developer profile and paired TV model do not match")
    print("Verified paired TV and developer profile")


def digest(path):
    if path.is_symlink() or not path.is_file() or not path.stat().st_size:
        raise ValueError("Missing or unsafe package")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def publish(source, destination, replace=False):
    """Publish a complete file without exposing partial output or following links."""
    directory = destination.parent
    if directory.resolve() != directory.absolute() or destination.is_symlink():
        raise ValueError("Unsafe output path")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory, prefix=".webos-output-") as temporary:
        copy = Path(temporary) / "output"
        with copy.open("xb") as output:
            if isinstance(source, dict):
                output.write(json.dumps(source, sort_keys=True).encode())
            else:
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
            os.fchmod(output.fileno(), 0o600)
            output.flush()
            os.fsync(output.fileno())
        if not isinstance(source, dict) and digest(copy) != digest(source):
            raise ValueError("Package copy mismatch")
        if replace:
            os.replace(copy, destination)
        else:
            os.link(copy, destination)
    sync_directory(directory)


def sync_directory(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def installed_version(host, app_id):
    result = subprocess.run(
        ["tv", "--host", host, "--timeout", "10", "--json", "apps", "list"],
        capture_output=True, text=True, check=True, timeout=20,
    )
    apps = json.loads(result.stdout)["apps"]
    if not isinstance(apps, list) or any(not isinstance(app, dict) for app in apps):
        raise ValueError("Invalid TV app list")
    matches = [app.get("version") for app in apps if app.get("id") == app_id]
    if not matches:
        return None
    if len(matches) != 1 or not isinstance(matches[0], str) or not matches[0]:
        raise ValueError("Ambiguous installed version")
    return matches[0]


def revision():
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise ValueError("Installation requires a clean checkout")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def paired_pin():
    from gway_webos_tv.state import TVError, default_state_path, load_state

    try:
        return load_state(default_state_path()).fingerprint
    except TVError:
        raise ValueError("Cannot verify local pairing identity") from None


def trusted_file(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError("Verified installation dependency unavailable")
    for item in (path, *path.parents):
        info = item.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Unsafe verified installation dependency")


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Ambiguous installation evidence")
    return fields


RELEASES = Path("/etc/gway-webos/releases")


def approved_payload(record):
    """Read the release authority's reference independently of the installer."""
    approval = RELEASES / (record["sha256"] + ".json")
    trusted_file(approval)
    if approval.stat().st_size > 4096:
        raise ValueError("Oversized package approval")
    data = json.loads(approval.read_bytes(), object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError("Invalid package approval")
    expected = data.pop("payload_sha256", None)
    if (data != {key: record[key] for key in ("app_id", "version", "revision", "sha256")}
            or not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected)
            or expected == record["sha256"]):
        raise ValueError("Missing independent payload approval")
    return expected


def reinstall(args, pending, record):
    """Delegate the exact install and readback to the trusted host adapter."""
    adapter = Path("/usr/local/libexec/gway-webos-verified-install")
    trusted_file(adapter)
    expected = approved_payload(record)
    request = {key: record[key] for key in (
        "app_id", "version", "revision", "sha256", "tv_pin", "attempt",
    )}
    response = subprocess.run(
        [str(adapter)], input=json.dumps(dict(request, package=str(pending),
                                             host=args.host, device=args.device)),
        text=True, capture_output=True, timeout=120, check=True,
    )
    try:
        proof = json.loads(response.stdout, object_pairs_hook=unique_fields)
    except ValueError:
        raise ValueError("Invalid installation evidence") from None
    if proof != dict(request, result="installed_and_read_back", readback_sha256=expected):
        raise ValueError("Missing exact installation evidence")
    record.update(payload_sha256=expected, readback_sha256=proof["readback_sha256"])


def install_package(args, package, app_id, version, sha):
    """Keep one unresolved install per app. Never sweep existing outputs."""
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    if paired_pin() != args.pin:
        raise ValueError("TV pairing changed")
    directory = state / "gway-webos-tv" / "installs" / args.pin / app_id
    if not directory.is_absolute() or directory.resolve() != directory:
        raise ValueError("Unsafe installation state path")
    for parent in (state, directory.parents[2], directory.parent.parent, directory.parent, directory):
        if not parent.exists():
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            sync_directory(parent.parent)
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ValueError("Installation state must be private")
    with os.fdopen(os.open(directory / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                           0o600), "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = directory / package.name
        checksum = digest(package)
        if args.reinstall_sha256 and checksum != args.reinstall_sha256:
            raise ValueError("Unauthorized package digest")
        existing = list(directory.glob("*.ipk"))
        if existing and (existing != [pending] or digest(pending) != checksum):
            raise ValueError("Review the unresolved package before installing another build")
        evidence = directory / "pending.json"
        if existing:
            if evidence.is_symlink() or not evidence.is_file():
                raise ValueError("Refusing to reuse an untracked package")
            previous = json.loads(evidence.read_text())
            if not isinstance(previous, dict) or any(previous.get(key) != value for key, value in {
                "app_id": app_id, "version": version, "sha256": checksum, "revision": sha,
                "result": "unconfirmed", "tv_pin": args.pin,
            }.items()):
                raise ValueError("Pending package metadata mismatch")
        if revision() != sha:
            raise ValueError("Checkout changed during packaging")
        before = installed_version(args.host, app_id)
        if (before == version) != bool(args.reinstall_sha256):
            raise ValueError("Same-version replacement requires explicit reinstall authorization")
        if not existing:
            publish(package, pending)
        identity = pending.stat()
        record = dict(app_id=app_id, version=version, revision=sha, sha256=checksum,
                      package_bytes=identity.st_size, result="unconfirmed", tv_pin=args.pin,
                      attempt=secrets.token_hex(16), verification="version_transition")
        publish(record, evidence, replace=True)
        if digest(pending) != checksum or paired_pin() != args.pin:
            raise ValueError("Installation inputs changed")
        if args.reinstall_sha256:
            reinstall(args, pending, record)
            record["verification"] = "installed_and_read_back"
        else:
            command("ares-install", "--device", args.device, pending)
        verify_device(args.device, args.host)
        if installed_version(args.host, app_id) != version or paired_pin() != args.pin:
            raise ValueError("TV did not confirm the requested app version")
        if not os.path.samestat(pending.stat(), identity) or digest(pending) != checksum:
            raise ValueError("Pending package changed")
        record.update(result="verified", verified_at_ns=time.time_ns())
        publish(record, directory / f"receipt-{record['verified_at_ns']}.json")
        pending.unlink()
        evidence.unlink()
        sync_directory(directory)
        print("Verified installed app ID and version")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("apps", nargs="*", default=None, help="App directory names in apps/, or all")
    p.add_argument(
        "--config",
        type=Path,
        default=Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "gway-webos-tv/app-build.json",
    )
    p.add_argument("--output-dir", type=Path)
    p.add_argument(
        "--replace", action="store_true", help="Replace an existing output package atomically"
    )
    p.add_argument(
        "--check", action="store_true", help="Only check the paired TV and developer profile"
    )
    p.add_argument("--install", action="store_true", help="Install the package on the selected TV")
    p.add_argument(
        "--launch", action="store_true", help="Launch and verify the app (requires --install)"
    )
    p.add_argument("--device", default="lab-tv", help="Configured webOS CLI device")
    p.add_argument("--host", help="Current address of the paired TV; required for --install")
    p.add_argument("--reinstall-sha256", help="Authorize only this exact same-version IPK")
    p.add_argument("--reinstall-ipk", type=Path, help="Reuse the approved IPK without rebuilding")
    p.add_argument("--tv-pin", help="Expected paired TV certificate SHA-256 for reinstall")
    args = p.parse_args()
    try:
        if args.reinstall_ipk and not args.reinstall_sha256:
            raise ValueError("--reinstall-ipk requires explicit digest authorization")
        if args.launch and not args.install:
            raise ValueError("--launch requires --install")
        if args.check and (args.install or args.launch):
            raise ValueError("--check cannot be combined with --install or --launch")
        if (args.install or args.check) and not args.host:
            raise ValueError("--check and --install require --host for pinned TV verification")
        if args.check and (args.reinstall_sha256 is not None or args.tv_pin is not None):
            raise ValueError("Reinstall cannot be combined with --check")
        if args.check:
            verify_device(args.device, args.host)
            return 0
        selected = args.apps or ["remote-test"]
        if "all" in selected:
            if len(selected) != 1:
                raise ValueError("all cannot be combined with app names")
            selected = discover_apps()
        if len(set(selected)) != len(selected):
            raise ValueError("Duplicate app selection")
        if args.launch and len(selected) != 1:
            raise ValueError("--launch requires exactly one selected app")
        if args.reinstall_sha256 is not None or args.tv_pin is not None:
            if (not args.install or len(selected) != 1 or not all(
                    re.fullmatch("[0-9a-f]{64}", value or "")
                    for value in (args.reinstall_sha256, args.tv_pin))):
                raise ValueError("Reinstall requires one app, --install, exact IPK digest and TV pin")
        if args.install:
            args.pin = paired_pin()
            if args.tv_pin and args.tv_pin != args.pin:
                raise ValueError("Unauthorized TV identity")
            verify_device(args.device, args.host)
        sha = revision() if args.install else None
        for app in selected:
            if not APP_NAME.fullmatch(app):
                raise ValueError("Use an app directory name from apps/")
            source = ROOT / "apps" / app
            manifest, meta = load_manifest(source)
            app_id, version = meta["id"], meta["version"]
            with tempfile.TemporaryDirectory(prefix="gway-webos-build-") as temporary:
                root = Path(temporary)
                if args.reinstall_ipk:
                    if args.output_dir or args.replace:
                        raise ValueError("Cannot publish an existing reinstall input")
                    package = args.reinstall_ipk
                    if package.name != f"{app_id}_{version}_all.ipk":
                        raise ValueError("Unexpected reinstall package name")
                    if package.resolve().is_relative_to(
                        Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
                        / "gway-webos-tv" / "installs"
                    ):
                        raise ValueError("Use a separately retained package")
                    install_package(args, package, app_id, version, sha)
                else:
                    staged = root / "app"
                    stage_app(source, staged, manifest, args.config)
                    command("ares-package", "-o", root, staged)
                    package = root / f"{app_id}_{version}_all.ipk"
                    digest(package)
                    if not args.install or args.output_dir is not None:
                        destination = (args.output_dir or ROOT / "dist/webos-apps") / package.name
                        publish(package, destination, args.replace)
                        print(f"Package: {destination}")
                    if args.install:
                        install_package(args, package, app_id, version, sha)
            if args.launch:
                command("ares-launch", "--device", args.device, app_id)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if tv_status(args.host).get("foreground_app") == app_id:
                        print("Confirmed app in TV foreground")
                        break
                    time.sleep(1)
                else:
                    raise ValueError("TV did not confirm the app in the foreground")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        print(f"tv-app: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    def cancel(signum, frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGHUP, cancel)
    sys.exit(main())
