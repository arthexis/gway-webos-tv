#!/usr/bin/env python3
"""Digest an immutable release payload or separately obtained full TV readback."""

import argparse
import hashlib
import os
from pathlib import Path


def inventory(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected a private payload directory")
    files = {}

    def visit(folder):
        with os.scandir(folder) as entries:
            for entry in entries:
                path = Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    visit(path)
                elif entry.is_file(follow_symlinks=False) and entry.stat().st_nlink == 1:
                    key = path.relative_to(root).as_posix().encode("utf-8")
                    if key in files:
                        raise ValueError("Duplicate payload path")
                    with path.open("rb") as stream:
                        files[key] = hashlib.file_digest(stream, "sha256").digest()
                else:
                    raise ValueError("Unexpected payload entry")

    visit(root)
    if b"appinfo.json" not in files:
        raise ValueError("Missing app metadata")
    digest = hashlib.sha256()
    for key in sorted(files):
        digest.update(key + b"\x00" + files[key])
    return digest.hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    print(inventory(parser.parse_args().root))
