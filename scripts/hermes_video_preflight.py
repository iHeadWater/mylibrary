"""Read-only preflight for MyOpenClaw's dedicated Daoyuan bot. Python 3.12+, no dependencies.

Check the terminal's capabilities, not the parent gateway's credentials. Never
probe a paid endpoint, read note bodies, enumerate remote roots or write a vault.
"""

import argparse
import json
import os
import re
import shutil
import site
import subprocess
import sys
import tomllib
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit


class Problem(Exception):
    """Only static codes from this script are safe to return to the chat."""


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default stderr can contain private paths and raw arguments.
        raise Problem("INVALID_ARGUMENTS")


# Kept self-contained for single-file, isolated (-I -S) execution.
PROFILE_HOME = "/opt/data/profiles/daoyuan"


def daoyuan_profile():
    profiles = (
        os.getenv("HERMES_PROFILE", ""),
        os.getenv("HERMES_SESSION_PROFILE", ""),
    )
    return "daoyuan" in profiles and all(p in ("", "daoyuan") for p in profiles)


def profile_owner():
    """Use only the routed profile's single literal allowlist entry. Never load dotenv."""
    import stat

    home = Path(PROFILE_HOME)
    if (
        os.getenv("HERMES_SESSION_PROFILE") != "daoyuan"
        or os.getenv("HERMES_HOME") != PROFILE_HOME
    ):
        return None
    try:
        if home.resolve() != home:
            return None
        path = home / ".env"
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with open(path, "rb", opener=lambda p, f: os.open(p, f | flags)) as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return None
            data = stream.read(65537)
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
    except (OSError, RuntimeError, UnicodeError):
        return None
    # Hermes splits Unicode lines. Reject unusual boundaries so assignments
    # cannot be hidden in a comment or another variable.
    if len(data) > 65536 or re.search(r"[\x00\v\f\r\x1c-\x1e\x85\u2028\u2029]", text):
        return None

    user = None
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key):
            return None
        # Accept simple literals only. Never expand variables or interpret
        # a line inside a multiline string as an allowlist.
        if value.startswith(("'", '"')):
            if (
                len(value) < 2
                or value[-1] != value[0]
                or value[0] in value[1:-1]
                or "\\" in value
            ):
                return None
            value = value[1:-1]
        if key == "HYDROLITAGENT_CAPTURE_OWNER":
            return None
        if key == "FEISHU_ALLOWED_USERS":
            if user is not None or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
                return None
            user = value
    if user and os.getenv("FEISHU_ALLOWED_USERS", user) == user:
        return "feishu:" + user
    return None


def require_owner():
    get = os.environ.get
    user = get("HERMES_SESSION_USER_ID", "")
    if not (
        re.fullmatch(r"[A-Za-z0-9_-]+", user)
        and get("HERMES_SESSION_PLATFORM") == "feishu"
        and get("HERMES_SESSION_CHAT_TYPE") == "dm"
        and get("HERMES_HOME") == PROFILE_HOME
        and daoyuan_profile()
        and get("HERMES_SESSION_MESSAGE_ID")
        and get("HERMES_SESSION_CHAT_ID")
    ):
        raise Problem("OWNER_DM_REQUIRED")
    owner = get("HYDROLITAGENT_CAPTURE_OWNER")
    if owner is None:
        owner = profile_owner()
    if owner != "feishu:" + user:
        raise Problem("OWNER_DM_REQUIRED")


def python_modules():
    """Look for package files without executing site hooks or importing third-party code.

    Python 3.12/3.13 with -S leaves sys.prefix pointing at the base interpreter.
    Keep the venv symlink intact when locating pyvenv.cfg.
    """
    candidate = Path(sys.executable).parent.parent
    prefix = candidate if (candidate / "pyvenv.cfg").is_file() else Path(sys.prefix)
    dirs = [Path(p) for p in site.getsitepackages([str(prefix)])]
    return {
        "yt_dlp": any(
            (d / "yt_dlp" / "__init__.py").is_file()
            and (d / "yt_dlp" / "__main__.py").is_file()
            for d in dirs
        ),
        "faster_whisper": any(
            (d / "faster_whisper" / "__init__.py").is_file() for d in dirs
        ),
    }


def model_config():
    def has(name):
        return bool(os.getenv(name, "").strip())

    def endpoint(name):
        try:
            value = os.getenv(name, "").strip()
            if any(c.isspace() or c in "?#\\" for c in value):
                return False
            parsed = urlsplit(value)
            if parsed.port == 0:
                return False
            return bool(
                parsed.scheme == "https" and parsed.hostname and parsed.username is None
            )
        except ValueError:
            return False

    mode = os.getenv("VIDEO_NOTES_CLOUD", "").strip().lower() or "auto"
    if mode not in ("auto", "on", "off"):
        mode = "invalid"
    enabled = None if mode == "invalid" else mode != "off"
    cloud = has("DASHSCOPE_API_KEY") and endpoint("DASHSCOPE_BASE_URL")
    native = not has("DASHSCOPE_API_HOST") or endpoint("DASHSCOPE_API_HOST")
    text = has("DEEPSEEK_API_KEY") and (
        not has("DEEPSEEK_BASE_URL") or endpoint("DEEPSEEK_BASE_URL")
    )

    def task(configured, enabled=True):
        return dict(configured=configured, enabled=enabled, verified=False)

    return dict(
        scope="terminal_only",
        cloud_mode=mode,
        dashscope_key_visible=has("DASHSCOPE_API_KEY"),
        dashscope_url_valid=endpoint("DASHSCOPE_BASE_URL"),
        deepseek_key_visible=has("DEEPSEEK_API_KEY"),
        asr=task(cloud and native, enabled),
        vision=task(cloud, enabled),
        text=task(text),
        endpoints_called=False,
    )


