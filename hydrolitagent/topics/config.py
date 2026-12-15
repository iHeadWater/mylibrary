"""主题目录的配置解析。

主题是人工层：一个目录 = 一个主题，``index.md`` 是入口，``mapping.toml`` 是
主题 ↔ 论文主题页 / 视频笔记的唯一映射。这里只负责把文件读成结构，不碰
``themes/``、``reading/``、``cards/`` 下的任何生成物。
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from hydrolitagent._config import resolve_literature_root

THEME_PATTERN = re.compile(r"TH-[A-Za-z0-9-]+")
SLUG_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")

MAPPING_FILENAME = "mapping.toml"
INDEX_FILENAME = "index.md"

KNOWN_KEYS = frozenset({"topic", "title", "themes", "videos", "subtopics"})
KNOWN_SUBTOPIC_KEYS = frozenset({"title", "videos"})


class TopicsError(RuntimeError):
    """Stable error codes so callers can branch without parsing messages."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.details = details


@dataclass(frozen=True)
class SubTopic:
    slug: str
    title: str
    videos: tuple[str, ...]


@dataclass(frozen=True)
class TopicMapping:
    slug: str
    title: str
    themes: tuple[str, ...]
    videos: tuple[str, ...]
    subtopics: tuple[SubTopic, ...]
    path: Path
    warnings: tuple[dict, ...]


def resolve_topics_root(literature_root: Path | None = None) -> Path:
    """``<产物根>/topics``。主题目录跟着文献产物根走，不另设配置项。"""
    base = Path(literature_root) if literature_root is not None else resolve_literature_root()
    return base / "topics"


def _warn(code: str, message: str, **details) -> dict:
    return {"code": code, "message": message, **details}


def _require_text(table: dict, name: str, *, code: str) -> str:
    value = table.get(name)
    if not isinstance(value, str) or not value.strip():
        raise TopicsError(code, f"{name} 必须是非空字符串")
    return value.strip()


def _text_list(table: dict, name: str, *, item_code: str) -> tuple[str, ...]:
    value = table.get(name, [])
    if not isinstance(value, list):
        raise TopicsError(item_code, f"{name} 必须是字符串数组")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise TopicsError(item_code, f"{name} 含空值或非字符串")
        items.append(item.strip())
    return tuple(items)


def _dedupe(values: tuple[str, ...], name: str, warnings: list[dict]) -> tuple[str, ...]:
    seen: set[str] = set()
    kept: list[str] = []
    for value in values:
        if value in seen:
            warnings.append(_warn("DUPLICATE_VIDEO", f"{name} 重复引用：{value}"))
            continue
        seen.add(value)
        kept.append(value)
    return tuple(kept)


def _check_themes(themes: tuple[str, ...]) -> tuple[str, ...]:
    for theme in themes:
        if not THEME_PATTERN.fullmatch(theme):
            raise TopicsError("MAPPING_THEME_INVALID", f"主题编号不合法：{theme}")
    return themes


def _load_subtopics(raw, warnings: list[dict]) -> tuple[SubTopic, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise TopicsError("MAPPING_SUBTOPIC_INVALID", "subtopics 必须是表")
    result: list[SubTopic] = []
    for slug, value in raw.items():
        if not SLUG_PATTERN.fullmatch(slug):
            raise TopicsError("MAPPING_SUBTOPIC_INVALID", f"子题标识不合法：{slug}")
        if not isinstance(value, dict):
            raise TopicsError("MAPPING_SUBTOPIC_INVALID", f"子题 {slug} 必须是表")
        for key in value:
            if key not in KNOWN_SUBTOPIC_KEYS:
                warnings.append(_warn("UNKNOWN_FIELD", f"子题 {slug} 的未知字段：{key}"))
        title = _require_text(value, "title", code="MAPPING_SUBTOPIC_INVALID")
        videos = _dedupe(
            _text_list(value, "videos", item_code="MAPPING_VIDEO_INVALID"),
            f"子题 {slug}",
            warnings,
        )
        result.append(SubTopic(slug=slug, title=title, videos=videos))
    return tuple(result)


def load_mapping(path: Path) -> TopicMapping:
    """Read one ``mapping.toml``; raise ``TopicsError`` on anything unusable."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        raise TopicsError("MAPPING_UNREADABLE", f"读取失败：{path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise TopicsError("MAPPING_TOML_INVALID", f"TOML 解析失败：{path}") from exc

    if not isinstance(raw, dict):
        raise TopicsError("MAPPING_TOML_INVALID", "顶层必须是表")

    warnings: list[dict] = []
    for key in raw:
        if key not in KNOWN_KEYS:
            warnings.append(_warn("UNKNOWN_FIELD", f"未知字段：{key}"))

    slug = _require_text(raw, "topic", code="MAPPING_FIELD_MISSING")
    if slug != path.parent.name:
        raise TopicsError(
            "MAPPING_TOPIC_MISMATCH",
            f"topic={slug} 与目录名 {path.parent.name} 不一致",
        )
    title = _require_text(raw, "title", code="MAPPING_FIELD_MISSING")
    themes = _check_themes(_text_list(raw, "themes", item_code="MAPPING_THEME_INVALID"))
    videos = _dedupe(
        _text_list(raw, "videos", item_code="MAPPING_VIDEO_INVALID"), "videos", warnings
    )
    subtopics = _load_subtopics(raw.get("subtopics"), warnings)

    return TopicMapping(
        slug=slug,
        title=title,
        themes=themes,
        videos=videos,
        subtopics=subtopics,
        path=path,
        warnings=tuple(warnings),
    )


def load_all_mappings(topics_root: Path) -> tuple[tuple[TopicMapping, ...], tuple[dict, ...]]:
    """Scan ``topics/*/`` directories.

    ``index.md`` marks a topic; ``mapping.toml`` describes it. A directory with
    either one alone is reported, never guessed at.
    """
    if not topics_root.is_dir():
        return (), ()

    mappings: list[TopicMapping] = []
    warnings: list[dict] = []
    for folder in sorted(topics_root.iterdir(), key=lambda item: item.name):
        if not folder.is_dir() or folder.name.startswith((".", "_")):
            continue
        index = folder / INDEX_FILENAME
        mapping_path = folder / MAPPING_FILENAME
        if not mapping_path.is_file():
            if index.is_file():
                warnings.append(
                    _warn("MAPPING_MISSING", "有主题入口但缺 mapping.toml", topic=folder.name)
                )
            continue
        try:
            mapping = load_mapping(mapping_path)
        except TopicsError as exc:
            warnings.append(
                _warn(exc.code, str(exc), topic=folder.name)
            )
            continue
        if not index.is_file():
            warnings.append(
                _warn("TOPIC_INDEX_MISSING", "有 mapping.toml 但缺 index.md", topic=folder.name)
            )
        mappings.append(mapping)
    return tuple(mappings), tuple(warnings)