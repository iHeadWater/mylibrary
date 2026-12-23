"""Isolated app. Only the verified install step accepts a vault location."""

import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from hydrolitagent.topics.config import TopicsError
from scripts import hermes_video_preflight as auth
from scripts.hermes_video_preflight import Problem

from .drive import Drive


def read_settings(root):
    path = root / "settings.json"
    if path.is_symlink() or not path.is_file():
        raise Problem("INVALID_SETTINGS")
    return json.loads(path.read_bytes())


def install(home, root, settings, *, topics):
    if not topics:
        from . import media
    app = Path(sys.argv[0]).resolve()
    with ZipFile(app) as archive:
        skill = archive.read("SKILL.md")
    target = home / "skills" / root.name / "SKILL.md"
    if target.resolve() != target or (
        target.parent.exists()
        and (not target.is_file() or target.read_bytes() != skill or not root.exists())
    ):
        raise Problem("SKILL_CONFLICT")
    if root.exists():
        for name in ("app.zip", "settings.json", "yt_dlp.whl", "state"):
            if (root / name).is_symlink():
                raise Problem("UNSAFE_PATH")
        if (
            read_settings(root) != settings
            or (not topics and not (root / "state").is_dir())
            or (root / "app.zip").read_bytes() != app.read_bytes()
            or (
                not topics
                and hashlib.sha256((root / "yt_dlp.whl").read_bytes()).hexdigest()
                != media.WHEEL_SHA
            )
        ):
            raise Problem("INSTALL_CONFLICT")
    else:
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            folder = Path(tmp) / "deployment"
            folder.mkdir()
            (folder / "app.zip").write_bytes(app.read_bytes())
            if not topics:
                (folder / "state").mkdir()
                try:
                    with urlopen(media.WHEEL_URL, timeout=60) as stream:
                        wheel = stream.read(4 * 1024 * 1024)
                except OSError:
                    raise Problem("DOWNLOADER_UNAVAILABLE") from None
                if hashlib.sha256(wheel).hexdigest() != media.WHEEL_SHA:
                    raise Problem("DOWNLOADER_CHECKSUM")
                (folder / "yt_dlp.whl").write_bytes(wheel)
            (folder / "settings.json").write_text(json.dumps(settings), encoding="utf8")
            folder.rename(root)
    if not target.exists():
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as f:
            f.write(skill)


def dispatch(args, *, topics=False):
    auth.require_owner()
    home = Path(auth.PROFILE_HOME)
    root = home / ("mylibrary-topics" if topics else "mylibrary-video")
    if topics:
        from . import query
    if home.resolve() != home or root.is_symlink():
        raise Problem("UNSAFE_PATH")
    owner = hashlib.sha256(os.environ["HERMES_SESSION_USER_ID"].encode()).hexdigest()
    if args[:3] == ["install", "--my-drive", "--drive"] and len(args) == 4:
        drive = Drive(args[3])
        marker = drive.marker()
        if topics:
            listing = query.run(drive, "list", {})
            if not listing["total"]:
                raise Problem("NO_TOPICS")
            result = dict(topic_count=listing["total"], samples=listing["topics"][:3])
        else:
            result = auth.inspect_drive(drive.remote, my_drive=True)
        install(
            home,
            root,
            dict(owner=owner, remote=drive.remote, marker=marker),
            topics=topics,
        )
        return dict(
            topics=result["topic_count"],
            samples=result["samples"],
            next="/reload-skills",
        )
    allowed = (
        query.PARAMS
        if topics
        else (
            "fetch",
            "preview",
            "cues",
            "frames",
            "commit",
            "cancel",
            "abandon",
            "read",
        )
    )
    if len(args) != 1 or args[0] not in allowed:
        raise Problem("INVALID_REQUEST")
    settings = read_settings(root)
    if owner != settings["owner"]:
        raise Problem("OWNER_CHANGED")
    drive = Drive(settings["remote"])
    if drive.marker() != settings["marker"]:
        raise Problem("VAULT_CHANGED")
    data = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise Problem("INPUT_TOO_LARGE")
    if topics:
        return query.run(drive, args[0], json.loads(data or b"{}"))
    from . import workflow

    return workflow.run(root / "state", drive, args[0], json.loads(data))


def main(*, topics=False):
    os.umask(0o077)
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = dispatch(sys.argv[1:], topics=topics)
        print(json.dumps(dict(ok=True, **result), ensure_ascii=False))
        return 0
    except Problem as exc:
        error = str(exc)
    except TopicsError as exc:
        error = exc.code
    except sqlite3.OperationalError:
        error = "BUSY"
    except Exception:
        # Paths, API URLs, subprocess output and note contents are private.
        error = "TOPICS_OPERATION_FAILED" if topics else "VIDEO_OPERATION_FAILED"
    print(json.dumps(dict(ok=False, error=error)))
    return 2
