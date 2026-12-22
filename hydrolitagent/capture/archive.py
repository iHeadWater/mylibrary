"""Vault writes are serialized by the caller. Each filesystem step can be retried."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from ..topics import cli as topics
from ..topics.config import REFS_FILENAME, Ref, TopicsError, is_redirected, load_refs, render_refs
from ..topics.publish import atomic_write_text
from ..topics.search import Entry
from .source import source_id


def revision(entries: list[Entry], root: Path) -> str:
    rows = [(e.mapping.path.relative_to(root).as_posix(), e.mapping.path.read_text(encoding="utf-8"),
             e.headings) for e in entries]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def note_path(root: Path, identity: str) -> Path:
    path = root
    for part in ("sources", "web", identity + ".md"):
        path = path / part
        if is_redirected(path) or not path.resolve().is_relative_to(root):
            raise TopicsError("PATH_OUTSIDE_VAULT", "拒绝使用重定向的笔记路径")
    return path


def same_link(ref: Ref, identity: str) -> bool:
    if ref.kind != "link":
        return False
    try:
        return source_id(ref.value) == identity
    except TopicsError:
        return False


def lookup(root, entries, identity):
    path = note_path(root, identity)
    rel = path.relative_to(root).as_posix()
    links = [e.mapping.slug for e in entries if any(same_link(r, identity) for r in e.refs)]
    filed = [e.mapping.slug for e in entries if any(
        r.kind == "file" and r.value == rel for r in e.refs)]
    if not path.exists():
        return dict(status="not_found", linked_topics=links)
    verified = []
    for slug in filed:
        page = root / "topics/_generated" / (slug + ".md")
        if (slug in links and page.is_file() and not is_redirected(page)
                and path.name in page.read_text(encoding="utf-8")):
            verified.append(slug)
    return dict(status="already_saved" if verified else "incomplete", note=rel,
                markdown=path.read_text(encoding="utf-8"), topics=verified,
                linked_topics=links, sync="unverified")


def _create_note(path: Path, markdown: str):
    # Atomic create-if-absent. Never replace an existing note (even on recovery).
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(markdown.encode())
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            os.link(temp.name, path)
        finally:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)


def publish(root: Path, entry: Entry, item: dict, *, dry_run: bool) -> dict:
    slug = entry.mapping.slug
    path = note_path(root, item["source_id"])
    rel = path.relative_to(root).as_posix()
    refs_path = entry.mapping.path.parent / REFS_FILENAME
    previous = refs_path.read_bytes() if refs_path.exists() else None
    refs, warnings = load_refs(refs_path)
    if warnings or refs != entry.refs:
        raise TopicsError("REFS_CHANGED", "请核对主题引用后重试")
    extra = []
    if not any(same_link(r, item["source_id"]) for r in refs):
        extra.append(Ref("link", item["url"], item["title"]))
    if not any(r.kind == "file" and r.value == rel for r in refs):
        extra.append(Ref("file", rel, item["title"] + " · 笔记"))
    report = dict(slug=slug, note=rel, sync="unverified")
    if dry_run:
        return dict(report, status="preview", reference=refs_path.relative_to(root).as_posix(),
                    index=f"topics/_generated/{slug}.md")
    if not path.exists():
        _create_note(path, item["markdown"])
    if path.read_text(encoding="utf-8") != item["markdown"]:
        raise TopicsError("NOTE_CONFLICT", "已有不同内容的笔记，保留原件")
    if extra:
        current = refs_path.read_bytes() if refs_path.exists() else None
        if current != previous or is_redirected(refs_path):
            raise TopicsError("REFS_CHANGED", "笔记已保存，引用发生变化，请核对",
                              **report, reference="conflict", index="pending")
        atomic_write_text(refs_path, render_refs([*refs, *extra]))
    if load_refs(refs_path)[0] != tuple([*refs, *extra]):
        raise TopicsError("REFS_CHANGED", "登记后引用与预期不符，请检查")
    try:
        built = topics.build(root, topic=slug)
        page = root / "topics" / "_generated" / (slug + ".md")
        if not built["ok"] or path.name not in page.read_text(encoding="utf-8"):
            raise TopicsError("INDEX_FAILED", "索引未更新")
    except (OSError, TopicsError) as exc:
        raise TopicsError("INDEX_FAILED", "笔记和引用已保存，请检查索引并重试",
                          **report, reference="saved", index="failed") from exc
    return dict(report, status="saved", reference="saved", index="saved",
                message=f"已归入「{entry.mapping.title}」。回复“看全文笔记”可继续阅读。")
