"""Lightweight, human-written reading cards that share the paper-input metadata.

A brief card is deliberately *not* an evidence card: it has no machine-fields
payload, no page-citation validation and no PASS/reading_verified status.  It
does share the Zotero/PDF identity, the generated ``card_brief.md`` page beside
the evidence ``card.md`` and the same reading-layer index.  The model/agent
writes only the short body; this module owns the metadata snapshot, shape
checks and safe file placement.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from hydrolitagent.cards.pdf_gate import ITEM_KEY_PATTERN
from hydrolitagent.cards.publication import atomic_text, text_hash

SCHEMA_VERSION = 1
OPERATION = "cards_brief"
BRIEFS_DIRNAME = "briefs"
BRIEF_FILENAME = "brief.json"
BRIEF_CARD_FILENAME = "card_brief.md"

DEFAULT_BASIS = "Zotero paper-input + 论文原文；快读卡，未做证据卡校验"

_ALLOWED_ITEM_FIELDS = (
    "item_key",
    "item_type",
    "title",
    "creators",
    "authors_full",
    "date",
    "doi",
    "url",
    "venue",
    "child_count",
)


class BriefError(ValueError):
    """A user-correctable error with a stable machine code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _is_safe_http_url(value: str) -> bool:
    if not value or any(ch.isspace() or ord(ch) < 32 or ch in "<>\"'`" for ch in value):
        return False
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _read_manifest(root: Path) -> set[str]:
    path = root / ".reading-layer.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    files = payload.get("files") if isinstance(payload, dict) else None
    return {item for item in files if isinstance(item, str)} if isinstance(files, list) else set()


def _brief_dir(root: Path, key: str) -> Path:
    if not isinstance(key, str) or not ITEM_KEY_PATTERN.fullmatch(key):
        raise BriefError("BRIEF_INVALID_KEY", "Zotero item key 必须是 8 位大写字母或数字")
    briefs = root / BRIEFS_DIRNAME
    if briefs.is_symlink() or (briefs.exists() and not briefs.is_dir()):
        raise BriefError("BRIEF_PATH_UNSAFE", "产物根下的 briefs 不是安全目录")
    directory = briefs / key
    try:
        resolved = directory.resolve()
        resolved.relative_to(root.resolve())
    except (OSError, ValueError) as exc:
        raise BriefError("BRIEF_PATH_UNSAFE", "快读卡记录路径越出产物根") from exc
    if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
        raise BriefError("BRIEF_PATH_UNSAFE", "快读卡记录路径不是安全目录")
    return directory


