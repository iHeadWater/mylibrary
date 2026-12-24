"""Data contract shared with the remote service. No processing dependencies."""

import hashlib
import json
import re

from hydrolitagent.literature.video_notes import online
from scripts.hermes_video_preflight import Problem, clean

MIB = 1024**2
MAX_FILE = 2 * 1024 * MIB
MAX_ASSET = 4 * MIB
MAX_JSON = MIB
VERSION = "3d791f3.1"
JOB = re.compile("[0-9a-f]{20}")
HASH = re.compile("[0-9a-f]{64}")
FRAME = re.compile(r"f[0-9]{4}\.jpg")
ITEM = re.compile("[A-Z0-9]{8}")


def valid_spec(spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("id"), str):
        return False
    key = spec["id"]
    match spec.get("kind"):
        case "video":
            return set(spec) == {"id", "kind"} and bool(
                online.BV.fullmatch(key) or online.YOUTUBE.fullmatch(key)
            )
        case "file":
            return (
                set(spec) == {"id", "kind", "size", "ext", "title", "sha256"}
                and re.fullmatch("local-[0-9a-f]{10}", key)
                and type(spec["size"]) is int
                and 12 <= spec["size"] <= MAX_FILE
                and spec["ext"] in (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")
                and clean(spec["title"], 240)
                and isinstance(spec["sha256"], str)
                and HASH.fullmatch(spec["sha256"])
            )
        case "brief":
            paper = spec.get("paper")
            return (
                set(spec) == {"id", "kind", "paper", "body"}
                and ITEM.fullmatch(key)
                and isinstance(spec["body"], str)
                and isinstance(paper, dict)
                and isinstance(paper.get("item"), dict)
                and paper["item"].get("item_key") == key
                and isinstance(paper.get("pdf"), dict)
                and not paper["pdf"].keys()
                - {"attachment_key", "sha256", "file_size_bytes"}
            )
    return False


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def identity(value):
    return fingerprint(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    )


def validate_manifest(spec, info):
    """Remote names never become paths. Derive destinations from the job."""
    try:
        rows = info["files"]
        names = [r["name"] for r in rows]
        if not (
            info["version"] == VERSION
            and info["id"] == spec["id"]
            and info["kind"] == spec["kind"]
            and clean(info["title"], 240)
            and len(set(names)) == len(rows)
            and len(rows) <= 2002
            and all(
                type(r["bytes"]) is int
                and 0 < r["bytes"] <= MAX_ASSET
                and HASH.fullmatch(r["sha256"])
                and re.fullmatch("[0-9a-f]{32}", r["md5"])
                for r in rows
            )
            and sum(r["bytes"] for r in rows) <= 512 * MIB
        ):
            raise ValueError
        if spec["kind"] == "brief":
            if names != ["card_brief.md", "brief.json"]:
                raise ValueError
        elif not (
            names[:2] == ["note.md", "transcript.json"]
            and len(names) > 2
            and all(FRAME.fullmatch(name) for name in names[2:])
            and isinstance(info["timeline"], list)
            and 1 <= len(info["timeline"]) <= 200
            and all(
                type(x["second"]) is int
                and 0 <= x["second"] <= online.MAX_DURATION
                and clean(x["title"], 160)
                for x in info["timeline"]
            )
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, IndexError):
        raise Problem("INVALID_MANIFEST") from None
    return info


def verify_asset(row, data):
    if (
        len(data) != row["bytes"]
        or fingerprint(data) != row["sha256"]
        or hashlib.md5(data, usedforsecurity=False).hexdigest() != row["md5"]
    ):
        raise Problem("ASSET_MISMATCH")
    return data
