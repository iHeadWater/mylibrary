"""Isolated app. Only the verified install step accepts a vault location."""

import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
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


# Only replace the previously published Linux video bundle and skill.
OLD_VIDEO_APP = "81a68497c712c1554b1f412792e5b6b8c951656350bd9c3003fc275f998c9f6b"
OLD_VIDEO_SKILL = "41e30de01aa2311487dad6cc079552087cabddb5ca5ad720bbb2d0b35ee31c9a"


PREVIOUS_BATCH_APP = "4b7409fc0531c8107bb2d5d894498a3b8a310fb3ae7a9981d7979558325ae0ef"
MANAGE_TEMPLATE = "integrations/daoyuan/mylibrary-topic-manage/SKILL.md"
PREVIOUS_PREVIEW_APP = (
    "45e1027881f8a48b65cc6063fa360ffeb801f3f6ba404346f34ee5122076577e"
)
PREVIOUS_CREATE_APP = "ba1b8bc82508fec876f8c9a4014e6152fcb8100807cd68ae48808784cdba964e"
PREVIOUS_MANAGE_SKILL = (
    "51003c8758d753e83eaf25ed25b5a6e379aa237721dfc4da4733e0ee1f236d1b"
)


def replace_file(path, data, expected):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "new"
        staged.write_bytes(data)
        if (
            path.resolve() != path
            or not path.is_file()
            or path.read_bytes() != expected
        ):
            raise Problem("INSTALL_CONFLICT")
        os.replace(staged, path)


def install_skill(target, data, previous):
    if previous is not None:
        replace_file(target, data, previous)
        return
    if target.resolve() != target or target.parent.exists():
        raise Problem("SKILL_CONFLICT")
    skills = target.parent.parent
    skills.mkdir(exist_ok=True)
    # Publish the entire new directory so an interruption cannot leave it empty.
    with tempfile.TemporaryDirectory(dir=skills) as tmp:
        staged = Path(tmp) / "skill"
        staged.mkdir()
        (staged / "SKILL.md").write_bytes(data)
        try:
            staged.rename(target.parent)
        except OSError:
            raise Problem("SKILL_CONFLICT") from None


def verified_installation(root, settings, *, topics):
    if not topics:
        from . import media
    if not root.is_dir() or root.is_symlink():
        raise Problem("INSTALL_CONFLICT")
    for name in ("app.zip", "settings.json", "yt_dlp.whl", "state"):
        if (root / name).is_symlink():
            raise Problem("UNSAFE_PATH")
    if (
        read_settings(root) != settings
        or (not topics and not (root / "state").is_dir())
        or not (root / "app.zip").is_file()
        or (
            not topics
            and (
                not (root / "yt_dlp.whl").is_file()
                or hashlib.sha256((root / "yt_dlp.whl").read_bytes()).hexdigest()
                != media.WHEEL_SHA
            )
        )
    ):
        raise Problem("INSTALL_CONFLICT")
    return (root / "app.zip").read_bytes()


