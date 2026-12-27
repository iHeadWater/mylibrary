"""扫描人工主题索引需要的三类素材。

只读：视频笔记（已入库）、视频草稿（未入库提醒）、论文主题阅读页。解析不做完整
YAML；只认本工具用到的扁平标量与列表，够用且行为可预测。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from hydrolitagent.literature.video_notes.links import read_link

from .config import MATERIALS_DIRNAME, Ref, TopicsError, is_redirected, resolve_in_vault

BV_PATTERN = re.compile(r"BV[0-9A-Za-z]{10}")
YOUTUBE_KEY_PATTERN = re.compile(r"youtube-[A-Za-z0-9_-]{11}")
LOCAL_KEY_PATTERN = re.compile(r"local-[a-f0-9]{10}")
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
    player_url: str | None = None
    source_id: str = ""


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
        identity = normalize_video_id(bare)
        # A filename stem stays a legacy alias only when it is not another
        # stable video ID (e.g. a foreign BV/local/YouTube ID).
        if not is_video_id(stem) or normalize_video_id(stem) == identity:
            keys.append(stem)
        return _unique(keys)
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
                player_url=read_link(text),
                source_id=source_id,
            )
        )
    return tuple(videos)


def video_identity(video: VideoNote) -> str:
    """Return the bare stable identity declared by actual ``source_id``."""
    raw = video.source_id.strip()
    if raw.startswith("video:"):
        return raw.split(":", 1)[1].strip()
    return raw


def normalize_video_id(value: str) -> str:
    """Strip surrounding whitespace and a legacy ``video:`` prefix."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("video:"):
        text = text[len("video:"):].strip()
    return text


def is_video_id(value: str) -> bool:
    """True when ``value`` is a supported standalone stable video ID."""
    normalized = normalize_video_id(value)
    if not normalized:
        return False
    return any(
        pattern.fullmatch(normalized)
        for pattern in (YOUTUBE_KEY_PATTERN, BV_PATTERN, LOCAL_KEY_PATTERN)
    )


def identify_video_link(value: str) -> str | None:
    """Return the exact stable ID for a supported single-video URL, else None.

    Delegates to the shared ``online.identify`` rules without following
    redirects or touching the network.
    """
    from hydrolitagent.literature.video_notes import online

    try:
        return normalize_video_id(online.identify(value))
    except online.SourceError:
        return None


def video_aliases(video: VideoNote) -> tuple[str, ...]:
    """Safe matching aliases for a resolved note (actual ID + legacy names).

    A different strong video ID embedded in a filename/title never becomes an
    alias of a note that already has an actual ``source_id``.
    """
    identity = video_identity(video)
    aliases: list[str] = []

    def add(value: str) -> None:
        normalized = normalize_video_id(value)
        if not normalized:
            return
        if identity and normalized != identity and is_video_id(normalized):
            return
        if normalized not in aliases:
            aliases.append(normalized)

    if identity:
        add(identity)
    for key in video.keys:
        add(key)
    return tuple(aliases)


def video_matches(video: VideoNote, key: str) -> bool:
    """Match an actual source ID or an existing alias, never a fuzzy title."""
    if not isinstance(key, str) or not key:
        return False
    wanted = normalize_video_id(key)
    if not wanted:
        return False
    identity = video_identity(video)
    if identity and wanted == identity:
        return True
    if YOUTUBE_KEY_PATTERN.fullmatch(wanted):
        return not identity and "video:" + wanted in video.keys
    return wanted in video_aliases(video)


@dataclass(frozen=True)
class VideoIndex:
    """One-pass lookup index for video IDs, aliases and duplicate identities."""

    _items: tuple[VideoNote, ...]
    _by_identity: dict[str, tuple[int, ...]]
    _by_alias: dict[str, tuple[int, ...]]
    _derived: tuple[tuple[str, ...], ...]
    _by_legacy_identity: dict[str, tuple[int, ...]]

    def match(self, key: str) -> tuple[VideoNote, ...]:
        wanted = normalize_video_id(key) if isinstance(key, str) else ""
        if not wanted:
            return ()
        exact = self._by_identity.get(wanted)
        if exact:
            return tuple(self._items[index] for index in exact)
        candidates = self._by_alias.get(wanted)
        if not candidates:
            return ()
        if YOUTUBE_KEY_PATTERN.fullmatch(wanted):
            candidates = tuple(
                index
                for index in candidates
                if not video_identity(self._items[index])
                and "video:" + wanted in self._items[index].keys
            )
            if not candidates:
                return ()
        expanded: set[int] = set()
        for index in candidates:
            identity = video_identity(self._items[index])
            if identity:
                shared = self._by_identity.get(identity)
                if shared and len(shared) > 1:
                    expanded.update(shared)
                else:
                    expanded.add(index)
                continue
            explicit: set[int] = set()
            ambiguous: set[int] = set()
            for derived_id in self._derived[index]:
                declared = self._by_identity.get(derived_id)
                if declared:
                    explicit.update(declared)
                    continue
                legacy = self._by_legacy_identity.get(derived_id)
                if legacy and len(legacy) > 1:
                    ambiguous.update(legacy)
            if explicit:
                expanded.update(explicit)
            elif ambiguous:
                expanded.update(ambiguous)
            else:
                expanded.add(index)
        return tuple(self._items[index] for index in sorted(expanded))

    def resolved_aliases(self, video: VideoNote) -> tuple[str, ...]:
        """Normalized aliases whose full-index lookup uniquely resolves to ``video``."""
        candidates: list[str] = []

        def add(value: str) -> None:
            normalized = normalize_video_id(value)
            if normalized and normalized not in candidates:
                candidates.append(normalized)

        for alias in video_aliases(video):
            add(alias)
        identity = video_identity(video)
        if identity:
            for index in self._by_legacy_identity.get(identity, ()):
                for alias in video_aliases(self._items[index]):
                    add(alias)
        resolved: list[str] = []
        for alias in candidates:
            matches = self.match(alias)
            if len(matches) == 1 and matches[0] == video:
                resolved.append(alias)
        return tuple(resolved)


