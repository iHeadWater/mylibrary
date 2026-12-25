"""Child-only adapter for the existing PC video pipeline."""

import contextlib
import json
import re
import shutil
from pathlib import Path

from hydrolitagent.literature.video_notes import download, online

from . import contract, preview
from .errors import VideoError


def _duration(meta):
    from hydrolitagent.literature.video_notes import frames

    duration = meta.get("duration")
    if (
        type(duration) not in (int, float)
        or not 0 < duration <= contract.MAX_SECONDS
        or not 0 < len(frames.frame_times(duration)) <= contract.MAX_IMAGES
    ):
        raise VideoError("UNSUPPORTED_DURATION")
    return duration


def _metadata(key):
    """Keep signed URLs in memory only. Pin the source before downloading."""
    raw = download.metadata(key)
    online.check_metadata(key, raw)
    stable = {
        "id": key,
        "title": raw["title"].strip(),
        "duration": _duration(raw),
        "uploader": raw.get("uploader"),
        "webpage_url": online.watch_url(key),
        "platform": online.platform(key),
        "description": (raw.get("description") or "")[:500],
        "chapters": [
            {"start": round(c["start_time"], 1), "title": c.get("title") or ""}
            for c in (raw.get("chapters") or [])
        ],
    }
    return stable, raw


class _Progress:
    """Consume noisy PC stdout synchronously without storing upstream messages."""

    def __init__(self, progress):
        self.progress = progress
        self.stage = 1

    def write(self, text):
        if text.startswith(("[cloud] 视觉调用失败", "[2] 云端转写失败")):
            raise VideoError("CLOUD_FALLBACK_BLOCKED")
        if match := re.match(r"\[([2-8])\]", text):
            number = int(match[1])
            if number > self.stage:
                self.progress(tuple(contract.STAGES)[number])
                self.stage = number
        return len(text)

    def flush(self):
        pass


def _transcript(work, key, raw, duration):
    path = work / "transcript.json"
    if path.exists():
        if path.stat().st_size > contract.MAX_ASSET:
            raise VideoError("INVALID_CHECKPOINT")
        online.validate(json.loads(path.read_bytes()), duration)
        return
    try:
        cues, _ = online.captions(key, raw)
        online.validate(cues, duration)
    except online.SourceError as exc:
        if str(exc) != "NO_TRANSCRIPT":
            raise
        return  # PC ASR will generate the transcript.
    tmp = work / "transcript.tmp"
    tmp.write_text(json.dumps(cues, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _resume(work: Path):
    """Discard interrupted writes without discarding completed model work."""
    from hydrolitagent.literature.video_notes import frames

    for directory in ("audio-chunks", "images"):
        if (work / directory).exists():
            shutil.rmtree(work / directory)
    for path in work.glob("*.json"):
        if path.name != "meta.json":
            if path.stat().st_size > contract.MAX_ASSET:
                raise VideoError("INVALID_CHECKPOINT")
            try:
                json.loads(path.read_bytes())
            except ValueError:
                path.unlink()
    done = frames.load_done(work)
    verified = {frames.frame_paths(work, t) for t in done}
    for path in (work / "frames").glob("*.jpg"):
        if path not in verified:
            path.unlink()
    if any(not p.is_file() or p.stat().st_size == 0 for p in verified):
        raise VideoError("INVALID_CHECKPOINT")


def _run_pc(work, key, progress):
    from hydrolitagent.literature.video_notes import __main__ as pc

    args = ["run", online.watch_url(key), "--work-dir", str(work)]
    with contextlib.redirect_stdout(_Progress(progress)):
        try:
            if pc.main(args):
                raise VideoError("PC_RUN_FAILED")
        except SystemExit:
            raise VideoError("PC_RUN_FAILED") from None


def _reuse_media(work, cached, key):
    """Copy a completed download atomically. prepare still probes the copy."""
    media = cached / "media.mp4"
    if (work / "media.mp4").exists() or not media.is_file():
        return
    if media.resolve() != media or not 0 < media.stat().st_size <= contract.MAX_MEDIA:
        raise VideoError("INVALID_MEDIA")
    if json.loads(preview.read_asset(cached, "meta.json")).get("id") != key:
        raise VideoError("INVALID_METADATA")
    tmp = work / "media.tmp"
    shutil.copyfile(media, tmp)
    tmp.replace(work / "media.mp4")


def execute(work, key, kind, progress, *, cached=None):
    work.mkdir(exist_ok=True, mode=0o700)
    progress("source")
    if kind == "video":
        _resume(work)
    meta, raw = None, None
    if not (work / "meta.json").exists() or (
        kind == "video" and not (work / "transcript.json").exists()
    ):
        meta, raw = _metadata(key)
    progress("media")
    if cached is not None:
        _reuse_media(work, cached, key)
    stable = download.prepare(
        work, key, meta=meta, log=lambda _: None, max_seconds=contract.MAX_SECONDS
    )
    if stable.get("id") != key:
        raise VideoError("INVALID_METADATA")
    duration = _duration(stable)
    media = work / "media.mp4"
    if not media.is_file() or not 0 < media.stat().st_size <= contract.MAX_MEDIA:
        raise VideoError("INVALID_MEDIA")
    public = {
        "title": stable["title"][:512],
        "duration": duration,
        "platform": online.platform(key),
        "bytes": media.stat().st_size,
    }
    if kind == "download":
        return {"public": dict(public, filename="media.mp4", content_type="video/mp4")}

    progress("transcript")
    _transcript(work, key, raw, duration)
    _run_pc(work, key, progress)
    progress("verify")
    result = preview.verify(work)
    result["public"] = dict(public, images=len(result["images"]))
    return result