def clean(text, limit):
    return (
        isinstance(text, str)
        and 0 < len(text) <= limit
        and text == text.strip()
        and not any(unicodedata.category(c).startswith("C") for c in text)
    )


def safe_path(path):
    return (
        clean(path, 1024)
        and ":" not in path
        and "\\" not in path
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )


def entries(catalog):
    if not (
        isinstance(catalog, dict)
        and type(catalog.get("schema_version")) is int
        and catalog["schema_version"] == 1
        and isinstance(catalog.get("topics"), list)
        and catalog["topics"]
    ):
        raise Problem("INVALID_CATALOG")
    slugs = set()
    paths = set()
    for entry in catalog["topics"]:
        if not isinstance(entry, dict):
            raise Problem("INVALID_CATALOG")
        slug, path = entry.get("slug"), entry.get("path")
        if not (
            clean(slug, 128)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug)
            and clean(entry.get("title"), 240)
            and safe_path(path)
            and entry.get("mapping") == path + "/mapping.toml"
            and slug not in slugs
            and path not in paths
        ):
            raise Problem("INVALID_CATALOG")
        slugs.add(slug)
        paths.add(path)
    return catalog["topics"]


def rclone(*args):
    try:
        return subprocess.run(
            [
                "rclone",
                "--retries",
                "1",
                "--low-level-retries",
                "1",
                "--ask-password=false",
                "--drive-skip-shortcuts",
                *args,
            ],
            check=True,
            timeout=20,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ).stdout
    except FileNotFoundError:
        raise Problem("RCLONE_MISSING") from None
    except (OSError, subprocess.SubprocessError):
        raise Problem("DRIVE_UNAVAILABLE") from None


def drive_flags(remote, my_drive):
    name, sep, folder = remote.partition(":")
    if name != "gdrive" or not sep or (folder and not safe_path(folder)):
        raise Problem("INVALID_DRIVE")
    if my_drive and not folder:
        raise Problem("INVALID_DRIVE")
    return ("--drive-root-folder-id", "root") if my_drive else ()


def inspect_drive(remote, *, progress=None, my_drive=False):
    if progress is None:
        progress = {}
    progress.update(status="not_verified", write_verified=False, failed_at="selection")
    flags = drive_flags(remote, my_drive)
    base = remote + ("" if remote.endswith(":") else "/")

    def probe(command, *args):
        return rclone(command, *flags, *args)

    def read(rel, limit):
        # rclone cat on a directory would concatenate its entire subtree.
        stat = json.loads(probe("lsjson", "--stat", base + rel))
        if not isinstance(stat, dict) or stat.get("IsDir") is not False:
            raise Problem("INVALID_METADATA")
        size = stat.get("Size")
        if type(size) is not int or not 0 <= size <= limit:
            raise Problem("INVALID_METADATA_SIZE")
        data = probe("cat", "--count", str(limit + 1), base + rel)
        if len(data) != size:
            raise Problem("METADATA_CHANGED")
        return data.decode("utf-8-sig")

    progress["failed_at"] = "vault_marker"
    marker = json.loads(probe("lsjson", "--stat", base + ".obsidian"))
    if not isinstance(marker, dict) or marker.get("IsDir") is not True:
        raise Problem("VAULT_MARKER_MISSING")
    progress["failed_at"] = "topic_catalog"
    topics = entries(
        json.loads(read("topics/_generated/_topics.json", 2 * 1024 * 1024))
    )
    progress["failed_at"] = "topic_mapping"
    samples = []
    for t in topics[:3]:
        mapping = tomllib.loads(read(t["mapping"], 128 * 1024))
        if not all(
            isinstance(mapping.get(key), str) and mapping[key].strip() == t[field]
            for key, field in (("topic", "slug"), ("title", "title"))
        ):
            raise Problem("STALE_CATALOG")
        samples.append(dict(slug=t["slug"], title=t["title"]))
    return dict(
        status="sample_verified",
        topic_count=len(topics),
        samples=samples,
        write_verified=False,
    )


def main():
    parser = SafeParser(
        prog="hermes_video_preflight", description=__doc__, allow_abbrev=False
    )
    parser.add_argument("--drive", metavar="gdrive:FOLDER")
    parser.add_argument(
        "--my-drive",
        action="store_true",
        help="Resolve the supplied folder from My Drive for this check only",
    )
    report = {}
    try:
        args = parser.parse_args()
        require_owner()
        report["models"] = model_config()
        try:
            report["python_modules"] = python_modules()
        except OSError:
            raise Problem("MODULE_PROBE_FAILED") from None
        report["tools"] = {
            name: bool(shutil.which(name))
            for name in ("rclone", "ffmpeg", "ffprobe", "yt-dlp")
        }
        report["drive"] = dict(status="not_selected", write_verified=False)
        if args.my_drive and not args.drive:
            raise Problem("INVALID_DRIVE")
        if args.drive is not None:
            report["drive"] = inspect_drive(
                args.drive, progress=report["drive"], my_drive=args.my_drive
            )
    except Problem as exc:
        report["error"] = str(exc)
    except (ValueError, RecursionError):
        report["error"] = "INVALID_METADATA"
    report["ok"] = "error" not in report
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
