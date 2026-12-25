"""PC and gateway share public video identity, safe watch URLs and caption evidence.

Only a canonical URL goes to the metadata adapter. Signed caption URLs are
short-lived inputs and never part of a returned note or a persisted job.
"""

from __future__ import annotations

import http.client
import math
import re
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

from . import subs

YOUTUBE = re.compile(r"youtube-([A-Za-z0-9_-]{11})")
BV = re.compile(r"BV[A-Za-z0-9]{10}")
MAX_DURATION = 7200
MAX_TEXT = 500_000
MAX_TRACK = 2 * 1024**2


class SourceError(ValueError):
    """Only the error code is safe to display."""


def identify(raw: str) -> str:
    if (
        not isinstance(raw, str)
        or len(raw) > 2048
        or re.search(r"[\s\x00-\x1f\x7f\\]", raw)
    ):
        raise SourceError("INVALID_LINK")
    if BV.fullmatch(raw):
        return raw
    try:
        url = urlsplit(raw)
        args = parse_qs(url.query, keep_blank_values=True, max_num_fields=64)
    except ValueError:
        raise SourceError("INVALID_LINK") from None
    if url.scheme != "https":
        raise SourceError("INVALID_LINK")
    host = url.netloc.lower()
    if host in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
        match = re.fullmatch(r"/video/(BV[A-Za-z0-9]{10})/?", url.path)
        if match and args.get("p", ["1"]) == ["1"]:
            return match[1]
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
        if host != "youtu.be" and url.path == "/watch":
            values = args.get("v", [])
            if len(values) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{11}", values[0]):
                return "youtube-" + values[0]
        elif "v" not in args:
            prefix = "/" if host == "youtu.be" else "/shorts/"
            match = re.fullmatch(prefix + r"([A-Za-z0-9_-]{11})/?", url.path)
            if match:
                return "youtube-" + match[1]
    raise SourceError("INVALID_LINK")


def platform(key: str) -> str:
    if YOUTUBE.fullmatch(key):
        return "youtube"
    if BV.fullmatch(key):
        return "bilibili"
    raise SourceError("INVALID_LINK")


def watch_url(key: str, second: int | None = None) -> str:
    if platform(key) == "youtube":
        url = "https://www.youtube.com/watch?v=" + key.removeprefix("youtube-")
        return url if second is None else f"{url}&t={second}s"
    url = f"https://www.bilibili.com/video/{key}/"
    return url if second is None else f"{url}?t={second}"


def youtube_link(key: str) -> str:
    """Path-based link stays clickable after the mobile reader strips query strings."""
    match = YOUTUBE.fullmatch(key)
    if not match:
        raise SourceError("INVALID_LINK")
    return "https://youtu.be/" + match[1]


def metadata_args(key: str) -> tuple[str, ...]:
    # Only inspect metadata. No media, manifests, cookies, remote JS or postprocessing.
    extra = (
        ("--extractor-args", "youtube:skip=hls,dash,translated_subs")
        if platform(key) == "youtube"
        else ("--write-subs",)
    )
    return (
        "--simulate",
        "--skip-download",
        "--no-check-formats",
        "--no-js-runtimes",
        "--no-remote-components",
        "--ignore-no-formats-error",
        *extra,
        "--dump-single-json",
    )


def check_access(key: str, meta: dict, message: str = "") -> None:
    """Inspect extractor diagnostics, never subtitles or the video description."""
    if not YOUTUBE.fullmatch(key):
        return
    fields = (
        "error",
        "reason",
        "message",
        "messages",
        "status",
        "error_message",
        "playability_status",
        "playabilityStatus",
    )
    text = " ".join([message, *(str(meta.get(k, "")) for k in fields)])
    # Some blocked responses use the interstitial as the entire title.
    title = str(meta.get("title", "")).lower().replace("’", "'")
    if title.startswith("sign in to confirm"):
        text += " " + title
    text = " ".join(text.lower().replace("’", "'").split())
    if re.search(r"sign in to confirm (?:you're|you are) not a bot", text):
        raise SourceError("YOUTUBE_BOT_CHECK")
    age = meta.get("age_limit")
    if (
        meta.get("availability") in ("needs_auth", "subscriber_only", "premium_only")
        or (type(age) in (int, float) and age >= 18)
        or re.search(
            r"sign in|log[ -]?in required|login_required|age[ _-]restrict|"
            r"confirm your age|age verification|members.only|requires authentication",
            text,
        )
    ):
        raise SourceError("YOUTUBE_AUTH_REQUIRED")


def check_duration(value, max_seconds: float | None) -> None:
    if type(value) not in (int, float) or not 0 < value < math.inf:
        raise SourceError("METADATA_DURATION_UNKNOWN")
    if max_seconds is not None and value > max_seconds:
        raise SourceError("UNSUPPORTED_DURATION")


