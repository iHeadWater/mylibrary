"""全量主题位置清单（派生记录）。

``topics build`` 把每个主题的 slug、标题与 vault 相对位置写进
``topics/_generated/_topics.json`` 和 ``_topics.md``，让人和 Agent 都能
在不扫描整棵 vault 的前提下找到主题。清单是派生记录，事实源仍是主题目录
与 ``topics/_registry.toml``；它不含绝对路径、时间戳或任何本机信息，
因此同一份 vault 换机器/换路径后重建出的字节一致。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .config import INDEX_FILENAME, TopicsError, TopicMapping

CATALOG_MD = "_topics.md"
CATALOG_JSON = "_topics.json"
SCHEMA_VERSION = 1

GENERATED_DIRNAME = "_generated"


def _relative_posix(target: Path, from_dir: Path) -> str:
    try:
        return Path(os.path.relpath(target, from_dir)).as_posix()
    except ValueError:
        # Windows 跨盘符：保留原样，链接检查会跳过这类目标。
        return target.as_posix()


def _escape_text(text: str) -> str:
    # Markdown list items must stay on one line; titles are free text and may
    # contain newlines/control characters. Collapse them for display only.
    clean = "".join(ch if ord(ch) >= 32 else " " for ch in text)
    clean = " ".join(clean.split())
    return clean.replace("[", r"\[").replace("]", r"\]")


def _vault_rel(path: Path, vault_root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(vault_root).resolve()).as_posix()
    except ValueError as exc:
        raise TopicsError(
            "TOPIC_PATH_OUTSIDE", f"主题路径在 vault 之外：{path}"
        ) from exc


def _entry(
    mapping: TopicMapping,
    vault_root: Path,
    topics_root: Path,
) -> dict:
    topic_dir = mapping.path.parent
    index_path = topic_dir / INDEX_FILENAME
    generated_path = Path(topics_root) / GENERATED_DIRNAME / f"{mapping.slug}.md"
    return {
        "slug": mapping.slug,
        "title": mapping.title,
        "path": _vault_rel(topic_dir, vault_root),
        "registered": bool(mapping.registered),
        "mapping": _vault_rel(mapping.path, vault_root),
        "index": _vault_rel(index_path, vault_root) if index_path.is_file() else None,
        "generated": _vault_rel(generated_path, vault_root),
    }


def _render_markdown(
    entries: list[dict],
    vault_root: Path,
    generated_dir: Path,
    available_generated: set[str] | None,
) -> str:
    lines = [
        "# 主题目录",
        "",
        "> 自动生成，勿手改。来源：`topics/` 与 `topics/_registry.toml`；"
        "重建：`uv run hydrolitagent topics build`。",
        "",
        f"共 {len(entries)} 个主题。",
        "",
    ]
    if not entries:
        lines.append("暂无主题。")
        return "\n".join(lines) + "\n"

    for entry in entries:
        label = "登记位置" if entry["registered"] else "默认位置"
        index_value = entry["index"]
        if index_value is not None:
            index_target = Path(vault_root) / index_value
            title = (
                f"[{_escape_text(entry['title'])}]"
                f"(<{_relative_posix(index_target, generated_dir)}>)"
            )
        else:
            title = _escape_text(entry["title"])
        generated_target = Path(vault_root) / entry["generated"]
        if available_generated is None or entry["slug"] in available_generated:
            generated_link = (
                f"[素材索引](<{_relative_posix(generated_target, generated_dir)}>)"
            )
        else:
            generated_link = "素材索引：尚未生成"
        lines.append(
            f"- {title} · `{entry['slug']}` · `{entry['path']}` · {label} · {generated_link}"
        )
    return "\n".join(lines) + "\n"


def render_catalog(
    mappings: tuple[TopicMapping, ...] | list[TopicMapping],
    vault_root: Path,
    topics_root: Path,
    generated_dir: Path,
    *,
    available_generated: set[str] | None = None,
) -> dict[str, str]:
    """Render the complete topic location catalog.

    Returns ``{CATALOG_JSON: text, CATALOG_MD: text}``. Paths are always
    vault-relative POSIX paths; nothing machine-specific is written.
    ``available_generated`` limits Markdown links to topic pages that exist
    (or are rendered in this run); ``None`` assumes every page will exist.
    """

    vault_root = Path(vault_root).resolve()
    topics_root = Path(topics_root).resolve()
    generated_dir = Path(generated_dir).resolve()
    ordered = sorted(mappings, key=lambda mapping: mapping.slug)
    entries = [_entry(mapping, vault_root, topics_root) for mapping in ordered]

    body = {"schema_version": SCHEMA_VERSION, "topics": entries}
    json_text = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    md_text = _render_markdown(entries, vault_root, generated_dir, available_generated)
    return {CATALOG_JSON: json_text, CATALOG_MD: md_text}
