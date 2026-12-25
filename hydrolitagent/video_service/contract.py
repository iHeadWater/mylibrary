"""Shared limits for the queue, PC process and read-only result API."""

import os
from pathlib import Path

from .errors import VideoError

MAX_SECONDS = 7200
MAX_MEDIA = 2 * 1024**3
MAX_WORK = 4 * 1024**3
MAX_ASSET = 4 * 1024**2
MAX_IMAGES = 1800
MAX_PENDING = 32
PAGE = 12000
STAGES = {
    "source": 2,
    "media": 8,
    "transcript": 15,
    "correction": 25,
    "chapters": 35,
    "body": 45,
    "vision": 60,
    "layout": 85,
    "assembly": 95,
    "verify": 98,
}


def state_root() -> Path:
    value = os.getenv("MYLIBRARY_VIDEO_STATE")
    if not value:
        return Path.home() / ".mylibrary" / "video"
    return Path(value).expanduser().resolve()


def identifier(value: str) -> None:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 256
        or not value.isprintable()
        or value != value.strip()
    ):
        raise VideoError("INVALID_REQUEST")