def upgrade_app(home, root, settings, keep_digest):
    """Upgrade a known bundle without installing, trusting or changing a local skill."""
    if not root.is_dir() or not (root / "state").is_dir():
        raise Problem("INSTALL_CONFLICT")
    lock_path = root / "state" / "lock"
    if lock_path.resolve() != lock_path:
        raise Problem("UNSAFE_PATH")
    target = Path(sys.argv[0]).read_bytes()
    with closing(sqlite3.connect(lock_path, timeout=1)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        current = verified_installation(root, settings, topics=False)
        if current != target and hashlib.sha256(current).hexdigest() not in (
            PREVIOUS_PREVIEW_APP,
            PREVIOUS_BATCH_APP,
        ):
            raise Problem("INSTALL_CONFLICT")
        # Only parse a verified previous release. Both shipped templates must
        # remain byte-identical, even when the installed management skill differs.
        with ZipFile(io.BytesIO(current)) as old, ZipFile(io.BytesIO(target)) as new:
            for name, template in (
                (root.name, "SKILL.md"),
                ("mylibrary-topic-manage", MANAGE_TEMPLATE),
            ):
                path = home / "skills" / name / "SKILL.md"
                if (
                    old.read(template) != new.read(template)
                    or path.resolve() != path
                    or not path.is_file()
                    or not 0 < path.stat().st_size <= 65536
                ):
                    raise Problem("SKILL_CONFLICT")
                actual = hashlib.sha256(path.read_bytes()).hexdigest()
                expected = (
                    keep_digest
                    if template == MANAGE_TEMPLATE
                    else hashlib.sha256(new.read(template)).hexdigest()
                )
                if actual != expected:
                    raise Problem("SKILL_CONFLICT")
        if current != target:
            replace_file(root / "app.zip", target, current)
    return {
        "app_sha256": hashlib.sha256(target).hexdigest(),
        "kept_manage_sha256": keep_digest,
    }


def install(home, root, settings, *, topics):
    if not topics:
        from . import media
    app = Path(sys.argv[0]).resolve()
    with ZipFile(app) as archive:
        skills = {root.name: archive.read("SKILL.md")}
        if not topics:
            skills["mylibrary-topic-manage"] = archive.read(MANAGE_TEMPLATE)
    updates = {}
    for name, data in skills.items():
        target = home / "skills" / name / "SKILL.md"
        if target.resolve() != target or (
            target.parent.exists() and (not target.is_file() or not root.exists())
        ):
            raise Problem("SKILL_CONFLICT")
        previous = None
        if target.exists():
            previous = target.read_bytes()
            if previous == data:
                continue
            allowed = {
                "mylibrary-video": OLD_VIDEO_SKILL,
                "mylibrary-topic-manage": PREVIOUS_MANAGE_SKILL,
            }
            if hashlib.sha256(previous).hexdigest() != allowed.get(name):
                raise Problem("SKILL_CONFLICT")
        updates[target] = (data, previous)
    if root.exists():
        current = verified_installation(root, settings, topics=topics)
        if current != app.read_bytes():
            if topics or hashlib.sha256(current).hexdigest() not in (
                OLD_VIDEO_APP,
                PREVIOUS_CREATE_APP,
                PREVIOUS_PREVIEW_APP,
                PREVIOUS_BATCH_APP,
            ):
                raise Problem("INSTALL_CONFLICT")
            if (root / "state" / "lock").is_symlink():
                raise Problem("UNSAFE_PATH")
            with closing(sqlite3.connect(root / "state" / "lock", timeout=1)) as lock:
                lock.execute("BEGIN IMMEDIATE")
                replace_file(root / "app.zip", app.read_bytes(), current)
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
    for target, (data, previous) in updates.items():
        install_skill(target, data, previous)


def dispatch(args, *, topics=False):
    auth.require_owner()
    home = Path(auth.PROFILE_HOME)
    root = home / ("mylibrary-topics" if topics else "mylibrary-video")
    if topics:
        from . import query
    if home.resolve() != home or root.is_symlink():
        raise Problem("UNSAFE_PATH")
    owner = hashlib.sha256(os.environ["HERMES_SESSION_USER_ID"].encode()).hexdigest()
    upgrading = (
        not topics
        and len(args) == 6
        and args[0] == "upgrade-app"
        and args[4] == "--keep-manage-sha256"
    )
    if args[1:3] == ["--my-drive", "--drive"] and (
        upgrading or (len(args) == 4 and args[0] == "install")
    ):
        drive = Drive(args[3])
        marker = drive.marker()
        if topics:
            listing = query.run(drive, "list", {})
            if not listing["total"]:
                raise Problem("NO_TOPICS")
            result = dict(topic_count=listing["total"], samples=listing["topics"][:3])
        else:
            result = auth.inspect_drive(drive.remote, my_drive=True)
        settings = {"owner": owner, "remote": drive.remote, "marker": marker}
        if upgrading:
            return dict(
                topics=result["topic_count"],
                **upgrade_app(home, root, settings, args[5]),
            )
        install(home, root, settings, topics=topics)
        return dict(
            topics=result["topic_count"],
            samples=result["samples"],
            next="/reload-skills",
        )
    allowed = (
        query.PARAMS
        if topics
        else (
            "create",
            "pending",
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
    verified_marker = drive.marker()
    if verified_marker != settings["marker"]:
        raise Problem("VAULT_CHANGED")
    data = sys.stdin.buffer.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise Problem("INPUT_TOO_LARGE")
    if topics:
        return query.run(drive, args[0], json.loads(data or b"{}"))
    from . import workflow

    return workflow.run(
        root / "state",
        drive,
        args[0],
        json.loads(data),
        verified_marker=verified_marker,
    )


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
