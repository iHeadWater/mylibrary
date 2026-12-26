"""Shared, provider-independent contract for video note generation."""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path

NAMES = ("lecture", "podcast", "brief")
DEFAULT = "lecture"
FRAME_STEP = 4
CAPTION_BATCH = 5
ENV = "VIDEO_NOTES_DEFAULT_MODE"


def preference() -> Path:
    return Path.home() / ".config" / "hydrolitagent" / "video.json"


def save(path: Path, data) -> None:
    """Publish a complete checkpoint even after process interruption."""
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(
        dir=path.parent, suffix=".tmp", delete=False, mode="w", encoding="utf-8", newline="\n"
    )
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=1, allow_nan=False)
            stream.write("\n")
        # Windows readers (including sync clients) may briefly hold the old
        # file open. Retry only the rename, never the operation that produced it.
        for attempt in range(6):
            try:
                tmp.replace(path)
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * 2**attempt)
    finally:
        tmp.unlink(missing_ok=True)


def resolve(requested, *, service=False):
    """Interactive preferences must not silently alter a server's paid defaults."""
    if requested is not None:
        return normalize(requested)
    preferred = os.getenv(ENV, "").strip()
    if not preferred and not service and preference().exists():
        preferred = json.loads(preference().read_text(encoding="utf-8"))["mode"]
    return normalize([preferred or DEFAULT])


def config(args):
    if args.action == "set-default-mode":
        save(preference(), {"mode": args.mode})
    (mode,) = resolve(None)
    data = {
        "ok": True,
        "default_mode": mode,
        "modes": list(NAMES),
        "source": (
            ENV
            if os.getenv(ENV, "").strip()
            else ("preference" if preference().exists() else "builtin")
        ),
    }
    return data


def draft_dir(work: Path, name: str) -> Path:
    normalize([name])
    return work if name == DEFAULT else work / "modes" / name


def frame_times(duration: float, *, step: int = FRAME_STEP) -> list[int]:
    """全片固定网格。掐掉首尾各 2 秒，避开片头片尾的黑场。"""
    return list(range(2, int(duration) - 2, step))


def estimate(selected, duration, *, subtitles=False, local_audio=False):
    chunk, _ = settings(selected)
    sizes = [
        len(frame_times(duration, step=step))
        for name, step in (("lecture", FRAME_STEP), ("podcast", 30))
        if name in selected
    ]
    # Brief uses a few targeted frames. Supplementary frames and retries may cost more.
    if "brief" in selected:
        sizes.extend([1] * 5)
    return {
        "audio_chunks": 0 if subtitles or local_audio else math.ceil(duration / chunk),
        "candidate_frames": sum(sizes),
        "vision_batches": sum(math.ceil(n / CAPTION_BATCH) for n in sizes),
        "modes": list(selected),
        "may_incur_cost": True,
        "inputs": (
            ["text", "images"] if subtitles or local_audio else ["audio", "text", "images"]
        ),
    }


def normalize(requested=None, default=DEFAULT) -> tuple[str, ...]:
    """Normalize a request once, before consent and duplicate detection."""
    if requested is None:
        requested = (default,)
    if not isinstance(requested, (list, tuple)) or not requested:
        raise ValueError("invalid video modes")
    if any(name not in NAMES for name in requested):
        raise ValueError("invalid video mode")
    return tuple(name for name in NAMES if name in requested)


def settings(selected) -> tuple[int, int]:
    """Shared audio chunk seconds and proofread batch size for one run."""
    return (300, 12) if normalize(selected) == ("lecture",) else (240, 60)


@dataclass
class Draft:
    sections: list[dict]
    bodies: list[str]
    full: list[str]
    shots: list[dict]
    layout: list[dict]
    clips: list[dict] = field(default_factory=list)

    def validate(self, mode: str, blocks: list[dict], duration: float) -> None:
        from .outline import covers_all

        if (
            not blocks
            or not self.sections
            or not covers_all(self.sections, len(blocks))
            or len(self.bodies) != len(self.sections)
            or not all(body.strip() for body in self.bodies)
            or [x["section"] for x in self.layout] != list(range(1, len(self.sections) + 1))
        ):
            raise ValueError("incomplete video sections")
        if mode == "brief":
            if self.full or not self.clips:
                raise ValueError("invalid listening guide")
        elif self.clips or not self.full or not all(part.strip() for part in self.full):
            raise ValueError("invalid detailed draft")
        previous = 0
        for clip in self.clips:
            if (
                not previous <= clip["start"] < clip["end"] <= duration
                or not clip["title"].strip()
            ):
                raise ValueError("invalid highlight")
            previous = clip["end"]


def generate(mode, work, video, meta, blocks, client, *, log=print) -> Draft:
    normalize([mode])
    module = import_module(f".{mode}", __package__)
    draft = module.generate(work, video, meta, blocks, client, log=log)
    draft.validate(mode, blocks, meta["duration"])
    return draft
