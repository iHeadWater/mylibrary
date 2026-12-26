"""One narrow request contract for REST and MCP. No caller-supplied job options."""

import math
import re

import anyio

from hydrolitagent.literature.video_notes import download, modes, online

from .auth import Client

MAX_REQUEST = 32768
TOOLS = {
    "check_video_environment": ("Check offline video dependencies.", ()),
    "get_video_info": (
        "Read public metadata only, without downloading media.",
        ("url",),
    ),
    "download_video": (
        "Queue a media-only download. Reuse request_id for retries.",
        ("url", "request_id"),
    ),
    "submit_video_job": (
        "Request video notes. Requires separate human approval and authorization.",
        ("url", "request_id", "modes"),
    ),
    "authorize_video_job": (
        "Start an already human-approved job. May incur model costs.",
        ("job", "confirmation"),
    ),
    "get_video_job": ("Read job status and consent requirements.", ("job",)),
    "read_video_preview": (
        "Read a page of Markdown using the previous next offset.",
        ("job", "offset", "mode"),
    ),
    "read_video_image": ("Read one preview JPEG by 1-based index.", ("job", "image", "mode")),
    "cancel_video_job": ("Cancel this client's job.", ("job",)),
}
APPROVE = "relay_approve"
FIELDS = {
    "mode": {"type": "string", "enum": list(modes.NAMES)},
    "modes": {"type": "array", "minItems": 1, "maxItems": 3,
              "items": {"type": "string", "enum": list(modes.NAMES)}},
    "url": {"type": "string", "minLength": 1, "maxLength": 2048},
    "job": {"type": "string", "pattern": "^[a-zA-Z0-9_-]{1,128}$"},
    "request_id": {"type": "string", "pattern": "^[a-zA-Z0-9_.:-]{1,128}$"},
    "event_id": {"type": "string", "pattern": "^[a-zA-Z0-9_.:-]{1,128}$"},
    "confirmation": {"type": "string", "minLength": 1, "maxLength": 512},
    "offset": {"type": "integer", "minimum": 0},
    "image": {"type": "integer", "minimum": 1},
}


def error(code):
    return {"ok": False, "error": code}


def safe_code(exc):
    from .errors import VideoError

    if isinstance(exc, (VideoError, online.SourceError)) and re.fullmatch(
        "[A-Z][A-Z0-9_]{1,80}", str(exc)
    ):
        return str(exc)
    return "VIDEO_ERROR"


def _valid(name, args):
    if not isinstance(args, dict):
        return False
    fields = ("job", "confirmation", "event_id") if name == APPROVE else TOOLS[name][1]
    if args.keys() - set(fields) or set(fields) - args.keys() - {"offset", "mode", "modes"}:
        return False
    for field, value in args.items():
        spec = FIELDS[field]
        if field == "modes":
            if (not isinstance(value, list) or not 1 <= len(value) <= 3
                    or any(m not in modes.NAMES for m in value)):
                return False
        elif field == "mode":
            if value not in modes.NAMES:
                return False
        elif spec["type"] == "integer":
            if type(value) is not int or not spec["minimum"] <= value <= 2**31 - 1:
                return False
        elif not isinstance(value, str) or not value.isprintable() or not value.strip():
            return False
        elif "pattern" in spec:
            if not re.fullmatch(spec["pattern"], value):
                return False
        elif len(value) > spec["maxLength"]:
            return False
    return True


def _info(key):
    meta = download.metadata(key)
    online.check_metadata(key, meta)
    duration = meta.get("duration")
    if (
        type(duration) not in (int, float)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        duration = None
    return {
        "id": key,
        "platform": online.platform(key),
        "url": online.watch_url(key),
        "title": meta["title"][:512],
        "uploader": meta["uploader"][:256]
        if isinstance(meta.get("uploader"), str)
        else "",
        "duration": duration,
    }


def _environment():
    # Only publish capabilities and version labels, never paths or proxy settings.
    data = download.diagnostics()
    public = {key: bool(data.get(key)) for key in ("ok", "ffmpeg", "ffprobe")}
    for key in ("yt_dlp", "js_runtime", "yt_dlp_ejs"):
        value = data.get(key)
        public[key] = (
            value
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._+-]{1,64}", value)
            else None
        )
    public["errors"] = [
        s
        for s in data.get("errors", [])
        if isinstance(s, str) and re.fullmatch("[A-Z][A-Z0-9_]{1,80}", s)
    ]
    return public


class VideoAPI:
    def __init__(self, jobs):
        self.jobs = jobs
        self.metadata_limit = anyio.CapacityLimiter(2)

    async def call(self, client: Client, name: str, args: dict, *, http_approval=False):
        if name == APPROVE:
            if not http_approval or not client.relay:
                return error("FORBIDDEN")
        elif name not in TOOLS:
            return error("INVALID_REQUEST")
        if not _valid(name, args):
            return error("INVALID_REQUEST")
        try:
            return await anyio.to_thread.run_sync(
                self._execute,
                client.name,
                name,
                args,
                limiter=self.metadata_limit
                if name in ("get_video_info", "check_video_environment")
                else None,
            )
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - public requests get safe codes only
            return error(safe_code(exc))

    def _execute(self, client, name, args):
        if name == "check_video_environment":
            return _environment()
        if name == "get_video_info":
            return _info(online.identify(args["url"]))
        if name in ("download_video", "submit_video_job"):
            return self.jobs.submit(
                client=client,
                request_id=args["request_id"],
                url=online.watch_url(online.identify(args["url"])),
                kind="download" if name == "download_video" else "video",
                **({"modes": args["modes"]} if "modes" in args else {}),
            )
        if name == APPROVE:
            if args["event_id"] in (args["confirmation"], args["job"]):
                return error("INVALID_REQUEST")
            return self.jobs.approve(client=client, via="relay", **args)
        if name == "authorize_video_job":
            return self.jobs.authorize(client=client, **args)
        if name == "get_video_job":
            return self.jobs.get(client=client, **args)
        if name == "read_video_preview":
            return self.jobs.preview(client=client, **args)
        if name == "read_video_image":
            return self.jobs.image(client=client, **args)
        if name == "cancel_video_job":
            return self.jobs.cancel(client=client, **args)
        return error("INVALID_REQUEST")
