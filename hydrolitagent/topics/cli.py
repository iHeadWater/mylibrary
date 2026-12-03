"""``hydrolitagent topics`` 子命令：构建主题素材索引。

只写 ``topics/_generated/``；不碰主题池、阅读层与证据链。
退出码：0 成功；2 配置错误或生成物被手改；3 生成成功但有断链。
"""

from __future__ import annotations

import argparse
import json
import sys

from hydrolitagent._config import resolve_literature_root

from .config import TopicsError, load_all_mappings, resolve_topics_root
from .publish import publish
from .render import render_topic
from .scan import scan_theme_pages, scan_video_drafts, scan_videos

CONFIG_ERROR_CODES = frozenset(
    {
        "MAPPING_MISSING",
        "MAPPING_UNREADABLE",
        "MAPPING_TOML_INVALID",
        "MAPPING_FIELD_MISSING",
        "MAPPING_TOPIC_MISMATCH",
        "MAPPING_THEME_INVALID",
        "MAPPING_VIDEO_INVALID",
        "MAPPING_SUBTOPIC_INVALID",
    }
)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hydrolitagent topics",
        description="从 topics/*/mapping.toml 生成主题素材索引（只写 topics/_generated/）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build = subparsers.add_parser("build", help="扫描主题映射并生成素材索引")
    build.add_argument("--dry-run", action="store_true", help="只计算，不写文件")
    build.add_argument("--topic", help="只构建指定主题（slug）")
    build.add_argument("--json", action="store_true", help="输出机器可读报告")
    build.add_argument("--quiet", action="store_true", help="只输出错误")
    return parser


def _topic_entry(mapping, result, outcome) -> dict:
    name = result.filename
    return {
        "slug": mapping.slug,
        "title": mapping.title,
        "generated": name,
        "videos": result.video_count,
        "missing_videos": list(result.missing_videos),
        "missing_themes": list(result.missing_themes),
        "conflicts": list(result.conflicts),
        "written": [name] if name in outcome.written else [],
        "unchanged": [name] if name in outcome.unchanged else [],
        "removed": [name] if name in outcome.removed else [],
        "dirty": [name] if name in outcome.dirty else [],
    }


def _empty_report(dry_run: bool, *, error: str, topic: str | None) -> dict:
    return {
        "operation": "topics_build",
        "ok": False,
        "dry_run": dry_run,
        "error": error,
        "topic": topic,
        "topics": [],
        "unfiled_videos": [],
        "drafts": [],
        "conflicts": [],
        "warnings": [],
        "dirty": [],
        "removed": [],
        "reading_layer": {"ok": True, "broken_links": []},
        "exit_code": 2,
    }


def build(literature_root, *, topic: str | None = None, dry_run: bool = False) -> dict:
    root = resolve_topics_root(literature_root)
    all_mappings, warnings = load_all_mappings(root)

    videos = scan_videos(literature_root)
    theme_pages = scan_theme_pages(literature_root)
    drafts = scan_video_drafts(literature_root)

    # 引用关系按全部主题计算：`--topic` 只决定渲染谁，不改变「哪些视频已被归类」。
    referenced: set[str] = set()
    own_refs: dict[str, set[str]] = {}
    for mapping in all_mappings:
        refs = set(mapping.videos)
        for sub in mapping.subtopics:
            refs.update(sub.videos)
        own_refs[mapping.slug] = refs
        referenced.update(refs)
    unfiled = [video for video in videos if not set(video.keys) & referenced]

    if topic is not None:
        mappings = tuple(mapping for mapping in all_mappings if mapping.slug == topic)
        if not mappings:
            topic_warnings = [warning for warning in warnings if warning.get("topic") == topic]
            if topic_warnings:
                report = _empty_report(dry_run, error=topic_warnings[0]["code"], topic=topic)
                report["warnings"] = topic_warnings
                return report
            return _empty_report(dry_run, error="TOPIC_NOT_FOUND", topic=topic)
    else:
        mappings = all_mappings

    rendered: dict[str, str] = {}
    rendered_results: list[tuple] = []
    for mapping in mappings:
        others = frozenset(referenced - own_refs[mapping.slug])
        result = render_topic(
            mapping, videos, theme_pages, other_referenced=others
        )
        rendered[result.filename] = result.text
        rendered_results.append((mapping, result))

    outcome = publish(root, rendered, dry_run=dry_run, prune=topic is None)
    entries = [
        _topic_entry(mapping, result, outcome) for mapping, result in rendered_results
    ]

    selected = {mapping.slug for mapping in mappings}
    all_warnings = [
        warning
        for warning in warnings
        if topic is None or warning.get("topic") == topic or warning.get("topic") in selected
    ]
    for mapping in mappings:
        all_warnings.extend({**warning, "topic": mapping.slug} for warning in mapping.warnings)

    broken = list(dict.fromkeys(
        theme for entry in entries for theme in entry["missing_themes"]
    ))
    config_error = any(warning["code"] in CONFIG_ERROR_CODES for warning in all_warnings)
    dirty = list(outcome.dirty)

    if config_error or dirty:
        code = 2
    elif broken:
        code = 3
    else:
        code = 0

    return {
        "operation": "topics_build",
        "ok": code == 0,
        "dry_run": dry_run,
        "topics": entries,
        "unfiled_videos": [video.title for video in unfiled],
        "drafts": [
            {"id": draft.id, "title": draft.title} for draft in drafts
        ],
        "conflicts": [
            conflict for entry in entries for conflict in entry["conflicts"]
        ],
        "warnings": all_warnings,
        "dirty": dirty,
        "removed": list(outcome.removed),
        "reading_layer": {"ok": not broken, "broken_links": broken},
        "exit_code": code,
    }


def _print_human(report: dict, quiet: bool) -> None:
    if report.get("error"):
        print(f"ERROR {report['error']}（topic={report.get('topic')}）", file=sys.stderr)
        for warning in report.get("warnings", []):
            print(f"WARN {warning['code']}: {warning['message']}", file=sys.stderr)
        return
    if not quiet:
        for entry in report["topics"]:
            print(f"OK  {entry['slug']} → _generated/{entry['generated']}（视频 {entry['videos']}）")
        if report["unfiled_videos"]:
            print(f"未归类视频：{len(report['unfiled_videos'])} 条")
        if report["drafts"]:
            print(f"尚未入库的草稿：{len(report['drafts'])} 条（先跑 video-notes import）")
    for warning in report["warnings"]:
        print(f"WARN {warning['code']}: {warning['message']}", file=sys.stderr)
    for broken in report["reading_layer"]["broken_links"]:
        print(f"BROKEN 缺失主题页：{broken}", file=sys.stderr)
    for name in report.get("dirty", []):
        print(f"DIRTY 生成文件被手改，未覆盖：{name}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parser().parse_args(argv)
    try:
        report = build(
            resolve_literature_root(), topic=args.topic, dry_run=args.dry_run
        )
    except TopicsError as exc:
        if args.json:
            print(
                json.dumps(
                    {
                        "operation": "topics_build",
                        "ok": False,
                        "dry_run": args.dry_run,
                        "error": exc.code,
                        "message": str(exc),
                        "topics": [],
                        "unfiled_videos": [],
                        "drafts": [],
                        "conflicts": [],
                        "warnings": [],
                        "dirty": [],
                        "removed": [],
                        "reading_layer": {"ok": True, "broken_links": []},
                        "exit_code": 2,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"ERROR {exc.code}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human(report, args.quiet)
    return int(report.get("exit_code", 2))