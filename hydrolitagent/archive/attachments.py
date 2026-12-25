"""Service-owned staging uploads and original-file protection."""

import hashlib
import os
import re
import shutil
import stat
import tempfile
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.drive import checked
from hydrolitagent.topics.config import is_redirected
from hydrolitagent.worker import contract as api

MIB = 1024 * 1024
STAGING_LIMIT = 3 * 1024 * MIB
FORMATS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
_ALLOWED = {
    ".pdf",
    ".txt",
    ".md",
    ".docx",
    ".png",
    ".jpg",
    ".csv",
    *FORMATS,
}
_BAD_NAME = re.compile(r'[/\\:*?"<>|{}\[\]]')


def check_key(key):
    if not isinstance(key, str) or not api.JOB.fullmatch(key):
        raise Problem("INVALID_JOB")
    return key


def _name(data):
    name = data.get("filename") if isinstance(data, dict) else None
    if (
        not isinstance(name, str)
        or not clean(name, 160)
        or name.startswith(".")
        or _BAD_NAME.search(name)
        or Path(name).suffix.lower() not in _ALLOWED
    ):
        raise Problem("INVALID_ATTACHMENT")
    return name


def receive(stream, data, output=None):
    digest = hashlib.sha256()
    remaining = data["size"]
    while remaining:
        block = stream.read(min(128 * 1024, remaining))
        if not block or len(block) > remaining:
            raise Problem("INCOMPLETE_UPLOAD")
        digest.update(block)
        if output:
            output.write(block)
        remaining -= len(block)
    if stream.read(1) or digest.hexdigest() != data["sha256"]:
        raise Problem("INVALID_ATTACHMENT")


def _staged_bytes(state):
    total = 0
    try:
        roots = [
            entry.path
            for entry in os.scandir(state)
            if api.JOB.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False)
        ]
    except OSError:
        return 0
    pending = [Path(path) for path in roots]
    while pending:
        folder = pending.pop()
        try:
            entries = os.scandir(folder)
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                elif stat.S_ISREG(info.st_mode):
                    total += info.st_size
    return total


def store(state, key, data, stream):
    state = Path(state)
    check_key(key)
    if not isinstance(data, dict):
        raise Problem("INVALID_ATTACHMENT")
    name = _name(data)
    size = data.get("size")
    digest = data.get("sha256")
    maximum = api.MAX_FILE if Path(name).suffix.lower() in FORMATS else 4 * MIB
    if (
        set(data) != {"filename", "size", "sha256"}
        or type(size) is not int
        or not 0 < size <= maximum
        or not isinstance(digest, str)
        or not api.HASH.fullmatch(digest)
        or stream is None
    ):
        raise Problem("INVALID_ATTACHMENT")
    folder = state / key
    if folder.exists():
        # A crash after renaming the upload but before recording the job must
        # not need enough room for a second copy. Verify both byte streams.
        existing = folder / name
        if (
            folder.is_symlink()
            or not folder.is_dir()
            or existing.is_symlink()
            or existing.resolve() != existing
            or not existing.is_file()
            or existing.stat().st_size != size
        ):
            raise Problem("JOB_CONFLICT")
        with existing.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise Problem("JOB_CONFLICT")
        receive(stream, data)
        return dict(data)
    if _staged_bytes(state) + size > STAGING_LIMIT:
        raise Problem("STAGING_FULL")
    if shutil.disk_usage(state).free < size + 1024 * MIB:
        raise Problem("LOW_DISK_SPACE")
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        stage = Path(tmp) / "upload"
        stage.mkdir()
        with (stage / name).open("xb") as output:
            receive(stream, data, output)
        stage.rename(folder)
    return dict(data)


def attachment_path(state, key, data):
    return Path(state) / check_key(key) / _name(data)


def _safe_regular(path, root):
    path = Path(path)
    root = Path(root)
    try:
        if (
            not path.is_absolute()
            or path.resolve() != path
            or not path.is_relative_to(root)
        ):
            raise Problem("INVALID_ATTACHMENT")
        current = root
        for part in path.relative_to(root).parts:
            current = current / part
            if current.is_symlink() or is_redirected(current):
                raise Problem("INVALID_ATTACHMENT")
        info = path.lstat()
    except OSError:
        raise Problem("INVALID_ATTACHMENT") from None
    if not stat.S_ISREG(info.st_mode):
        raise Problem("INVALID_ATTACHMENT")
    return path, info