def check_metadata(key: str, meta: dict) -> None:
    if isinstance(meta, dict):
        check_access(key, meta)
    if (
        not isinstance(meta, dict)
        or meta.get("id") != key.removeprefix("youtube-")
        or meta.get("_type", "video") != "video"
        or meta.get("is_live")
        or meta.get("is_upcoming")
        or meta.get("entries") is not None
        or meta.get("live_status") in ("is_live", "is_upcoming", "post_live")
        or meta.get("availability") not in (None, "public", "unlisted")
    ):
        raise SourceError("MULTIPART_OR_WRONG_VIDEO")
    if not isinstance(meta.get("title"), str) or not meta["title"].strip():
        raise SourceError("INVALID_METADATA")


def validate(cues, duration):
    if (
        not cues
        or len(cues) > 6000
        or type(duration) not in (float, int)
        or not 0 < duration <= MAX_DURATION
    ):
        raise SourceError("NO_TRANSCRIPT")
    previous = 0
    length = 0
    for row in cues:
        if not (
            previous <= row["start"] < row["end"] <= duration + 3
            and row["text"].strip()
            and len(row["text"]) <= 5500
        ):
            raise SourceError("NO_TRANSCRIPT")
        previous = row["start"]
        length += len(row["text"])
    if not 10 <= length <= MAX_TEXT:
        raise SourceError("NO_TRANSCRIPT")
    return cues


def _timed_text(raw: str, key: str) -> str:
    if (
        not isinstance(raw, str)
        or len(raw) > 16384
        or re.search(r"[\s\x00-\x1f\x7f\\]", raw)
    ):
        return ""
    try:
        url = urlsplit(raw)
        args = parse_qs(url.query, keep_blank_values=True, max_num_fields=128)
        if (
            url.scheme != "https"
            or url.netloc not in ("www.youtube.com", "youtube.com")
            or url.path != "/api/timedtext"
            or url.fragment
            or args.get("v") != [key.removeprefix("youtube-")]
            or args.get("fmt") != ["vtt"]
        ):
            return ""
        with closing(http.client.HTTPSConnection(url.netloc, timeout=12)) as client:
            client.request("GET", url.path + "?" + url.query)
            response = client.getresponse()
            if response.status != 200:
                return ""
            data = response.read(MAX_TRACK + 1)
            if len(data) <= MAX_TRACK:
                return data.decode("utf-8-sig")
    except (ValueError, OSError, http.client.HTTPException):
        pass
    return ""


def _language(language):
    language = language.lower()
    return (
        not language.startswith(("zh", "ai-zh")),
        not language.endswith("-orig"),
        not language.startswith("en"),
    )


def captions(key, meta):
    attempts = 0
    for field, origin in (
        ("subtitles", "平台字幕"),
        ("automatic_captions", "平台自动字幕"),
    ):
        tracks = meta.get(field) or {}
        if not isinstance(tracks, dict):
            continue
        for language in sorted(tracks, key=_language):
            if language in {"danmaku", "live_chat"} or not isinstance(
                tracks[language], list
            ):
                continue
            for track in tracks[language]:
                if not isinstance(track, dict):
                    continue
                text = track.get("data")
                if (
                    not text
                    and track.get("ext") == "vtt"
                    and YOUTUBE.fullmatch(key)
                    and attempts < 4
                ):
                    attempts += 1
                    text = _timed_text(track.get("url"), key)
                if isinstance(text, str) and 0 < len(text) <= MAX_TRACK:
                    cues = subs.parse_vtt(text, rolling=field == "automatic_captions")
                    try:
                        return validate(cues, meta["duration"]), origin
                    except SourceError:
                        continue
    raise SourceError("NO_TRANSCRIPT")


def capture(key, load, *, title=None, subtitles=None):
    """Return bounded, timestamped evidence. Never call a media downloader."""
    url = watch_url(key)
    if subtitles is not None:
        if (
            not isinstance(subtitles, str)
            or len(subtitles) > MAX_TEXT
            or not isinstance(title, str)
            or not title.strip()
        ):
            raise SourceError("NO_TRANSCRIPT")
        cues = subs.parse_vtt(subtitles)
        duration = max((row["end"] for row in cues), default=0)
        validate(cues, duration)
        author, origin = "", "提供的字幕"
    else:
        meta = load(key)
        check_metadata(key, meta)
        duration = meta.get("duration")
        check_duration(duration, MAX_DURATION)
        title = meta["title"]
        author = meta.get("uploader") or ""
        cues, origin = captions(key, meta)
    return {
        "id": key,
        "title": title.strip(),
        "author": author,
        "origin": origin,
        "platform": platform(key),
        "webpage_url": url,
        "duration": duration,
        "cues": cues,
        "frames": [],
    }
