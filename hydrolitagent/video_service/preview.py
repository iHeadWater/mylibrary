"""Publish immutable, bounded PC drafts. No caller-supplied file names."""

import base64
import hashlib
import io
import re
from pathlib import Path

from .contract import MAX_ASSET, MAX_IMAGES, PAGE
from .errors import VideoError


def read_asset(work: Path, name: str):
    path = work / name
    try:
        if (
            not path.is_file()
            or path.resolve() != path.absolute()
            or path.stat().st_nlink != 1
        ):
            raise VideoError("INVALID_ARTIFACT")
        with path.open("rb") as stream:
            data = stream.read(MAX_ASSET + 1)
        if not 0 < len(data) <= MAX_ASSET:
            raise VideoError("INVALID_ARTIFACT")
        return data
    except (OSError, RuntimeError):
        raise VideoError("INVALID_ARTIFACT") from None


def _jpeg(data):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=("JPEG",)) as image:
            if image.width * image.height > 16_000_000 or not data.endswith(
                b"\xff\xd9"
            ):
                raise VideoError("INVALID_IMAGE")
            image.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise VideoError("INVALID_IMAGE") from None


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(work, *, mode="lecture"):
    from hydrolitagent.literature.video_notes import assemble

    data = read_asset(work, "note.md")
    read_asset(work, "note.html")
    text = data.decode("utf-8").replace("\r\n", "\n")
    heading = "## 精听片段" if mode == "brief" else assemble.FULL_HEADING
    body, _, full = text.partition(heading)
    if not body.strip() or not full.strip():
        raise VideoError("INCOMPLETE_NOTE")
    if mode != "lecture" and f"\nnote_mode: {mode}\n" not in text.split("\n---\n", 1)[0] + "\n":
        raise VideoError("INCOMPLETE_NOTE")
    images = []
    for match in assemble.EMBED.finditer(text):
        name = match[1]
        if len(images) >= MAX_IMAGES or not re.fullmatch(
            r"images/f[0-9]{4}\.jpg", name
        ):
            raise VideoError("INVALID_IMAGE")
        jpeg = read_asset(work, name)
        _jpeg(jpeg)
        images.append([name, _digest(jpeg)])
    if not images:
        raise VideoError("INCOMPLETE_NOTE")
    return {"markdown": _digest(data), "images": images}


def page(work, result, offset):
    if type(offset) is not int or offset < 0:
        raise VideoError("INVALID_OFFSET")
    data = read_asset(work, "note.md")
    if _digest(data) != result["markdown"]:
        raise VideoError("INVALID_ARTIFACT")
    # Offsets refer to normalized Markdown characters on all platforms.
    text = data.decode("utf-8").replace("\r\n", "\n").replace("\r\n", "\n")
    if offset > len(text):
        raise VideoError("INVALID_OFFSET")
    end = offset + PAGE
    return {
        "markdown": text[offset:end],
        "next": end if end < len(text) else None,
        "images": len(result["images"]),
    }


def image(work, result, number):
    if type(number) is not int or not 1 <= number <= len(result["images"]):
        raise VideoError("INVALID_IMAGE")
    name, digest = result["images"][number - 1]
    data = read_asset(work, name)
    if _digest(data) != digest:
        raise VideoError("INVALID_ARTIFACT")
    return {
        "name": name,
        "image": number,
        "jpeg": base64.b64encode(data).decode("ascii"),
    }