def attachment(state, key, upload):
    if not isinstance(upload, dict):
        raise Problem("INVALID_ATTACHMENT")
    path = attachment_path(state, key, upload)
    path, info = _safe_regular(path, Path(state))
    if info.st_size != upload.get("size"):
        raise Problem("INVALID_ATTACHMENT")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != upload.get("sha256"):
            raise Problem("INVALID_ATTACHMENT")
    return path


@contextmanager
def opened(raw, *, root=None):
    """Open a validated staging file safely, keeping POSIX no-follow checks."""
    if not isinstance(raw, (str, os.PathLike)) or (
        os.name == "posix" and "\\" in str(raw)
    ):
        raise Problem("INVALID_LOCAL_VIDEO")
    path = Path(raw)
    if (
        not path.is_absolute()
        or str(Path(*path.parts)) != str(path)
        or ".." in path.parts
        or path.suffix.lower() not in FORMATS
    ):
        raise Problem("INVALID_LOCAL_VIDEO")
    if root is not None:
        root = Path(root)
        try:
            if (
                not root.is_absolute()
                or root.resolve() != root
                or not path.is_relative_to(root)
            ):
                raise Problem("INVALID_LOCAL_VIDEO")
            for part in path.relative_to(root).parts[:-1]:
                root = root / part
                if root.is_symlink() or is_redirected(root):
                    raise Problem("INVALID_LOCAL_VIDEO")
        except OSError:
            raise Problem("INVALID_LOCAL_VIDEO") from None

    pinned = (
        os.open in os.supports_dir_fd
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
    )
    with ExitStack() as stack:
        try:
            if pinned:
                parent = None
                for part in path.parts[:-1]:
                    parent = os.open(
                        part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent
                    )
                    stack.callback(os.close, parent)
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                fd = os.open(path.name, flags, dir_fd=parent)
            else:
                if root is not None and (
                    path.parent.is_symlink() or is_redirected(path.parent)
                ):
                    raise Problem("INVALID_LOCAL_VIDEO")
                flags = (
                    os.O_RDONLY
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_BINARY", 0)
                )
                fd = os.open(path, flags)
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
            from hydrolitagent.literature.video_notes import local as video_local

            file_id = video_local.fingerprint_stream(stream, info.st_size)
            stream.seek(0)
            stamp = signature(path, info)
            if signature(path, os.fstat(fd)) != stamp:
                raise Problem("LOCAL_VIDEO_CHANGED")
        except (OSError, ValueError, OverflowError):
            raise Problem("INVALID_LOCAL_VIDEO") from None
        yield path, stream, info, False, file_id, stamp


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


def inspect(path, *, filename=None, root=None):
    path = Path(path)
    with opened(path, root=root) as (clip, _stream, info, _attachment, file_id, stamp):
        name = filename or clip.name
        title = Path(name).stem
        if not clean(title, 240):
            raise Problem("INVALID_TITLE")
        video = {
            "source": "file",
            "id": file_id,
            "date": datetime.fromtimestamp(info.st_mtime).date().isoformat(),
            "title": title,
            "attachment": False,
            "bytes": info.st_size,
            "filename": name,
            "origin": "仅登记文件信息，待解读",
            "author": "",
            "frames": [],
            "cues": [],
        }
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


def _remote_path(drive, name):
    target = checked(name)
    base = Path(drive.remote)
    if base.is_absolute():
        return str(base.joinpath(*target.split("/")))
    return drive.remote + "/" + target


def _upload_original(drive, stream, path, name):
    if os.name == "posix":
        drive.upload_original(stream, name)
        return
    # POSIX keeps the pinned descriptor; Windows uses the already verified
    # private staging path against a local backend.
    drive.call(
        "copyto",
        "--copy-links",
        "--immutable",
        "--ignore-existing",
        "--buffer-size",
        "128K",
        "--multi-thread-streams",
        "0",
        "--drive-chunk-size",
        "8M",
        str(path),
        _remote_path(drive, name),
        timeout=3600,
    )


def preserve(drive, job, raw, *, root=None):
    video = job["video"]
    if "original" in video:
        verify(drive, video)
        return
    with opened(raw, root=root) as (path, stream, info, _attachment, file_id, stamp):
        if stamp != job["file_stamp"] or file_id != video["id"]:
            raise Problem("LOCAL_VIDEO_CHANGED")
        md5, sha = hashes(stream, info.st_size)
        if signature(path, os.fstat(stream.fileno())) != stamp:
            raise Problem("LOCAL_VIDEO_CHANGED")
        planned = dict(video, original=job["backup_target"], md5=md5, sha256=sha)
        if not drive.original_matches(planned):
            _upload_original(drive, stream, path, planned["original"])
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
        with opened(raw) as (_, stream, info, _attachment, current, _stamp):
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
