"""Shared, provider-independent contract for video note generation."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module

NAMES = ("lecture", "podcast", "brief")
DEFAULT = "lecture"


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

        if (not blocks or not self.sections or not covers_all(self.sections, len(blocks))
                or len(self.bodies) != len(self.sections)
                or not all(body.strip() for body in self.bodies)
                or [x["section"] for x in self.layout] != list(range(1, len(self.sections)+1))):
            raise ValueError("incomplete video sections")
        if mode == "brief":
            if self.full or not self.clips:
                raise ValueError("invalid listening guide")
        elif self.clips or not self.full or not all(part.strip() for part in self.full):
            raise ValueError("invalid detailed draft")
        previous = 0
        for clip in self.clips:
            if (not previous <= clip["start"] < clip["end"] <= duration
                    or not clip["title"].strip()):
                raise ValueError("invalid highlight")
            previous = clip["end"]


def generate(mode, work, video, meta, blocks, client, *, log=print) -> Draft:
    normalize([mode])
    module = import_module(f".{mode}", __package__)
    draft = module.generate(work, video, meta, blocks, client, log=log)
    draft.validate(mode, blocks, meta["duration"])
    return draft
