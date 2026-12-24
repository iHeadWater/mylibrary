"""Isolated mobile video installer. Verify this file before running -I -S."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile, ZipInfo

REVISION = "ce67a7af9896742c77a31b122401e1932fea7f83"
EXPECTED = "08e5145187b2eefea9a903dbdfee7dbcf01ae8e97f8a35cac2092327f844bd73"
PREFIX = f"mylibrary-{REVISION}/"
SKILL = "integrations/daoyuan/mylibrary-video/SKILL.md"
MEMBERS = (
    "LICENSE",
    SKILL,
    "scripts/hermes_video_preflight.py",
    "hydrolitagent/__init__.py",
    "hydrolitagent/_config.py",
    "hydrolitagent/literature/__init__.py",
    *(
        f"hydrolitagent/daoyuan/{name}.py"
        for name in ("__init__", "entry", "drive", "media", "notes", "workflow")
    ),
    *(
        f"hydrolitagent/literature/video_notes/{name}.py"
        for name in ("__init__", "naming", "subs")
    ),
    *(
        f"hydrolitagent/topics/{name}.py"
        for name in (
            "__init__",
            "catalog",
            "cli",
            "config",
            "publish",
            "render",
            "scan",
            "search",
            "vault",
        )
    ),
)


def download(url, limit):
    with urlopen(url, timeout=60) as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError
    return content


def sources(data):
    with ZipFile(io.BytesIO(data)) as source:
        files = {}
        for path in MEMBERS:
            with source.open(PREFIX + path) as f:
                files[path] = f.read(256 * 1024 + 1)
            if len(files[path]) > 256 * 1024:
                raise ValueError
        return files


def digest(files):
    hashes = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def build(data, path, expected):
    files = sources(data)
    if digest(files) != expected:
        raise ValueError
    files["scripts/__init__.py"] = b""
    files["__main__.py"] = (
        b"from hydrolitagent.daoyuan.entry import main\nraise SystemExit(main())\n"
    )
    files["SKILL.md"] = files.pop(SKILL)
    with ZipFile(path, "x") as z:
        for key, value in files.items():
            z.writestr(ZipInfo(key), value)


def main():
    e = os.environ
    if not (
        e.get("HERMES_HOME") == "/opt/data/profiles/daoyuan"
        and e.get("HERMES_SESSION_PROFILE") == "daoyuan"
        and e.get("HERMES_PROFILE", "") in ("", "daoyuan")
        and e.get("HERMES_SESSION_PLATFORM") == "feishu"
        and e.get("HERMES_SESSION_CHAT_TYPE") == "dm"
    ):
        print('{"ok":false,"error":"DAOYUAN_DM_REQUIRED"}')
        return 2
    if (
        sys.version_info < (3, 12)
        or sys.argv[1:3] != ["install", "--my-drive"]
        or len(sys.argv) != 5
        or sys.argv[3] != "--drive"
    ):
        print('{"ok":false,"error":"EXPECTED_INSTALL"}')
        return 2
    try:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "app.zip"
            data = download(
                "https://codeload.github.com/iHeadWater/mylibrary/zip/" + REVISION,
                16 * 1024 * 1024,
            )
            build(data, target, EXPECTED)
            return subprocess.call(
                [sys.executable, "-I", "-S", str(target), *sys.argv[1:]]
            )
    except (BadZipFile, KeyError, OSError, ValueError, EOFError, RuntimeError):
        print('{"ok":false,"error":"DOWNLOAD_OR_CHECKSUM_FAILED"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