def build_video_index(videos: Iterable[VideoNote]) -> VideoIndex:
    """Build a per-render lookup index once instead of scanning per reference."""
    items = tuple(videos)
    identities: dict[str, list[int]] = {}
    aliases: dict[str, list[int]] = {}
    derived: list[tuple[str, ...]] = []
    legacy_identities: dict[str, list[int]] = {}
    for index, video in enumerate(items):
        identity = video_identity(video)
        if identity:
            identities.setdefault(identity, []).append(index)
        safe_aliases = video_aliases(video)
        if identity:
            for alias in safe_aliases:
                if alias != identity:
                    aliases.setdefault(alias, []).append(index)
            derived.append(())
        else:
            strong = tuple(alias for alias in safe_aliases if is_video_id(alias))
            derived.append(strong)
            for derived_id in strong:
                legacy_identities.setdefault(derived_id, []).append(index)
            for alias in safe_aliases:
                aliases.setdefault(alias, []).append(index)
    return VideoIndex(
        items,
        {key: tuple(value) for key, value in identities.items()},
        {key: tuple(value) for key, value in aliases.items()},
        tuple(derived),
        {key: tuple(value) for key, value in legacy_identities.items()},
    )


def match_videos(videos: Iterable[VideoNote], key: str) -> tuple[VideoNote, ...]:
    """Prefer exact actual source IDs; fall back to existing aliases."""
    return build_video_index(videos).match(key)


def video_paths(root: Path, key: str) -> list[Path]:
    """Resolve a stable video identifier across PC and gateway imports."""
    return [video.path for video in match_videos(scan_videos(root), key)]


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


# ---------------------------------------------------------------- 主题素材
@dataclass(frozen=True)
class Material:
    """``topics/<slug>/materials/`` 下的一个自有文件。"""

    path: Path
    rel: str  # 相对 materials/ 的 POSIX 路径
    group: str  # 一级子目录名；平铺为空
    name: str


@dataclass(frozen=True)
class ResolvedFileRef:
    """``refs.toml`` 里 ``kind=file`` 的解析结果。"""

    ref: Ref
    path: Path | None
    status: str  # ok | missing | outside


def scan_materials(topic_dir: Path) -> tuple[Material, ...]:
    """Recursively list ``materials/``; hidden entries, links and junctions are ignored."""
    root = Path(topic_dir) / MATERIALS_DIRNAME
    if not root.is_dir() or is_redirected(root):
        return ()

    items: list[Material] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in children:
            if entry.name.startswith("."):
                continue
            path = Path(entry.path)
            if is_redirected(path):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            rel = path.relative_to(root).as_posix()
            group = rel.split("/", 1)[0] if "/" in rel else ""
            items.append(
                Material(path=path, rel=rel, group=group, name=path.name)
            )
    items.sort(key=lambda item: item.rel)
    return tuple(items)


def resolve_refs(
    vault_root: Path, refs: tuple[Ref, ...]
) -> tuple[ResolvedFileRef | Ref, ...]:
    """Resolve ``kind=file`` refs; other kinds pass through untouched."""
    out: list[ResolvedFileRef | Ref] = []
    for ref in refs:
        if ref.kind != "file":
            out.append(ref)
            continue
        try:
            target = resolve_in_vault(
                vault_root, ref.value, code="REF_INVALID", label="file 引用"
            )
        except TopicsError:
            out.append(ResolvedFileRef(ref=ref, path=None, status="outside"))
            continue
        if target.is_file():
            out.append(ResolvedFileRef(ref=ref, path=target, status="ok"))
        else:
            out.append(ResolvedFileRef(ref=ref, path=None, status="missing"))
    return tuple(out)
