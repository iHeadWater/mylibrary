"""Isolated Daoyuan video and read-only topics installer. Verify this file before running -I -S."""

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

REVISION = "4136a5ade3fa82b03ff0b9a867eb04a701d430e5"
EXPECTED = "fc1b15ba3cb05621ab0f319d954c9542f64990dfcd3fe6b5b280694c368d9b4f"
PREFIX = f"mylibrary-{REVISION}/"
SKILL = "integrations/daoyuan/mylibrary-video/SKILL.md"
MEMBERS = (
    "LICENSE",
    SKILL,
    "integrations/daoyuan/mylibrary-topic-manage/SKILL.md",
    "integrations/daoyuan/mylibrary-vision/__init__.py",
    "integrations/daoyuan/mylibrary-vision/plugin.yaml",
    "scripts/hermes_video_preflight.py",
    "hydrolitagent/__init__.py",
    "hydrolitagent/_config.py",
    "hydrolitagent/literature/__init__.py",
    *(
        f"hydrolitagent/daoyuan/{name}.py"
        for name in (
            "__init__",
            "entry",
            "drive",
            "media",
            "local_video",
            "cloud_video",
            "notes",
            "workflow",
            "contract",
            "remote",
            "delivery",
            "creation",
            "query",
        )
    ),
    *(
        f"hydrolitagent/literature/video_notes/{name}.py"
        for name in ("__init__", "naming", "subs", "local", "online")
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


TOPICS_REVISION = "2a724f81f5e9bb1c6e0678bc7ba29edfd7130c6e"
TOPICS_EXPECTED = "c4cc0eb6f91060b9f4fc6ce807a870f921ea7c04a0b4b930f2b2d76dcea8fd70"
TOPICS_PREFIX = f"mylibrary-{TOPICS_REVISION}/"
TOPICS_SKILL = "integrations/daoyuan/mylibrary-topics/SKILL.md"
TOPICS_MEMBERS = (
    TOPICS_SKILL,
    "hydrolitagent/daoyuan/query.py",
    *(
        name
        for name in MEMBERS
        if name.startswith("hydrolitagent/topics/")
        or name
        in (
            "LICENSE",
            "scripts/hermes_video_preflight.py",
            "hydrolitagent/__init__.py",
            "hydrolitagent/_config.py",
            "hydrolitagent/daoyuan/__init__.py",
            "hydrolitagent/daoyuan/entry.py",
            "hydrolitagent/daoyuan/drive.py",
        )
    ),
)


def download(url, limit):
    with urlopen(url, timeout=60) as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise ValueError
    return content


def sources(data, *, topics=False):
    prefix = TOPICS_PREFIX if topics else PREFIX
    with ZipFile(io.BytesIO(data)) as source:
        files = {}
        for path in TOPICS_MEMBERS if topics else MEMBERS:
            with source.open(prefix + path) as f:
                files[path] = f.read(256 * 1024 + 1)
            if len(files[path]) > 256 * 1024:
                raise ValueError
        return files


def digest(files):
    hashes = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def build(data, path, expected, *, topics=False):
    files = sources(data, topics=topics)
    if digest(files) != expected:
        raise ValueError
    files["scripts/__init__.py"] = b""
    files["__main__.py"] = (
        b"from hydrolitagent.daoyuan.entry import main\nraise SystemExit(main())\n"
    )
    if topics:
        files["__main__.py"] = (
            b"from hydrolitagent.daoyuan.entry import main\nraise SystemExit(main(topics=True))\n"
        )
    files["SKILL.md"] = files.pop(TOPICS_SKILL if topics else SKILL)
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
    installing = len(sys.argv) == 5 and sys.argv[1] in (
        "install",
        "install-topics",
        "install-vision",
    )
    upgrading = (
        (
            len(sys.argv) == 7
            or (
                len(sys.argv) == 9
                and sys.argv[1] == "upgrade-video"
                and sys.argv[7] == "--reviewed-video-sha256"
            )
        )
        and sys.argv[1] in ("upgrade-app", "upgrade-video")
        and sys.argv[5] == "--keep-manage-sha256"
    )
    if (
        sys.version_info < (3, 12)
        or not (installing or upgrading)
        or sys.argv[2:4] != ["--my-drive", "--drive"]
    ):
        print('{"ok":false,"error":"EXPECTED_INSTALL"}')
        return 2
    topics = sys.argv[1] == "install-topics"
    revision = TOPICS_REVISION if topics else REVISION
    try:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "app.zip"
            data = download(
                "https://codeload.github.com/iHeadWater/mylibrary/zip/" + revision,
                16 * 1024 * 1024,
            )
            build(data, target, TOPICS_EXPECTED if topics else EXPECTED, topics=topics)
            return subprocess.call(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(target),
                    "install" if topics else sys.argv[1],
                    *sys.argv[2:],
                ]
            )
    except (BadZipFile, KeyError, OSError, ValueError, EOFError, RuntimeError):
        print('{"ok":false,"error":"DOWNLOAD_OR_CHECKSUM_FAILED"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
