"""Validate host-supplied material, derive a stable identity and render a portable note."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from ..topics.config import TopicsError


def text(value, limit=500):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value):
        raise TopicsError("INVALID_INPUT", "请检查必填文本和长度")
    return " ".join(value.split())


def canonical(url: str) -> str:
    """Keep query order and encoding (even repeated parameters). Drop only known trackers."""
    try:
        if not isinstance(url, str) or not url or len(url) > 4096 or re.search(r'[\s<>\\\x00-\x1f\x7f\ud800-\udfff]', url):
            raise ValueError
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None:
            raise ValueError
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if parts.port is not None and parts.port != (443 if parts.scheme == "https" else 80):
            host += f":{parts.port}"
    except ValueError as exc:
        raise TopicsError("INVALID_URL", "只接受无登录凭据的 HTTP(S) 网页链接") from exc
    args = []
    for param in parts.query.split("&"):
        key = unquote_plus(param.partition("=")[0]).casefold()
        if not key.startswith("utm_") and key not in {"fbclid", "gclid"}:
            args.append(param)
    route = parts.fragment if parts.fragment.startswith(("/", "!/")) else ""
    return urlunsplit((parts.scheme, host, parts.path or "/", "&".join(args), route))


def source_id(url: str) -> str:
    return hashlib.sha256(canonical(url).encode()).hexdigest()


def _literal(value: str) -> str:
    return re.sub(r"([\\\x60*_[\]<>!|])", r"\\\1", value)


def draft(payload: dict) -> dict:
    source = payload.get("source")
    if payload.get("schema_version") != 1 or not isinstance(source, dict):
        raise TopicsError("INVALID_INPUT", "需要 schema_version=1 和 source")
    url = source.get("url")
    identity = source_id(url)
    url = urlsplit(url).scheme + url[url.index(":"):]
    title = text(source.get("title"), 240)
    coverage = source.get("coverage")
    labels = {"title": "仅见标题", "excerpt": "仅依据摘录", "abstract": "仅依据摘要", "full": "已读全文"}
    if not isinstance(coverage, str) or coverage not in labels:
        raise TopicsError("INVALID_INPUT", "请说明实际阅读范围")
    passages = source.get("passages", [])
    if not isinstance(passages, list) or len(passages) > 30:
        raise TopicsError("INVALID_INPUT", "最多提供 30 条原文摘录")
    evidence = {}
    for row in passages:
        if not isinstance(row, dict):
            raise TopicsError("INVALID_INPUT", "摘录格式错误")
        key = text(row.get("id"), 64)
        if not re.fullmatch(r"[\w.-]+", key) or key in evidence:
            raise TopicsError("INVALID_CITATION", "摘录编号重复或无效")
        evidence[key] = text(row.get("text"), 2000)

    note = payload.get("note")
    lines = [f"# {_literal(title)}", f"[原文](<{url}>) · {labels[coverage]}"]
    if coverage == "title":
        if note or evidence:
            raise TopicsError("INVALID_INPUT", "只有标题时不能生成正文笔记")
        summary = "仅见标题，暂无正文依据。"
    else:
        if not evidence:
            raise TopicsError("INVALID_CITATION", "请提供可定位的原文摘录")
        if note is None:
            note = {"summary": "原文摘录：" + next(iter(evidence.values())), "citations": list(evidence)}
        if not isinstance(note, dict):
            raise TopicsError("INVALID_INPUT", "笔记格式错误")
        summary = text(note.get("summary"), 2400)
        ids = note.get("citations")
        if not isinstance(ids, list) or not ids or any(not isinstance(k, str) or k not in evidence for k in ids):
            raise TopicsError("INVALID_CITATION", "笔记需引用已有段落编号")
        lines.append("## 要点\n\n" + _literal(summary))
        for field, label in (("relation", "与主题的关系（解读）"), ("limits", "局限和待核查事项")):
            if field in note:
                lines.append(f"## {label}\n\n" + _literal(text(note[field], 1200)))
        lines.append("## 原文依据")
        for key in dict.fromkeys(ids):
            lines.append(f"> [{key}] {_literal(evidence[key])}")
    return dict(source_id=identity, url=url, title=title, coverage=coverage,
                summary=summary, markdown="\n\n".join(lines) + "\n",
                query=" ".join([title, summary, *evidence.values()]))


def message(item: dict, candidates: list[dict]) -> str:
    lines = [item["title"], item["summary"][:240], item["url"]]
    if item["coverage"] in {"excerpt", "abstract"}:
        lines[1] = ("仅依据摘录：" if item["coverage"] == "excerpt" else "仅依据摘要：") + lines[1]
    for i, candidate in enumerate(candidates, 1):
        lines.append(f"{i}. {candidate['title']}（{candidate['matched'][0]}）")
    if item["coverage"] == "title":
        lines.append("请提供正文或可访问的链接。")
    elif candidates:
        lines.append("回复编号归档，回复“只看”或“取消”不保存。")
    else:
        lines.append("没有匹配主题。可指定已有主题，或回复“只看”。")
    return "\n".join(lines)
