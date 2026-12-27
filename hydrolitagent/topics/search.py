"""Deterministic, read-only topic retrieval from source files (no generated index)."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .config import (
    INDEX_FILENAME, REFS_FILENAME, Ref, TopicMapping, TopicsError,
    is_redirected, load_all_mappings, load_refs, resolve_topics_root,
    topic_video_ids,
)


@dataclass(frozen=True)
class Entry:
    mapping: TopicMapping
    headings: tuple[str, ...]
    refs: tuple[Ref, ...]


def catalog(vault: Path) -> list[Entry]:
    root = resolve_topics_root(vault)
    if is_redirected(root) or is_redirected(root / "_registry.toml"):
        raise TopicsError("TOPIC_DIR_REDIRECTED", "主题根或注册表不可为链接")
    mappings, warnings = load_all_mappings(root, vault_root=vault)
    for warning in warnings:
        if warning["code"] != "TOPIC_INDEX_MISSING":
            raise TopicsError(warning["code"], warning["message"])
    entries = []
    for mapping in mappings:
        folder = mapping.path.parent
        index, refs = folder / INDEX_FILENAME, folder / REFS_FILENAME
        if any(is_redirected(p) or not p.resolve().is_relative_to(vault)
               for p in (mapping.path, index, refs)):
            raise TopicsError("TOPIC_PATH_OUTSIDE", "拒绝读取重定向的主题文件")
        headings = ()
        if index.is_file():
            lines = index.read_text(encoding="utf-8-sig").splitlines()
            headings = tuple(line.lstrip("# ").strip() for line in lines if line.startswith("#"))
        entries.append(Entry(mapping, headings, load_refs(refs)[0]))
    return entries


def discover_topics(vault: Path) -> list[Entry]:
    """Discover all topics with their real (including registered) paths."""
    return catalog(vault)


def topics_for_videos(
    entries: Sequence[Entry], keys: Iterable[str]
) -> list[Entry]:
    """Return entries whose video membership intersects any of ``keys``."""
    wanted = {key for key in keys if isinstance(key, str) and key}
    if not wanted:
        return []
    return [
        entry
        for entry in entries
        if wanted & set(topic_video_ids(entry.mapping, entry.refs))
    ]


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _terms(text: str) -> set[str]:
    tokens = set()
    for word in re.findall(r"[一-鿿]+|[a-z0-9]+", text):
        if word[0] >= "一":
            tokens.update(word[i:i + 2] for i in range(len(word) - 1))
        else:
            tokens.add(word)
    return tokens


def _fields(entry: Entry):
    m = entry.mapping
    yield 5, "主题", m.title
    yield 5, "标识", m.slug
    for sub in m.subtopics:
        yield 4, "子题", sub.title
    for heading in entry.headings:
        yield 3, "路线", heading
    for ref in entry.refs:
        yield 2, "素材", ref.title


def rank(
    entries: list[Entry], query: str, limit: int = 3,
    *, format_match: Callable[[str], str] = str,
) -> list[dict]:
    query = _normalize(query)
    if not query or not 1 <= limit <= 50:
        raise TopicsError("SEARCH_INVALID", "请输入关键词，返回数量须在 1–50 之间")
    terms = _terms(query)
    results = []
    for entry in entries:
        matches = []
        for weight, label, value in _fields(entry):
            normalized = _normalize(value)
            exact = weight == 5 and normalized == query
            hits = _terms(normalized) & terms
            if exact or hits:
                matches.append(((exact, weight, len(hits)), f"{label} · {format_match(value)[:100]}"))
        if matches:
            matches.sort(key=lambda pair: pair[0], reverse=True)
            best = matches[0][0]
            results.append((best, dict(slug=entry.mapping.slug, title=entry.mapping.title,
                                      exact=best[0], matched=[m[1] for m in matches[:3]])))
    # load_all_mappings supplies slug order, retained on equal scores.
    results.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in results[:limit]]
