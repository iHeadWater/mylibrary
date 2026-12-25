"""Download one canonical video and publish a verified, reusable local cache."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from contextlib import nullcontext
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from . import _media, _youtube, fmt, online
from ._media import probe_media
from ._youtube import ejs_version, youtube_runtime
from .online import SourceError

MAX_HEIGHT = 720


def diagnostics() -> dict:
    """Offline capability report. Never expose paths, cookies or proxy URLs."""
    runtime = youtube_runtime()
    ejs = ejs_version()
    ytdlp = _youtube.package_version("yt-dlp")
    ffmpeg, ffprobe = bool(shutil.which("ffmpeg")), bool(shutil.which("ffprobe"))
    errors = [
        code
        for ok, code in (
            (ytdlp, "YT_DLP_MISSING"),
            (runtime, "JS_RUNTIME_MISSING"),
            (ejs, "JS_COMPONENT_MISSING"),
            (ffmpeg, "FFMPEG_MISSING"),
            (ffprobe, "FFPROBE_MISSING"),
        )
        if not ok
    ]
    return {
        "ok": not errors,
        "errors": errors,
        "yt_dlp": ytdlp,
        "yt_dlp_ejs": ejs,
        "js_runtime": runtime.split(":", 1)[0] if runtime else None,
        "ffmpeg": ffmpeg,
        "ffprobe": ffprobe,
        "cookies_configured": bool(os.environ.get(_youtube.COOKIES)),
        "proxy_configured": bool(os.environ.get(_youtube.PROXY)),
    }


def _ytdlp() -> list[str]:
    if find_spec("yt_dlp") is None:
        raise SourceError("YT_DLP_MISSING")
    return [sys.executable, "-m", "yt_dlp"]


def video_url(bv: str) -> str:
    return online.watch_url(bv)


def _output(value: str | bytes | None) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value or ""


def _result(key: str, result: subprocess.CompletedProcess) -> dict:
    message = _output(getattr(result, "stderr", None))
    output = _output(result.stdout)
    try:
        data = json.loads(output)
    except (ValueError, RecursionError):
        message += " " + output
        data = None
    online.check_access(key, data if isinstance(data, dict) else {}, message)
    if getattr(result, "returncode", 0) or not isinstance(data, dict):
        detail = message.lower()
        if "max-filesize" in detail:
            raise SourceError("DOWNLOAD_SIZE_EXCEEDED")
        if online.YOUTUBE.fullmatch(key):
            if "proxy" in detail or "tunnel connection failed" in detail:
                raise SourceError("PROXY_UNAVAILABLE")
            if "cookies" in detail and ("invalid" in detail or "netscape" in detail):
                raise SourceError("COOKIES_INVALID")
            if "no supported javascript runtime" in detail:
                raise SourceError("JS_RUNTIME_MISSING")
            if "challenge solver scripts" in detail or "yt-dlp-ejs" in detail:
                raise SourceError("JS_COMPONENT_MISSING")
            raise SourceError("YOUTUBE_UNAVAILABLE")
        raise SourceError("BILIBILI_UNAVAILABLE")
    return data


def _extract(key: str, args: list[str], *, trial: Path | None = None) -> dict:
    url = video_url(key)
    youtube = online.platform(key) == "youtube"
    command = [
        *_ytdlp(),
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-playlist",
        "--no-cache-dir",
        "--no-progress",
        "--encoding",
        "utf-8",
    ]
    settings = (
        _youtube.options(youtube_runtime(), ejs_version())
        if youtube
        else nullcontext((["--no-js-runtimes", "--no-remote-components"], None))
    )
    try:
        with settings as (extra, config):
            command.extend([*extra, *args, url])
            if trial is not None:
                result = _media.trial_download(command, trial, config)
            else:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    input=config,
                    encoding="utf-8",
                    errors="replace",
                    env=_youtube.child_env(),
                    timeout=120 if "--simulate" in args else None,
                    check=False,
                )
            return _result(key, result)
    except subprocess.TimeoutExpired:
        raise SourceError("DOWNLOAD_TIMEOUT") from None
    except subprocess.CalledProcessError as exc:
        # Some adapters use check=True. Do not propagate argv or stderr.
        failure = subprocess.CompletedProcess(
            [], exc.returncode, exc.stdout, exc.stderr
        )
        return _result(key, failure)
    except (OSError, subprocess.SubprocessError):
        raise SourceError(
            "YOUTUBE_UNAVAILABLE" if youtube else "BILIBILI_UNAVAILABLE"
        ) from None


def metadata(key: str) -> dict:
    """Raw metadata for this request only, including short-lived caption URLs."""
    args = [
        "--simulate",
        "--skip-download",
        "--no-check-formats",
        "--ignore-no-formats-error",
        "--dump-single-json",
    ]
    if online.platform(key) == "bilibili":
        args.append("--write-subs")
    return _extract(key, args)


def _has_formats(data: dict) -> bool:
    formats = data.get("formats")
    if not isinstance(formats, list):
        return False
    video = audio = False
    for item in formats:
        if (
            not isinstance(item, dict)
            or item.get("has_drm")
            or item.get("ext") == "mhtml"
        ):
            continue
        url = item.get("url")
        if not isinstance(url, str):
            continue
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in ("https", "http") or not parsed.hostname:
                continue
        except ValueError:
            continue
        height = item.get("height")
        video |= item.get("vcodec") != "none" and (
            height is None or type(height) in (int, float) and 0 < height <= MAX_HEIGHT
        )
        audio |= item.get("acodec") != "none"
    return video and audio


def stable_metadata(key: str, data: dict) -> dict:
    """Allowlist both legacy cached fields and fresh yt-dlp metadata."""
    chapters = []
    raw_chapters = data.get("chapters")
    for chapter in raw_chapters if isinstance(raw_chapters, list) else ():
        if not isinstance(chapter, dict):
            continue
        start = chapter.get("start_time", chapter.get("start"))
        title = chapter.get("title")
        if type(start) in (int, float) and 0 <= start < math.inf:
            chapters.append(
                {
                    "start": round(start, 1),
                    "title": title if isinstance(title, str) else "",
                }
            )
    description = data.get("description")
    uploader = data.get("uploader")
    return {
        "id": key,
        "title": data["title"].strip(),
        "duration": data.get("duration"),
        "uploader": uploader if isinstance(uploader, str) else None,
        "webpage_url": video_url(key),
        "platform": online.platform(key),
        "chapters": chapters,
        "description": description[:500] if isinstance(description, str) else "",
    }


def fetch_meta(bv: str) -> dict:
    """Return safe fields for directory naming before a local run."""
    raw = metadata(bv)
    online.check_metadata(bv, raw)
    if raw.get("duration") is not None:
        online.check_duration(raw["duration"], None)
    elif not _has_formats(raw):
        raise SourceError("METADATA_DURATION_UNKNOWN")
    result = stable_metadata(bv, raw)
    if result["duration"] is None:
        # In-memory evidence for work_for_run. Never trust this flag from disk.
        result["_trial"] = True
    return result


def download_media(
    bv: str, dest: Path, *, max_height: int = MAX_HEIGHT, trial: bool = False
) -> Path:
    """Download to a fresh staging directory, checking the second extraction too."""
    if trial:
        max_height = min(max_height, MAX_HEIGHT)
    template = str(dest.with_suffix("")).replace("%", "%%") + ".%(ext)s"
    args = [
        "--no-simulate",
        "--no-overwrites",
        "--abort-on-unavailable-fragments",
        "--print",
        "after_move:%(.{id,title,availability,age_limit,live_status,is_live,error,reason,message})j",
        "-f",
        f"bv*[height<={max_height}]+ba/b[height<={max_height}]",
        "--merge-output-format",
        "mp4",
        "--remux-video",
        "mp4",
        "-o",
        template,
    ]
    if trial:
        args.extend(("--max-filesize", str(_media.TRIAL_BYTES)))
    actual = _extract(bv, args, trial=dest.parent if trial else None)
    online.check_metadata(bv, actual)
    return dest


def _read_meta(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise SourceError("INVALID_METADATA")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SourceError("INVALID_METADATA") from None
    if not isinstance(data, dict):
        raise SourceError("INVALID_METADATA")
    return data


def _stage_meta(folder: Path, meta: dict) -> Path:
    path = folder / "meta.json"
    path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return path


def write_meta(work: Path, meta: dict) -> dict:
    """Legacy create-only helper. An existing record always wins."""
    path = work / "meta.json"
    if path.exists():
        return _read_meta(path)
    with TemporaryDirectory(dir=work) as temp:
        staged = _stage_meta(Path(temp), meta)
        try:
            os.link(staged, path)
        except FileExistsError:
            return _read_meta(path)
    return meta


def _validate_record(key: str, data: dict) -> None:
    if (
        not isinstance(data, dict)
        or data.get("id") != key
        or data.get("source") == "file"
        or data.get("platform") not in (None, online.platform(key))
    ):
        raise SourceError("MULTIPART_OR_WRONG_VIDEO")
    online.check_metadata(key, {**data, "id": key.removeprefix("youtube-")})


def _publish(folder: Path, info: dict, cached: dict | None, reuse: bool) -> None:
    """Stage both files before installing either. Never overwrite unowned inputs."""
    work = folder.parent
    video, record = work / "media.mp4", work / "meta.json"
    staged = folder / "media.mp4"
    pending = _stage_meta(folder, info)
    if not reuse:
        os.link(staged, video)
    try:
        if cached is None:
            os.link(pending, record)
        elif _read_meta(record) != cached:
            raise SourceError("INVALID_METADATA")
        elif cached != info:
            pending.replace(record)
    except (OSError, SourceError):
        if not reuse and staged.samefile(video):
            video.unlink()
        raise


def _prepare(
    work: Path,
    bv: str,
    meta: dict | None,
    log,
    max_height: int,
    max_seconds: float | None,
) -> dict:
    online.platform(bv)
    video, record = work / "media.mp4", work / "meta.json"
    if video.is_symlink() or record.is_symlink():
        raise SourceError("MEDIA_INVALID")
    cached = _read_meta(record) if record.exists() else None
    reuse = video.exists()
    if reuse and cached is None:
        # No trustworthy association between the file and this canonical ID.
        raise SourceError("MEDIA_INVALID")
    if cached is not None:
        _validate_record(bv, cached)
        meta = cached
        # Old caches lack format evidence. Refresh only before a local retry.
        if not reuse and meta.get("duration") is None and max_seconds is None:
            meta = None
    if meta is None:
        meta = fetch_meta(bv)
    if meta is not cached:
        _validate_record(bv, meta)
    info = stable_metadata(bv, meta)
    trial = info["duration"] is None
    if not trial:
        online.check_duration(info["duration"], max_seconds)
    elif not reuse and (
        max_seconds is not None or not (meta.get("_trial") or _has_formats(meta))
    ):
        raise SourceError("METADATA_DURATION_UNKNOWN")

    label = "时长待测" if trial else fmt(info["duration"])
    log(f"[0] {info['title']}  {label}")
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=work, prefix=".download-") as temp:
        folder = Path(temp)
        staged = folder / "media.mp4"
        if not reuse:
            log("[1] 下载…")
            if trial:
                download_media(
                    bv, staged, max_height=min(MAX_HEIGHT, max_height), trial=True
                )
            elif max_height == MAX_HEIGHT:
                download_media(bv, staged)
            else:
                download_media(bv, staged, max_height=max_height)
        media = video if reuse else staged
        if not media.is_file() or media.is_symlink() or not media.stat().st_size:
            raise SourceError("MEDIA_INVALID")
        info["duration"] = probe_media(media)
        online.check_duration(info["duration"], max_seconds)
        if not reuse or info != cached:
            _publish(folder, info, cached, reuse)
    log(f"[1] 视频 {video.stat().st_size / 1e6:.1f} MB")
    return info


def prepare(
    work: Path,
    bv: str,
    *,
    meta: dict | None = None,
    log=print,
    max_height: int = MAX_HEIGHT,
    max_seconds: float | None = None,
) -> dict:
    """Reuse or publish verified media. Only local callers may try an unknown duration."""
    if type(max_height) is not int or max_height <= 0:
        raise SourceError("INVALID_METADATA")
    if max_seconds is not None:
        online.check_duration(max_seconds, None)
    try:
        return _prepare(Path(work), bv, meta, log, max_height, max_seconds)
    except SourceError:
        raise
    except (OSError, ValueError, TypeError, OverflowError):
        raise SourceError("MEDIA_INVALID") from None
