"""扫描人工主题索引需要的三类素材。

只读：视频笔记（已入库）、视频草稿（未入库提醒）、论文主题阅读页。解析不做完整
YAML；只认本工具用到的扁平标量与列表，够用且行为可预测。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

BV_PATTERN = re.compile(r"BV[0-9A-Za-z]{10}")
THEME_PATTERN = re.compile(r"TH-[A-Za-z0-9-]+")

VIDEOS_DIR = Path("sources") / "videos"
DRAFTS_DIR = Path("video-notes")
THEMES_DIR = Path("reading") / "themes"


@dataclass(frozen=True)
class VideoNote:
    title: str
    author: str
    duration_s: int | None
    platform: str
    keys: tuple[str, ...]
    path: Path
    themes: tuple[str, ...] = ()


@dataclass(frozen=True)
class VideoDraft:
    id: str
    title: str
    duration_s: int | None
    path: Path


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            return json.loads(value)
        except ValueError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _parse_inline_list(value: str) -> list[str]:
    inner = value[1:-1].strip()
    if not inner:
        return []
    return [_strip_quotes(item.strip()) for item in inner.split(",") if item.strip()]


def parse_frontmatter(text: str) -> dict[str, str | list[str]]:
    """Parse the flat YAML subset video notes emit.

    Supports ``key: value``, ``key: [a, b]`` and ``key:`` followed by ``- item``
    lines. Unknown shapes are left out rather than guessed at.
    """
    if not text.startswith("---"):
        return {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}

    result: dict[str, str | list[str]] = {}
    pending_key: str | None = None
    pending_items: list[str] = []

    def flush() -> None:
        nonlocal pending_key, pending_items
        if pending_key is not None:
            result[pending_key] = pending_items
        pending_key, pending_items = None, []

    for raw in lines[1:end]:
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("- ") and pending_key is not None:
            pending_items.append(_strip_quotes(line.lstrip()[2:].strip()))
            continue
        flush()
        if line.startswith((" ", "\t")) or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if value == "":
            pending_key = key
            continue
        if value.startswith("[") and value.endswith("]"):
            result[key] = _parse_inline_list(value)
        else:
            result[key] = _strip_quotes(value)
    flush()
    return result


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _duration(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _unique(values: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    kept: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            kept.append(value)
    return tuple(kept)


def _keys_for(stem: str, frontmatter: dict) -> tuple[str, ...]:
    keys: list[str] = []
    source_id = _text(frontmatter.get("source_id"))
    if source_id:
        keys.append(source_id)
        bare = source_id.split(":", 1)[1] if ":" in source_id else source_id
        keys.append(bare)
        match = BV_PATTERN.search(bare)
        if match:
            keys.append(match.group())
    match = BV_PATTERN.search(stem)
    if match:
        keys.append(match.group())
    keys.append(stem)
    return _unique(keys)


def _themes(frontmatter: dict) -> tuple[str, ...]:
    value = frontmatter.get("themes", [])
    if isinstance(value, list):
        return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())
    if isinstance(value, str) and value.strip():
        return (value.strip(),)
    return ()


def scan_videos(root: Path) -> tuple[VideoNote, ...]:
    folder = root / VIDEOS_DIR
    if not folder.is_dir():
        return ()
    videos: list[VideoNote] = []
    for path in sorted(folder.glob("*.md"), key=lambda item: item.name):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        frontmatter = parse_frontmatter(text)
        stem = path.stem
        source_id = _text(frontmatter.get("source_id"))
        platform = _text(frontmatter.get("platform"))
        if not platform:
            platform = "bilibili" if BV_PATTERN.search(stem) or "BV" in source_id else "local"
        videos.append(
            VideoNote(
                title=_text(frontmatter.get("title")) or stem,
                author=_text(frontmatter.get("author")),
                duration_s=_duration(frontmatter.get("duration_s")),
                platform=platform,
                keys=_keys_for(stem, frontmatter),
                path=path,
                themes=_themes(frontmatter),
            )
        )
    return tuple(videos)


def scan_video_drafts(root: Path) -> tuple[VideoDraft, ...]:
    folder = root / DRAFTS_DIR
    if not folder.is_dir():
        return ()
    drafts: list[VideoDraft] = []
    for meta_path in sorted(folder.glob("*/meta.json"), key=lambda item: item.as_posix()):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(meta, dict) or not _text(meta.get("id")):
            continue
        drafts.append(
            VideoDraft(
                id=_text(meta.get("id")),
                title=_text(meta.get("title")),
                duration_s=_duration(meta.get("duration")),
                path=meta_path,
            )
        )
    return tuple(drafts)


def scan_theme_pages(root: Path) -> dict[str, Path]:
    folder = root / THEMES_DIR
    if not folder.is_dir():
        return {}
    pages: dict[str, Path] = {}
    for path in sorted(folder.glob("TH-*.md"), key=lambda item: item.name):
        if THEME_PATTERN.fullmatch(path.stem):
            pages[path.stem] = path
    return pages