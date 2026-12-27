"""Provider-local target policy. Never resolve a caller-supplied address or path."""

import json
import os
import re
import stat
from pathlib import Path

from .state import TVError, load_state

TARGET = r"[a-z][a-z0-9-]{0,31}"


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate policy key")
    return result


def select_device(target, action):
    denied = TVError("Target unavailable", code="target_denied")
    try:
        root = Path(os.environ["GWAY_TV_TARGETS"])
        if not root.is_absolute() or root.resolve() != root or not root.is_dir():
            raise denied
        info = root.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise denied
        policy = root / "targets.json"
        if policy.is_symlink() or not policy.is_file():
            raise denied
        info = policy.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 65536:
            raise denied
        config = json.loads(policy.read_bytes(), object_pairs_hook=unique)
        entries = config["targets"]
        pins = set()
        for name, entry in entries.items():
            pin = entry["pin"]
            if (not re.fullmatch(TARGET, name) or name == "targets"
                    or not re.fullmatch("[0-9a-f]{64}", pin) or pin in pins
                    or not isinstance(entry["model"], str) or not entry["model"]
                    or not isinstance(entry["allow"], list)):
                raise denied
            pins.add(pin)
        name = config["default"] if target is None else target
        entry = entries[name]
        if action not in entry["allow"]:
            raise denied
        path = root / (name + ".json")
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise denied
    except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        raise denied from None
    device = load_state(path)
    if device.fingerprint != entry["pin"] or device.model != entry["model"]:
        raise TVError("Target identity mismatch", code="tv_identity_mismatch")
    return device
