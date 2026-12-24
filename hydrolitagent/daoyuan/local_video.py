"""Read-only, bounded video identification. No decoder, media copy or local model."""

import hashlib
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

from hydrolitagent.literature.video_notes import local, subs
from scripts import hermes_video_preflight as auth
from scripts.hermes_video_preflight import Problem, clean

from . import media

ATTACHMENTS = ("cache/documents", "cache/videos", "document_cache", "video_cache")
FOLDERS = (
    *ATTACHMENTS,
    "cache/scratch",
    "workspace",
    "mylibrary-video/inbox",
    "videos",
    "downloads",
)
FORMATS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}


def roots():
    home = Path(auth.PROFILE_HOME)
    allowed = {home / f: f in ATTACHMENTS for f in FOLDERS}
    extra = os.getenv("MYLIBRARY_VIDEO_ROOT")
    if extra:
        root = Path(extra)
        if root.is_absolute() and len(root.parts) >= 3 and ".." not in root.parts:
            allowed.setdefault(root, False)
    return allowed


def locate(raw):
    if not clean(raw, 2048) or "\\" in raw:
        raise Problem("INVALID_LOCAL_VIDEO")
    path = Path(raw)
    if (
        not path.is_absolute()
        or str(path) != raw
        or path.anchor != "/"
        or any(p.startswith(".") for p in path.parts)
        or path.suffix.lower() not in FORMATS
    ):
        raise Problem("INVALID_LOCAL_VIDEO")
    for root, attachment in roots().items():
        if path != root and path.is_relative_to(root):
            return path, attachment
    raise Problem("INVALID_LOCAL_VIDEO")


@contextmanager
def opened(raw):
    """Open components relative to pinned directories. Refuse links, devices and FIFOs."""
    path, attachment = locate(raw)
    with ExitStack() as stack:
        try:
            parent = None
            for part in path.parts[:-1]:
                parent = os.open(
                    part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent
                )
                stack.callback(os.close, parent)
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(path.name, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size < 12
            ):
                raise Problem("INVALID_LOCAL_VIDEO")
            stream = stack.enter_context(os.fdopen(fd, "rb", closefd=False))
            head = stream.read(12)
            ext = path.suffix.lower()
            if ext in (".mp4", ".mov", ".m4v"):
                valid = head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free")
            elif ext == ".avi":
                valid = head[:4] == b"RIFF" and head[8:12] == b"AVI "
            else:
                valid = head.startswith(b"\x1aE\xdf\xa3")
            if not valid:
                raise Problem("INVALID_LOCAL_VIDEO")
            stream.seek(0)
            file_id = local.fingerprint_stream(stream, info.st_size)
            stream.seek(0)
            stamp = signature(path, info)
            if signature(path, os.fstat(fd)) != stamp:
                raise Problem("LOCAL_VIDEO_CHANGED")
        except (OSError, ValueError, OverflowError):
            raise Problem("INVALID_LOCAL_VIDEO") from None
        yield path, stream, info, attachment, file_id, stamp


def signature(path, info):
    parts = (
        str(path),
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def inspect(payload):
    if set(payload) - {"path", "title", "subtitles", "additional", "request_cloud"}:
        raise Problem("INVALID_REQUEST")
    with opened(payload["path"]) as (path, _, info, attachment, file_id, stamp):
        name = re.sub(r"^doc_[a-f0-9]{12}_", "", path.name) if attachment else path.name
        title = payload.get("title", Path(name).stem)
        if not clean(title, 240):
            raise Problem("INVALID_TITLE")
        video = {
            "source": "file",
            "id": file_id,
            "date": datetime.fromtimestamp(info.st_mtime).date().isoformat(),
            "title": title,
            "attachment": attachment,
            "bytes": info.st_size,
            "filename": name,
            "origin": "仅登记文件信息，待解读",
            "author": "",
            "frames": [],
            "cues": [],
        }
    if "subtitles" in payload:
        text = payload["subtitles"]
        if not isinstance(text, str) or len(text) > 500000:
            raise Problem("NO_TRANSCRIPT")
        cues = subs.parse_vtt(text)
        video.update(
            origin="提供的字幕",
            cues=media.validate(cues, max((c["end"] for c in cues), default=0)),
        )
    return video, stamp


def hashes(stream, size):
    """Full binary checksums for original preservation, never decode the file."""
    md5 = hashlib.md5(usedforsecurity=False)
    sha = hashlib.sha256()
    while size:
        block = stream.read(min(size, 128 * 1024))
        if not block:
            raise Problem("LOCAL_VIDEO_CHANGED")
        md5.update(block)
        sha.update(block)
        size -= len(block)
    stream.seek(0)
    return md5.hexdigest(), sha.hexdigest()


def verify(drive, video):
    if video.get("source") == "file" and (
        not video.get("original") or not drive.original_matches(video)
    ):
        raise Problem("ORIGINAL_CONFLICT")


def preserve(drive, job, raw):
    video = job["video"]
    if "original" in video:
        verify(drive, video)
        return
    with opened(raw) as (path, stream, info, _, file_id, stamp):
        if stamp != job["file_stamp"] or file_id != video["id"]:
            raise Problem("LOCAL_VIDEO_CHANGED")
        md5, sha = hashes(stream, info.st_size)
        if signature(path, os.fstat(stream.fileno())) != stamp:
            raise Problem("LOCAL_VIDEO_CHANGED")
        planned = dict(video, original=job["backup_target"], md5=md5, sha256=sha)
        if not drive.original_matches(planned):
            drive.upload_original(stream, planned["original"])
        if signature(path, os.fstat(stream.fileno())) != stamp:
            raise Problem("LOCAL_VIDEO_CHANGED")
        verify(drive, planned)
        video.update(planned)


def verify_existing(drive, note, file_id, raw=None):
    """A PC sample ID alone does not prove the full original is intact."""
    from hydrolitagent.topics.scan import parse_frontmatter

    meta = parse_frontmatter(note)
    original = meta.get("original")
    if (
        not isinstance(original, str)
        or not original.startswith(f"media/videos/{file_id}/original.")
        or not meta.get("sha256")
        or not meta.get("md5")
        or not str(meta.get("file_bytes")).isdigit()
    ):
        raise Problem("ORIGINAL_UNVERIFIED")
    if raw:
        with opened(raw) as (_, stream, info, _, current, _):
            if current != file_id or hashes(stream, info.st_size) != (
                meta["md5"],
                meta["sha256"],
            ):
                raise Problem("ORIGINAL_CONFLICT")
    verify(
        drive,
        {
            "source": "file",
            "original": original,
            "bytes": int(meta["file_bytes"]),
            "md5": meta["md5"],
        },
    )
    return original