def _load_paper_input(paper_input: str | Path) -> tuple[dict[str, Any], str, str, dict[str, Any]]:
    try:
        record = json.loads(Path(paper_input).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise BriefError("PAPER_INPUT_UNREADABLE", f"读不了 paper-input：{exc}") from exc
    if not isinstance(record, dict):
        raise BriefError("PAPER_INPUT_NOT_READY", "paper-input 必须是 JSON 对象")
    if (
        record.get("schema_version") != 1
        or record.get("operation") != "paper_input"
        or record.get("ok") is not True
        or record.get("status") != "READY"
    ):
        raise BriefError("PAPER_INPUT_NOT_READY", "paper-input 必须是 READY 的单篇输入记录")
    item = record.get("item")
    pdf = record.get("pdf")
    if not isinstance(item, dict) or not isinstance(pdf, dict):
        raise BriefError("PAPER_INPUT_NOT_READY", "paper-input 缺少 item 或 pdf 信息")
    key = item.get("item_key")
    attachment_key = pdf.get("attachment_key")
    if not isinstance(key, str) or not ITEM_KEY_PATTERN.fullmatch(key):
        raise BriefError("BRIEF_INVALID_KEY", "Zotero item key 必须是 8 位大写字母或数字")
    if not isinstance(attachment_key, str) or not ITEM_KEY_PATTERN.fullmatch(attachment_key):
        raise BriefError("BRIEF_INVALID_KEY", "PDF 附件 key 不合法")
    # Deliberately whitelist fields: local_path / host paths never enter a brief.
    item_snapshot = {name: item.get(name) for name in _ALLOWED_ITEM_FIELDS if name in item}
    size = pdf.get("file_size_bytes")
    if not isinstance(size, int) or isinstance(size, bool):
        size = pdf.get("size_bytes")
    source = {
        "item": item_snapshot,
        "attachment_key": attachment_key,
        "pdf_sha256": pdf.get("sha256") if isinstance(pdf.get("sha256"), str) else None,
        "pdf_size_bytes": size if isinstance(size, int) and not isinstance(size, bool) else None,
    }
    return source, key, attachment_key, record


def _lines_outside_fences(text: str) -> list[str]:
    """Lines that can carry headings, ignoring CommonMark fenced code blocks."""

    lines: list[str] = []
    fence_char = ""
    fence_len = 0
    for line in text.split("\n"):
        marker = re.match(r"[ \t]*(`{3,}|~{3,})", line)
        if fence_len:
            if marker and marker.group(1)[0] == fence_char and len(marker.group(1)) >= fence_len:
                fence_char, fence_len = "", 0
            continue
        if marker:
            fence_char, fence_len = marker.group(1)[0], len(marker.group(1))
            continue
        lines.append(line)
    return lines


def _read_body(path: str | Path) -> str:
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise BriefError("BODY_UNREADABLE", f"读不了正文文件：{exc}") from exc
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise BriefError("BODY_EMPTY", "正文不能为空")
    lines = _lines_outside_fences(text)
    if any(
        re.match(r"^#[ \t]", line)
        or (index > 0 and re.match(r"^[ \t]*=+[ \t]*$", line) and lines[index - 1].strip())
        for index, line in enumerate(lines)
    ):
        raise BriefError("BODY_HAS_H1", "正文不要自带 H1 标题；标题与题录由卡片生成器写入")
    if not any(re.match(r"^##[ \t]", line) for line in lines):
        raise BriefError("BODY_MISSING_H2", "正文至少需要一个 H2 小节（如 `## 一句话`）")
    visible = re.sub(r"(?m)^#{1,6}[ \t]+.*$", "", text)
    visible = re.sub(r"\s+", "", visible)
    if len(visible) < 40:
        raise BriefError("BODY_TOO_SHORT", "正文过短，无法作为一张快读卡")
    if re.fullmatch(r"(todo|tbd|placeholder|待补充|待写|待完善)+", visible.casefold().strip(".-_。！？!?")):
        raise BriefError("BODY_PLACEHOLDER", "正文仍是占位内容")
    return text + "\n"


def _parse_links(links: Sequence[str]) -> list[dict[str, str]]:
    parsed_links: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in links:
        if not isinstance(raw, str) or "=" not in raw:
            raise BriefError("LINK_INVALID", "链接必须是 `标签=http(s)://...` 的形式")
        label, _, url = raw.partition("=")
        label, url = label.strip(), url.strip()
        if (
            not label
            or len(label) > 40
            or any(ord(ch) < 32 for ch in label)
            or not _is_safe_http_url(url)
        ):
            raise BriefError("LINK_INVALID", f"链接不合法：{raw!r}")
        pair = (label, url)
        if pair not in seen:
            seen.add(pair)
            parsed_links.append({"label": label, "url": url})
    return parsed_links


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def save_brief(
    paper_input: str | Path,
    body_path: str | Path,
    *,
    root: str | Path,
    links: Sequence[str] = (),
    basis: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Save one brief record; the reading page is rebuilt by ``cards index``."""

    root = Path(root).expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise BriefError("BRIEF_ROOT_INVALID", "产物根不是目录")
    source, key, attachment_key, _ = _load_paper_input(paper_input)
    body = _read_body(body_path)
    parsed_links = _parse_links(links)
    basis_text = basis.strip() if isinstance(basis, str) and basis.strip() else DEFAULT_BASIS

    directory = _brief_dir(root, key)
    record_path = directory / BRIEF_FILENAME
    if record_path.is_symlink():
        raise BriefError("BRIEF_PATH_UNSAFE", "brief.json 不能是符号链接")

    card_rel = f"cards/{key}/{BRIEF_CARD_FILENAME}"
    card_path = root / "cards" / key / BRIEF_CARD_FILENAME
    try:
        card_path.parent.resolve().relative_to(root)
    except (OSError, ValueError) as exc:
        raise BriefError("BRIEF_PATH_UNSAFE", "快读卡页面路径越出产物根") from exc
    if card_path.is_symlink():
        raise BriefError("BRIEF_PATH_UNSAFE", "card_brief.md 不能是符号链接")
    owned = _read_manifest(root)
    if card_path.exists() and card_rel not in owned:
        raise BriefError("BRIEF_TARGET_OCCUPIED", "目标 card_brief.md 不是本工具生成的文件，拒绝覆盖")

    existing = _read_record(record_path) if record_path.exists() else None
    if record_path.exists():
        if existing is None:
            raise BriefError("BRIEF_RECORD_INVALID", "已有 brief.json 无法读取，拒绝覆盖")
        if existing.get("kind") != "brief" or existing.get("parent_key") != key:
            raise BriefError("BRIEF_RECORD_INVALID", "已有 brief.json 不是本论文的快读卡记录，拒绝覆盖")
    created_at = date.today().isoformat()
    if (
        isinstance(existing, dict)
        and isinstance(existing.get("created_at"), str)
        and re.fullmatch(r"\d{4}-\d{2}-\d{2}", existing["created_at"])
    ):
        created_at = existing["created_at"]
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "brief",
        "parent_key": key,
        "created_at": created_at,
        "source": source,
        "body_markdown": body,
        "body_sha256": text_hash(body),
        "meta": {"basis": basis_text, "links": parsed_links},
    }
    if existing == record:
        return {
            "schema_version": 1,
            "operation": OPERATION,
            "ok": True,
            "action": "unchanged",
            "parent_key": key,
            "card_path": card_rel,
            "brief_path": record_path.relative_to(root).as_posix(),
            "body_sha256": record["body_sha256"],
        }
    if existing is not None and not force:
        raise BriefError("BRIEF_EXISTS", "该论文已有内容不同的快读卡；如需更新请加 --force")

    atomic_text(record_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return {
        "schema_version": 1,
        "operation": OPERATION,
        "ok": True,
        "action": "updated" if existing is not None else "created",
        "parent_key": key,
        "card_path": card_rel,
        "brief_path": record_path.relative_to(root).as_posix(),
        "body_sha256": record["body_sha256"],
    }
