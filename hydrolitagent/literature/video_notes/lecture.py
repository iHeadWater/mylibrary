"""课程讲义：按话题逐节写作，保留全文整理和逐段配图。"""

from __future__ import annotations

from pathlib import Path

from . import bodies, frames, layout, outline
from .modes import Draft


def generate(
    work: Path, video: Path, meta: dict, blocks: list[dict], client, *, log=print
) -> Draft:
    if not blocks:
        raise ValueError("课程讲义缺少讲解段落")
    sections = outline.ensure_outline(work, blocks, meta, client, log=log)
    log("[5] 逐节整理课程正文和全文")
    written, full = bodies.ensure_bodies(work, sections, blocks, meta, client, log=log)
    shots = frames.ensure_shots(work, video, meta, client, log=log)
    arranged = layout.ensure_layout(work, sections, written, blocks, shots, client, log=log)
    return Draft(sections=sections, bodies=written, full=full, shots=shots, layout=arranged)
