import hashlib
import json
import re

from hydrolitagent.common import Problem, clean
from hydrolitagent.literature.video_notes import modes
from hydrolitagent.literature.video_notes.online import BV, YOUTUBE

MIB = 1024**2
MAX_FILE = 2 * 1024 * MIB
MAX_ASSET = 4 * MIB
MAX_JSON = MIB
LEGACY_VERSION = "3d791f3.1"
VERSION = "3d791f3.2"
JOB = re.compile("[0-9a-f]{20}")
HASH = re.compile("[0-9a-f]{64}")
FRAME = re.compile(r"f[0-9]{4}\.jpg")
ITEM = re.compile("[A-Z0-9]{8}")


def valid_spec(spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("id"), str):
        return False
    key = spec["id"]
    if "modes" in spec:
        try:
            if (spec.get("kind") not in ("video", "file")
                    or list(modes.normalize(spec["modes"])) != spec["modes"]):
                return False
        except ValueError:
            return False
        spec = {k: v for k, v in spec.items() if k != "modes"}
    match spec.get("kind"):
        case "video":
            return set(spec) == {"id", "kind"} and bool(
                BV.fullmatch(key) or YOUTUBE.fullmatch(key)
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


def video_modes(spec):
    return spec.get("modes", ["lecture"])


def _check_part(names, timeline):
    if not (
        names[:2] == ["note.md", "transcript.json"]
        and len(names) > 2
        and all(FRAME.fullmatch(name) for name in names[2:])
        and isinstance(timeline, list)
        and 1 <= len(timeline) <= 200
        and all(
            type(item["second"]) is int
            and 0 <= item["second"] <= 12 * 3600
            and clean(item["title"], 160)
            for item in timeline
        )
    ):
        raise ValueError


def select_variant(info, mode=None):
    """Project verified flat node assets into one note's local file names."""
    if info["kind"] == "brief":
        if mode is not None:
            raise Problem("INVALID_REQUEST")
        return info
    if "variants" not in info:
        if mode is not None and mode != info.get("mode", "lecture"):
            raise Problem("INVALID_REQUEST")
        return info
    start = 0
    for part in info["variants"]:
        stop = start + part["count"]
        if mode is None or part["mode"] == mode:
            prefix = part["mode"] + "-"
            rows = [dict(row, name=row["name"].removeprefix(prefix))
                    for row in info["files"][start:stop]]
            return dict(info, mode=part["mode"], offset=start,
                        timeline=part["timeline"], files=rows)
        start = stop
    raise Problem("INVALID_REQUEST")


def validate_manifest(spec, info):
    """Remote names never become paths. Derive destinations from the job."""
    try:
        rows = info["files"]
        names = [row["name"] for row in rows]
        if not (
            (info["version"] == VERSION or
             (info["version"] == LEGACY_VERSION and "modes" not in spec))
            and info["id"] == spec["id"]
            and info["kind"] == spec["kind"]
            and clean(info["title"], 240)
            and len(set(names)) == len(rows)
            and len(rows) <= 2002
            and all(
                type(row["bytes"]) is int
                and 0 < row["bytes"] <= MAX_ASSET
                and HASH.fullmatch(row["sha256"])
                and re.fullmatch("[0-9a-f]{32}", row["md5"])
                for row in rows
            )
            and sum(row["bytes"] for row in rows) <= 512 * MIB
        ):
            raise ValueError
        if not valid_spec(spec):
            raise ValueError
        if spec["kind"] == "brief":
            if names != ["card_brief.md", "brief.json"] or "variants" in info or "mode" in info:
                raise ValueError
        elif len(video_modes(spec)) == 1:
            if "variants" in info or info.get("mode", "lecture") != video_modes(spec)[0]:
                raise ValueError
            _check_part(names, info["timeline"])
        else:
            if ("mode" in info or not isinstance(info["variants"], list)
                    or [part["mode"] for part in info["variants"]] != video_modes(spec)):
                raise ValueError
            start = 0
            for part in info["variants"]:
                prefix = part["mode"] + "-"
                if type(part["count"]) is not int or part["count"] < 3:
                    raise ValueError
                end = start + part["count"]
                group = names[start:end]
                if not all(isinstance(n, str) and n.startswith(prefix) for n in group):
                    raise ValueError
                _check_part([n.removeprefix(prefix) for n in group], part["timeline"])
                start = end
            if start != len(names):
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
