"""Read-only preflight for MyOpenClaw's default Hermes. Python 3.12+, no dependencies.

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


def require_owner():
    get = os.environ.get
    user = get("HERMES_SESSION_USER_ID", "")
    owner = get("HYDROLITAGENT_CAPTURE_OWNER", "")
    if not owner:
        uid = get("LARK_USER_OPEN_ID", "")
        if re.fullmatch(r"ou_[a-zA-Z0-9_-]+", uid):
            owner = "feishu:" + uid
    if not (
        user
        and owner == "feishu:" + user
        and get("HERMES_SESSION_PLATFORM") == "feishu"
        and get("HERMES_SESSION_CHAT_TYPE") == "dm"
        and get("HERMES_HOME") == "/opt/data"
        and get("HERMES_SESSION_PROFILE", "") in ("", "default")
        and get("HERMES_SESSION_MESSAGE_ID")
        and get("HERMES_SESSION_CHAT_ID")
    ):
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


def inspect_drive(remote, *, progress=None):
    if progress is None:
        progress = {}
    progress.update(status="not_verified", write_verified=False, failed_at="selection")
    # Only an existing named remote. Reject connection strings and absolute paths.
    name, sep, folder = remote.partition(":")
    if name != "gdrive" or not sep or (folder and not safe_path(folder)):
        raise Problem("INVALID_DRIVE")
    base = remote + ("/" if folder else "")

    def read(rel, limit):
        # rclone cat on a directory would concatenate its entire subtree.
        stat = json.loads(rclone("lsjson", "--stat", base + rel))
        if not isinstance(stat, dict) or stat.get("IsDir") is not False:
            raise Problem("INVALID_METADATA")
        size = stat.get("Size")
        if type(size) is not int or not 0 <= size <= limit:
            raise Problem("INVALID_METADATA_SIZE")
        data = rclone("cat", "--count", str(limit + 1), base + rel)
        if len(data) != size:
            raise Problem("METADATA_CHANGED")
        return data.decode("utf-8-sig")

    progress["failed_at"] = "vault_marker"
    marker = json.loads(rclone("lsjson", "--stat", base + ".obsidian"))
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
        if args.drive is not None:
            report["drive"] = inspect_drive(args.drive, progress=report["drive"])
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
