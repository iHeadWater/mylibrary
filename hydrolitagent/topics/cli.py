"""``hydrolitagent topics`` 子命令：主题新建、素材入口、索引构建与只读位置查询。

- ``build`` 只写 ``topics/_generated/``；
- ``new`` 只在主题目录里缺文件时生成脚手架，必要时登记 ``_registry.toml``；
- ``add`` 复制/移动本地素材或写 ``refs.toml``，再重建当前主题；
- ``remove`` 删引用或把 ``materials/`` 里的文件移到 ``<vault>/.trash/``。
- ``list`` / ``show`` 只读：从目录 + 注册表解析主题位置，不写盘；索引缺失时提示 build。

退出码：0 成功；2 配置/参数错误或生成物被手改；3 生成成功但有断链。
"""

from __future__ import annotations

import argparse
import filecmp
import json
import os
import shutil
import sys
from pathlib import Path

from hydrolitagent._config import resolve_literature_root

from . import vault as vaults
from .catalog import CATALOG_JSON, CATALOG_MD, render_catalog
from .config import (
    INDEX_FILENAME,
    MAPPING_FILENAME,
    MATERIALS_DIRNAME,
    REFS_FILENAME,
    REGISTRY_FILENAME,
    SLUG_PATTERN,
    Ref,
    RegisteredTopic,
    TopicsError,
    is_redirected,
    load_all_mappings,
    load_refs,
    load_registry,
    parse_refs,
    render_refs,
    render_registry,
    resolve_in_vault,
    resolve_topics_root,
    topic_video_ids,
    toml_string,
)
from .publish import atomic_write_text, publish, require_owned
from .render import render_topic
from .scan import (
    BV_PATTERN,
    ResolvedFileRef,
    resolve_refs,
    scan_materials,
    scan_theme_pages,
    scan_video_drafts,
    scan_videos,
    video_paths,
)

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
        "REGISTRY_UNREADABLE",
        "REGISTRY_TOML_INVALID",
        "REGISTRY_VERSION_UNSUPPORTED",
        "REGISTRY_ENTRY_INVALID",
        "REGISTRY_DUPLICATE_SLUG",
        "REGISTRY_PATH_MISSING",
        "REGISTRY_PATH_OUTSIDE",
        "TOPIC_DUPLICATE_SLUG",
        "TOPIC_DIR_REDIRECTED",
        "TOPIC_PATH_OUTSIDE",
        "REFS_UNREADABLE",
        "REFS_TOML_INVALID",
        "REF_INVALID",
        "FILE_OUTSIDE_VAULT",
    }
)

REFS_HEADER = "# 由 topics add 维护；可手改，下次写入会规范化。\n"


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hydrolitagent topics",
        description="主题素材索引：新建主题、挂素材、生成索引与只读位置查询",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="扫描主题映射并生成素材索引")
    build.add_argument("--dry-run", action="store_true", help="只计算，不写文件")
    build.add_argument("--topic", help="只构建指定主题（slug）")
    build.add_argument("--vault", help="vault 根目录（仅本次覆盖主题库）")
    build.add_argument("--json", action="store_true", help="输出机器可读报告")
    build.add_argument("--quiet", action="store_true", help="只输出错误")

    new = subparsers.add_parser("new", help="新建主题（默认 topics/<slug>/）")
    new.add_argument("slug", help="主题标识：小写字母、数字、连字符")
    new.add_argument("--title", required=True, help="主题标题")
    new.add_argument("--path", help="vault 内其他目录（相对 vault 根）")
    new.add_argument("--vault", help="vault 根目录（仅本次覆盖主题库）")
    new.add_argument("--no-build", action="store_true", help="只建目录，不生成索引")
    new.add_argument("--dry-run", action="store_true", help="只报告，不写文件")
    new.add_argument("--json", action="store_true", help="输出机器可读报告")
    new.add_argument("--quiet", action="store_true", help="只输出错误")

    add = subparsers.add_parser("add", help="把素材加进主题")
    add.add_argument("slug", help="主题标识")
    add.add_argument("source", help="本地文件、http(s) URL、BV 号或已入库视频笔记名")
    add.add_argument("--title", help="显示名（链接/引用）")
    add.add_argument("--sub", help="归到已有子题（mapping.toml 的 subtopics slug）")
    add.add_argument("--dest", help="目标目录（相对主题目录；默认 materials/<sub>）")
    add.add_argument("--vault", help="vault 根目录（仅本次覆盖主题库）")
    mode = add.add_mutually_exclusive_group()
    mode.add_argument("--link", action="store_true", help="不搬文件，只登记 vault 内路径")
    mode.add_argument("--move", action="store_true", help="移动而不是复制")
    add.add_argument("--as-link", action="store_true", help="URL 只登记为链接，不注册视频")
    add.add_argument("--no-build", action="store_true", help="只写素材，不生成索引")
    add.add_argument("--dry-run", action="store_true", help="只报告，不写文件")
    add.add_argument("--json", action="store_true", help="输出机器可读报告")
    add.add_argument("--quiet", action="store_true", help="只输出错误")

    remove = subparsers.add_parser("remove", help="把素材移出主题")
    remove.add_argument("slug", help="主题标识")
    remove.add_argument("target", help="materials/ 相对路径、文件名，或 refs.toml 的 value/title")
    remove.add_argument("--vault", help="vault 根目录（仅本次覆盖主题库）")
    remove.add_argument("--dry-run", action="store_true", help="只报告，不改文件")
    remove.add_argument("--json", action="store_true", help="输出机器可读报告")
    remove.add_argument("--quiet", action="store_true", help="只输出错误")

    search = subparsers.add_parser("search", help="按主题、子题、路线标题和素材检索（只读）")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=3)
    search.add_argument("--vault")
    search.add_argument("--json", action="store_true")
    search.add_argument("--quiet", action="store_true")

    list_cmd = subparsers.add_parser("list", help="列出全部主题及其位置（只读）")
    list_cmd.add_argument("--vault", help="vault 根目录（仅本次覆盖主题库）")
    list_cmd.add_argument("--json", action="store_true", help="输出机器可读报告")
    list_cmd.add_argument("--quiet", action="store_true", help="只输出错误")

    show = subparsers.add_parser("show", help="显示指定主题的位置与路径（只读）")
    show.add_argument("slug", help="主题标识")
    show.add_argument("--vault", help="vault 根目录（仅本次覆盖主题库）")
    show.add_argument("--json", action="store_true", help="输出机器可读报告")
    show.add_argument("--quiet", action="store_true", help="只输出错误")
    config = subparsers.add_parser("config", help="查看或设置本机主题库")
    actions = config.add_subparsers(dest="action", required=True)
    for name in ("show", "set-vault", "unset-vault"):
        action = actions.add_parser(name)
        if name == "set-vault":
            target = action.add_mutually_exclusive_group(required=True)
            target.add_argument("directory", nargs="?")
            target.add_argument("--local-outputs", action="store_true")
        elif name == "show":
            action.add_argument("--vault")
        action.add_argument("--json", action="store_true")
        action.set_defaults(quiet=False)
    return parser


# ---------------------------------------------------------------- build
def _assets(mapping, vault_root: Path):
    """Return (materials, file_refs, link_refs, video_refs, warnings)."""
    topic_dir = mapping.path.parent
    materials = scan_materials(topic_dir)
    try:
        refs, warnings = load_refs(topic_dir / REFS_FILENAME)
    except TopicsError as exc:
        return materials, (), (), (), ({"code": exc.code, "message": str(exc)},)

    resolved = resolve_refs(vault_root, refs)
    file_refs = tuple(item for item in resolved if isinstance(item, ResolvedFileRef))
    link_refs = tuple(item for item in resolved if isinstance(item, Ref) and item.kind == "link")
    video_refs = tuple(item for item in resolved if isinstance(item, Ref) and item.kind == "video")

    scanned = {item.path.resolve() for item in materials}
    kept: list[ResolvedFileRef] = []
    warnings = list(warnings)
    for item in file_refs:
        if item.status == "outside":
            warnings.append(
                {
                    "code": "FILE_OUTSIDE_VAULT",
                    "message": f"文件在 vault 之外，未链接：{item.ref.value}",
                }
            )
            kept.append(item)
            continue
        if item.status == "ok" and item.path is not None and item.path.resolve() in scanned:
            warnings.append(
                {
                    "code": "DUPLICATE_MATERIAL",
                    "message": f"已按位置索引，重复引用被忽略：{item.ref.value}",
                }
            )
            continue
        kept.append(item)
    return materials, tuple(kept), link_refs, video_refs, tuple(warnings)


def _topic_entry(mapping, result, outcome, vault_root: Path) -> dict:
    name = result.filename
    topic_dir = Path(mapping.path).parent
    return {
        "slug": mapping.slug,
        "title": mapping.title,
        "path": str(topic_dir.resolve()),
        "path_rel": _vault_rel(vault_root, topic_dir),
        "registered": bool(mapping.registered),
        "generated": name,
        "videos": result.video_count,
        "files": result.material_count,
        "missing_videos": list(result.missing_videos),
        "missing_themes": list(result.missing_themes),
        "missing_files": list(result.missing_files),
        "outside_files": list(result.outside_files),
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
        "catalog": {"markdown": CATALOG_MD, "json": CATALOG_JSON},
        "dirty": [],
        "removed": [],
        "reading_layer": {"ok": True, "broken_links": []},
        "exit_code": 2,
    }


def build(literature_root, *, topic: str | None = None, dry_run: bool = False) -> dict:
    root = resolve_topics_root(literature_root)
    all_mappings, warnings = load_all_mappings(root, vault_root=literature_root)

    videos = scan_videos(literature_root)
    theme_pages = scan_theme_pages(literature_root)
    drafts = scan_video_drafts(literature_root)

    # 引用关系按全部主题计算：`--topic` 只决定渲染谁，不改变「哪些视频已被归类」。
    referenced: set[str] = set()
    own_refs: dict[str, set[str]] = {}
    assets: dict[str, tuple] = {}
    for mapping in all_mappings:
        refs = set(mapping.videos)
        for sub in mapping.subtopics:
            refs.update(sub.videos)
        loaded = _assets(mapping, literature_root)
        assets[mapping.slug] = loaded
        refs.update(ref.value for ref in loaded[3])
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
    asset_warnings: list[dict] = []
    for mapping in mappings:
        others = frozenset(referenced - own_refs[mapping.slug])
        materials, file_refs, link_refs, video_refs, refs_warnings = assets[mapping.slug]
        asset_warnings.extend({**warning, "topic": mapping.slug} for warning in refs_warnings)
        result = render_topic(
            mapping,
            videos,
            theme_pages,
            other_referenced=others,
            generated_dir=root / "_generated",
            materials=materials,
            file_refs=file_refs,
            link_refs=link_refs,
            video_refs=video_refs,
            catalog_name=CATALOG_MD,
        )
        rendered[result.filename] = result.text
        rendered_results.append((mapping, result))

    # 清单始终覆盖全部主题（`--topic` 只筛渲染），且只写 `_generated/`。
    # Markdown 只为本次会渲染或磁盘上已有的生成页发链接，避免 `--topic`
    # 过滤构建产生悬空链接；JSON 仍记录每个主题的预期生成页位置。
    rendered_slugs = {mapping.slug for mapping in mappings}
    existing_slugs = {
        mapping.slug
        for mapping in all_mappings
        if (root / "_generated" / f"{mapping.slug}.md").is_file()
    }
    rendered.update(
        render_catalog(
            all_mappings,
            literature_root,
            root,
            root / "_generated",
            available_generated=rendered_slugs | existing_slugs,
        )
    )

    outcome = publish(root, rendered, dry_run=dry_run, prune=topic is None)
    entries = [
        _topic_entry(mapping, result, outcome, literature_root)
        for mapping, result in rendered_results
    ]

    selected = {mapping.slug for mapping in mappings}
    all_warnings = [
        warning
        for warning in warnings
        if topic is None or warning.get("topic") == topic or warning.get("topic") in selected
    ]
    for mapping in mappings:
        all_warnings.extend({**warning, "topic": mapping.slug} for warning in mapping.warnings)
    all_warnings.extend(warning for warning in asset_warnings if warning.get("topic") in selected)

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
        "catalog": {"markdown": CATALOG_MD, "json": CATALOG_JSON},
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
            print(
                f"OK  {entry['slug']} → _generated/{entry['generated']}"
                f"（视频 {entry['videos']} · 资料 {entry['files']}）"
            )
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


# ---------------------------------------------------------------- 新建主题
def _catalog_exists(topics_root: Path) -> bool:
    generated = Path(topics_root) / "_generated"
    return all(
        (generated / name).is_file() for name in (CATALOG_JSON, CATALOG_MD)
    )


def _location_fields(mapping, vault_root: Path, topics_root: Path) -> dict:
    topic_dir = Path(mapping.path).parent
    index_path = topic_dir / INDEX_FILENAME
    generated = Path(topics_root) / "_generated" / f"{mapping.slug}.md"
    return {
        "slug": mapping.slug,
        "title": mapping.title,
        "path": str(topic_dir.resolve()),
        "path_rel": _vault_rel(vault_root, topic_dir),
        "registered": bool(mapping.registered),
        "mapping": str(Path(mapping.path).resolve()),
        "index": str(index_path.resolve()),
        "index_exists": index_path.is_file(),
        "generated": str(generated.resolve()),
        "generated_exists": generated.is_file(),
    }


def list_topics(vault: Path) -> dict:
    root = resolve_topics_root(vault)
    mappings, warnings = load_all_mappings(root, vault_root=vault)
    all_warnings = list(warnings)
    for mapping in mappings:
        all_warnings.extend({**warning, "topic": mapping.slug} for warning in mapping.warnings)
    config_error = any(warning["code"] in CONFIG_ERROR_CODES for warning in all_warnings)
    return {
        "operation": "topics_list",
        "ok": not config_error,
        "vault": str(Path(vault).resolve()),
        "topics_root": str(root.resolve()),
        "catalog_exists": _catalog_exists(root),
        "topics": [_location_fields(mapping, vault, root) for mapping in mappings],
        "warnings": all_warnings,
        "exit_code": 2 if config_error else 0,
    }


def show_topic(vault: Path, slug: str, *, include_videos: bool = True) -> dict:
    root = resolve_topics_root(vault)
    slug = slug.strip()
    mappings, warnings = load_all_mappings(root, vault_root=vault)
    mapping = next((item for item in mappings if item.slug == slug), None)
    if mapping is None:
        topic_warnings = [warning for warning in warnings if warning.get("topic") == slug]
        if topic_warnings:
            code = topic_warnings[0]["code"]
            message = topic_warnings[0]["message"]
        elif not SLUG_PATTERN.fullmatch(slug):
            code = "TOPIC_INVALID"
            message = f"主题标识不合法：{slug}"
        else:
            code = "TOPIC_NOT_FOUND"
            message = f"主题不存在：{slug}"
        return _new_error(
            "topics_show", code, message, slug=slug, warnings=topic_warnings
        )

    topic_warnings = [warning for warning in warnings if warning.get("topic") == slug]
    for warning in mapping.warnings:
        topic_warnings.append({**warning, "topic": slug})
    config_error = any(warning["code"] in CONFIG_ERROR_CODES for warning in topic_warnings)
    topic_dir = Path(mapping.path).parent
    refs_path = topic_dir / REFS_FILENAME
    materials_path = topic_dir / MATERIALS_DIRNAME
    refs: tuple[Ref, ...] = ()
    if include_videos and refs_path.is_file():
        refs, _ = load_refs(refs_path)
    entry = _location_fields(mapping, vault, root)
    entry.update(
        {
            "refs": str(refs_path.resolve()),
            "refs_exists": refs_path.is_file(),
            "materials": str(materials_path.resolve()),
            "materials_exists": materials_path.is_dir(),
            "themes": list(mapping.themes),
            "videos": list(topic_video_ids(mapping, refs)),
            "subtopics": [
                {"slug": sub.slug, "title": sub.title} for sub in mapping.subtopics
            ],
        }
    )
    return {
        "operation": "topics_show",
        "ok": not config_error,
        "vault": str(Path(vault).resolve()),
        "topics_root": str(root.resolve()),
        "catalog_exists": _catalog_exists(root),
        **entry,
        "warnings": topic_warnings,
        "exit_code": 2 if config_error else 0,
    }


def _vault_rel(vault_root: Path, target: Path) -> str:
    try:
        return Path(target).resolve().relative_to(Path(vault_root).resolve()).as_posix()
    except ValueError as exc:
        raise TopicsError(
            "TOPIC_PATH_OUTSIDE", f"主题路径在 vault 之外：{target}"
        ) from exc


def _index_template(
    slug: str, title: str, generated: Path, topic_dir: Path,
    goal: str = "", steps: tuple[str, ...] = (),
) -> str:
    goal = goal or "<!-- 这个主题要回答什么问题 -->"
    route = "\n".join(f"{i}. {step}" for i, step in enumerate(steps or ("",), 1))
    rel = Path(os.path.relpath(generated, topic_dir)).as_posix()
    return (
        f"# {title}\n"
        "\n"
        f"> 学习路线。素材由 `topics add` 放进 `materials/` 或登记到 `refs.toml`；"
        f"自动生成的清单：[{slug} 素材索引](<{rel}>)。\n"
        "\n"
        "## 目标\n"
        "\n"
        f"{goal}\n"
        "\n"
        "## 路线\n"
        "\n"
        f"{route}\n"
    )


def _mapping_template(slug: str, title: str) -> str:
    return (
        f"topic = {toml_string(slug)}\n"
        f"title = {toml_string(title)}\n"
        "themes = []\n"
        "videos = []\n"
    )


def _find_mapping(slug: str, vault_root: Path):
    root = resolve_topics_root(vault_root)
    mappings, _ = load_all_mappings(root, vault_root=vault_root)
    for mapping in mappings:
        if mapping.slug == slug:
            return root, mapping
    raise TopicsError("TOPIC_NOT_FOUND", f"主题不存在：{slug}")


def _write_registry(topics_root: Path, vault_root: Path, entry: RegisteredTopic) -> None:
    entries, warnings = load_registry(topics_root, vault_root, include_missing=True)
    if any(item["code"] == "REGISTRY_DUPLICATE_SLUG" for item in warnings):
        raise TopicsError(
            "REGISTRY_DUPLICATE_SLUG", "注册表里有重复 slug，先手工修正再新建主题"
        )
    merged = tuple(item for item in entries if item.slug != entry.slug) + (entry,)
    atomic_write_text(topics_root / REGISTRY_FILENAME, render_registry(merged))


def _new_error(operation: str, code: str, message: str, **extra) -> dict:
    report = {
        "operation": operation,
        "ok": False,
        "error": code,
        "message": message,
        **extra,
        "exit_code": 2,
    }
    report.setdefault("warnings", [])
    return report


def cmd_new(args) -> dict:
    return create_topic(
        _vault_root(args), args.slug, args.title, path=args.path,
        dry_run=args.dry_run, no_build=args.no_build,
    )


def create_topic(
    vault: Path, slug: str, title: str, *, path: str | None = None,
    dry_run: bool = False, no_build: bool = False,
    goal: str = "", steps: tuple[str, ...] = (),
) -> dict:
    """Create a PC-compatible topic, optionally with an initial learning route."""
    topics_root = resolve_topics_root(vault)
    slug = slug.strip()
    if not SLUG_PATTERN.fullmatch(slug):
        raise TopicsError("TOPIC_INVALID", f"主题标识不合法：{slug}")
    title = " ".join(title.split())
    if not title:
        raise TopicsError("TITLE_REQUIRED", "标题不能为空")

    if not path and is_redirected(topics_root / slug):
        raise TopicsError("TOPIC_DIR_REDIRECTED", f"主题目录是链接：{slug}")
    target = (
        resolve_in_vault(vault, path, code="PATH_OUTSIDE_VAULT", label="主题路径")
        if path
        else (topics_root / slug)
    )
    target = target.resolve()
    if target.exists() and not target.is_dir():
        raise TopicsError("TOPIC_EXISTS", f"目标不是目录：{target}")
    if (target / MAPPING_FILENAME).is_file():
        raise TopicsError("TOPIC_EXISTS", f"主题已存在：{target}")
    if (topics_root / slug / MAPPING_FILENAME).is_file():
        raise TopicsError("TOPIC_EXISTS", f"主题已存在：{topics_root / slug}")
    generated_root = (topics_root / "_generated").resolve()
    if (
        target == vault.resolve()
        or target == topics_root.resolve()
        or target == generated_root
        or target.is_relative_to(generated_root)
    ):
        raise TopicsError("TOPIC_PATH_INVALID", f"不能把主题建在 {target}")

    register = target != (topics_root / slug).resolve()
    if register:
        entries, _ = load_registry(topics_root, vault)
        if any(entry.slug == slug for entry in entries):
            raise TopicsError("TOPIC_EXISTS", f"主题已登记：{slug}")

    generated = topics_root / "_generated" / f"{slug}.md"
    planned = {
        INDEX_FILENAME: _index_template(slug, title, generated, target, goal, steps),
        MAPPING_FILENAME: _mapping_template(slug, title),
        REFS_FILENAME: REFS_HEADER,
    }
    created: list[str] = []
    kept: list[str] = []
    if not dry_run:
        target.mkdir(parents=True, exist_ok=True)
        for name, text in planned.items():
            file = target / name
            if name == INDEX_FILENAME and file.exists():
                kept.append(name)
                continue
            if file.exists():
                kept.append(name)
                continue
            atomic_write_text(file, text)
            created.append(name)
        if register:
            _write_registry(
                topics_root, vault, RegisteredTopic(slug=slug, path=target, path_text=_vault_rel(vault, target))
            )
    else:
        for name in planned:
            if (target / name).exists():
                kept.append(name)
            else:
                created.append(name)

    report = {
        "operation": "topics_new",
        "ok": True,
        "dry_run": bool(dry_run),
        "slug": slug,
        "title": title,
        "path": str(target),
        "registered": register,
        "created": created,
        "kept": kept,
        "exit_code": 0,
    }
    if not dry_run and not no_build:
        built = build(vault, topic=slug)
        report["build"] = built
        report["exit_code"] = int(built.get("exit_code", 0))
        report["ok"] = bool(built.get("ok", False))
    return report


# ---------------------------------------------------------------- 加素材
def _vault_root(args) -> Path:
    return args.choice.root


def _prepare(args) -> dict | None:
    saved = None
    if args.command == "config":
        if args.action == "set-vault":
            directory = vaults.local_outputs() if args.local_outputs else vaults.absolute(args.directory)
            saved = str(vaults.remember(directory).root)
        elif args.action == "unset-vault":
            vaults.preference().unlink(missing_ok=True)
    args.choice = vaults.resolve(getattr(args, "vault", None), resolve_literature_root)
    if args.command == "config":
        return dict(operation="topics_config", action=args.action, ok=True, exit_code=0,
                    saved_vault=saved, candidates=[] if args.choice.confirmed else list(map(str, vaults.candidates())),
                    **args.choice.status())
    writing = args.command not in {"list", "show", "search"} and not getattr(args, "dry_run", False)
    if writing and not args.choice.confirmed:
        args.choice = vaults.select(args, args.choice)
    if writing or args.choice.confirmed:
        args.choice.require(writing=writing)
    if writing and not args.json and not args.quiet:
        print(f"VAULT  {args.choice.root} ({args.choice.source})", file=sys.stderr)
    return None


def _classify(source: str) -> tuple[str, str]:
    if source.startswith(("http://", "https://")):
        return "link", source
    if BV_PATTERN.fullmatch(source):
        return "video", source
    path = Path(source).expanduser()
    if path.exists():
        if path.is_file():
            return "file", str(path)
        raise TopicsError("SOURCE_NOT_FILE", f"不是文件：{source}")
    if any(char in source for char in ("/", "\\")) or path.suffix:
        raise TopicsError("SOURCE_NOT_FOUND", f"找不到来源：{source}")
    return "video", source


def _place_file(
    vault: Path, topic_dir: Path, source: Path, args, *, dry_run: bool = False
) -> tuple[str, str | None]:
    """Copy/move/link a local file. Returns (action, file ref value or None)."""
    materials_dir = (topic_dir / MATERIALS_DIRNAME).resolve()
    if args.link:
        resolved = source.resolve()
        if not resolved.is_relative_to(vault.resolve()):
            raise TopicsError("PATH_OUTSIDE_VAULT", f"--link 只支持 vault 内的文件：{source}")
        if resolved.is_relative_to(materials_dir):
            return "unchanged", None
        return ("would-link" if dry_run else "linked"), _vault_rel(vault, resolved)

    if args.move and source.is_symlink():
        raise TopicsError(
            "SOURCE_IS_LINK", "--move 不支持符号链接；先用 --link 或复制"
        )

    if args.dest:
        raw = Path(args.dest).expanduser()
        dest_dir = raw if raw.is_absolute() else topic_dir / raw
    else:
        dest_dir = topic_dir / MATERIALS_DIRNAME / (args.sub or "")
    dest_dir = dest_dir.resolve()
    if not dest_dir.is_relative_to(vault.resolve()):
        raise TopicsError("PATH_OUTSIDE_VAULT", f"--dest 必须在 vault 内：{args.dest}")
    target = dest_dir / source.name
    if is_redirected(target):
        raise TopicsError("PATH_OUTSIDE_VAULT", f"拒绝写入链接目标：{target}")

    ref = None if target.resolve().is_relative_to(materials_dir) else _vault_rel(vault, target)
    if target.exists():
        if filecmp.cmp(target, source, shallow=False):
            return "unchanged", ref
        raise TopicsError("MATERIAL_EXISTS", f"目标已存在且内容不同：{target}")
    if dry_run:
        return ("would-move" if args.move else "would-copy"), ref

    dest_dir.mkdir(parents=True, exist_ok=True)
    if args.move:
        shutil.move(str(source), str(target))
        action = "moved"
    else:
        shutil.copy2(source, target)
        action = "copied"
    return action, ref


def youtube_placeholder(key: str) -> Ref:
    from hydrolitagent.literature.video_notes import online

    return Ref("link", online.youtube_link(key), "YouTube · " + key.removeprefix("youtube-"))


def preview_ref(
    path: Path, ref: Ref, *, old: tuple[Ref, ...] | None = None
) -> tuple[str | None, tuple[Ref, ...]]:
    """Validate a ref append without writing and return ``(text, refs)``."""
    if is_redirected(path):
        raise TopicsError("TOPIC_PATH_OUTSIDE", f"拒绝读取重定向的引用文件：{path.name}")
    if path.exists() and not path.is_file():
        raise TopicsError("REFS_UNREADABLE", f"引用文件不是普通文件：{path}")
    if old is None:
        old, _ = load_refs(path)
    raw = path.read_bytes() if path.exists() else b""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TopicsError("REFS_UNREADABLE", f"读取失败：{path}") from exc
    body = text.removeprefix("\ufeff")
    current, _ = parse_refs(body, path=path) if (raw or body) else ((), ())
    if current != tuple(old):
        raise TopicsError("REF_CONFLICT", "引用与预期不符，保留原文件")
    if any(item.kind == ref.kind and item.value == ref.value for item in current):
        return None, current
    stanza = render_refs([ref]).split("\n", 1)[1]
    newline = "\r\n" if "\r\n" in text else "\n"
    if newline != "\n":
        stanza = stanza.replace("\n", newline)
    updated = text + newline + stanza
    expected = (*current, ref)
    parsed, _ = parse_refs(updated.removeprefix("\ufeff"), path=path)
    if parsed != expected:
        raise TopicsError("REF_CONFLICT", "引用与预期不符，保留原文件")
    return updated, expected


def register_ref(
    path: Path, ref: Ref, *, old: tuple[Ref, ...] | None = None
) -> tuple[Ref, ...]:
    """Idempotently append a ref, preserving existing bytes/comments and fields."""
    updated, expected = preview_ref(path, ref, old=old)
    if updated is not None:
        atomic_write_text(path, updated)
    return expected


def record_video_ref(path: Path, old: tuple[Ref, ...], ref: Ref) -> None:
    """Append without rewriting collected links, comments, subtitles or titles."""
    register_ref(path, ref, old=old)


def cmd_add(args) -> dict:
    vault = _vault_root(args)
    _, mapping = _find_mapping(args.slug, vault)
    topic_dir = mapping.path.parent
    refs_path = topic_dir / REFS_FILENAME

    kind, value = _classify(args.source.strip())
    as_link = bool(getattr(args, "as_link", False))
    if as_link and kind != "link":
        raise TopicsError("SOURCE_ARGS_UNSUPPORTED", "--as-link 仅支持 URL 来源")
    youtube = None
    if kind == "link":
        from hydrolitagent.literature.video_notes import online

        try:
            key = online.identify(value)
        except online.SourceError:
            pass  # Other URLs are ordinary topic links.
        else:
            if as_link:
                if online.YOUTUBE.fullmatch(key):
                    youtube = key
                    value = online.youtube_link(key)
            else:
                matches = video_paths(vault, key)
                if len(matches) > 1:
                    raise TopicsError("DUPLICATE_VIDEO", "发现多份同一视频的笔记，请先核对")
                if matches:
                    kind, value = "video", key
                elif online.YOUTUBE.fullmatch(key):
                    youtube = key
                    value = online.youtube_link(key)
    if kind != "file" and (args.dest or args.link or args.move):
        raise TopicsError(
            "SOURCE_ARGS_UNSUPPORTED", "URL/BV 来源不支持 --dest/--link/--move"
        )
    if args.sub and not SLUG_PATTERN.fullmatch(args.sub):
        raise TopicsError("SUBTOPIC_INVALID", f"子题标识不合法：{args.sub}")
    refs, warnings = load_refs(refs_path)
    warnings = list(warnings)
    if args.sub and args.sub not in {sub.slug for sub in mapping.subtopics}:
        warnings.append(
            {"code": "SUBTOPIC_UNKNOWN", "message": f"子题不存在，仍按原值记录：{args.sub}"}
        )
    if not args.no_build and not args.dry_run:
        require_owned(
            resolve_topics_root(vault),
            (f"{mapping.slug}.md", CATALOG_MD, CATALOG_JSON),
        )
        preflight = build(vault, topic=mapping.slug, dry_run=True)
        dirty = list(preflight.get("dirty") or ())
        if dirty:
            raise TopicsError(
                "INDEX_CONFLICT",
                "生成页或主题目录已手改/受保护，自动构建已中止，未写入任何改动："
                f"{', '.join(dirty)}；请先核对恢复这些文件，或显式使用 --no-build",
            )

    action = "unchanged"
    new_ref: Ref | None = None
    existing = {(ref.kind, ref.value) for ref in refs}
    if kind == "file":
        action, ref_value = _place_file(
            vault, topic_dir, Path(value), args, dry_run=args.dry_run
        )
        if ref_value is None and args.title:
            warnings.append(
                {
                    "code": "TITLE_IGNORED",
                    "message": "按位置索引的素材没有引用可带标题，--title 被忽略",
                }
            )
        if ref_value is not None:
            candidate = Ref("file", ref_value, args.title or "", args.sub or "")
            if (candidate.kind, candidate.value) in existing:
                action = "unchanged"
            else:
                new_ref = candidate
    else:
        candidate = Ref(kind, value, args.title or "", args.sub or "")
        if youtube and kind == "link" and not args.title and not args.sub:
            candidate = youtube_placeholder(youtube)
        if (candidate.kind, candidate.value) in existing:
            action = "unchanged"
        else:
            new_ref = candidate
            action = "added"

    if new_ref is not None and not args.dry_run:
        register_ref(refs_path, new_ref, old=refs)

    report = {
        "operation": "topics_add",
        "ok": True,
        "dry_run": bool(args.dry_run),
        "slug": mapping.slug,
        "kind": kind,
        "value": value,
        "action": action,
        "title": args.title or "",
        "sub": args.sub or "",
        "warnings": warnings,
        "exit_code": 0,
    }
    if not args.dry_run and not args.no_build:
        built = build(vault, topic=mapping.slug)
        report["build"] = built
        report["exit_code"] = int(built.get("exit_code", 0))
        report["ok"] = bool(built.get("ok", False))
    return report


# ---------------------------------------------------------------- 移出素材
def _trash_target(vault: Path, slug: str, rel: str) -> Path:
    base = vault / ".trash" / slug / rel
    if not base.parent.resolve().is_relative_to(vault.resolve()):
        raise TopicsError("PATH_OUTSIDE_VAULT", f"回收站越出主题库：{base}")
    if not base.exists() and not is_redirected(base):
        return base
    parent = base.parent
    index = 2
    while True:
        candidate = parent / f"{base.stem}-{index}{base.suffix}"
        if not candidate.exists() and not is_redirected(candidate):
            return candidate
        index += 1


def cmd_remove(args) -> dict:
    vault = _vault_root(args)
    _, mapping = _find_mapping(args.slug, vault)
    topic_dir = mapping.path.parent
    refs_path = topic_dir / REFS_FILENAME
    target = args.target.strip()

    materials = scan_materials(topic_dir)
    exact = [item for item in materials if item.rel == target]
    matches = exact or [item for item in materials if item.name == target]
    if len(matches) > 1:
        raise TopicsError("MATERIAL_AMBIGUOUS", f"多个素材同名：{target}")

    refs, warnings = load_refs(refs_path)
    matched_refs = tuple(
        ref for ref in refs if ref.value == target or (ref.title and ref.title == target)
    )
    if len(matched_refs) > 1:
        raise TopicsError("MATERIAL_AMBIGUOUS", f"多个引用匹配：{target}")
    if not matches and not matched_refs:
        raise TopicsError("MATERIAL_NOT_FOUND", f"主题里没有这个素材：{target}")

    removed: list[dict] = []
    for item in matches:
        trash = _trash_target(vault, mapping.slug, item.rel)
        removed.append(
            {"kind": "material", "path": item.rel, "trash": str(trash)}
        )
        if not args.dry_run:
            trash.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(item.path), str(trash))
    for ref in matched_refs:
        removed.append({"kind": ref.kind, "value": ref.value})

    if matched_refs and not args.dry_run:
        remaining = tuple(ref for ref in refs if ref not in matched_refs)
        atomic_write_text(refs_path, render_refs(remaining))

    report = {
        "operation": "topics_remove",
        "ok": True,
        "dry_run": bool(args.dry_run),
        "slug": mapping.slug,
        "target": target,
        "removed": removed,
        "warnings": list(warnings),
        "exit_code": 0,
    }
    if not args.dry_run and removed:
        built = build(vault, topic=mapping.slug)
        report["build"] = built
        report["exit_code"] = int(built.get("exit_code", 0))
        report["ok"] = bool(built.get("ok", False))
    return report


# ---------------------------------------------------------------- main
def _error_context(args) -> dict:
    """Keep error JSON keys consistent per command; never fabricate a fake slug."""
    if args.command == "show":
        return {"slug": getattr(args, "slug", None)}
    if args.command == "build":
        return {"topic": getattr(args, "topic", None)}
    if args.command in {"new", "add", "remove"}:
        return {"topic": getattr(args, "slug", None)}
    return {}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _parser().parse_args(argv)
    operation = f"topics_{args.command}"
    try:
        config_report = _prepare(args)
        if config_report is not None:
            report = config_report
        elif args.command == "build":
            report = build(
                _vault_root(args), topic=args.topic, dry_run=args.dry_run
            )
        elif args.command == "new":
            report = cmd_new(args)
        elif args.command == "add":
            report = cmd_add(args)
        elif args.command == "remove":
            report = cmd_remove(args)
        elif args.command == "search":
            from .search import catalog, rank

            candidates = rank(catalog(_vault_root(args)), args.query, args.limit)
            report = dict(operation=operation, ok=True, candidates=candidates, exit_code=0)
        elif args.command == "list":
            report = list_topics(_vault_root(args))
        else:
            report = show_topic(_vault_root(args), args.slug)
    except (TopicsError, OSError) as exc:
        code = exc.code if isinstance(exc, TopicsError) else "IO_ERROR"
        report = _new_error(operation, code, str(exc), **_error_context(args))
        if not args.json:
            print(f"ERROR {code}: {exc}", file=sys.stderr)
            return 2

    if args.json:
        if args.command != "config" and hasattr(args, "choice"):
            report["vault_status"] = args.choice.status()
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif args.command == "config":
        print(f"VAULT  {report['vault']} ({report['source']})")
        if report["saved_vault"] and report["saved_vault"] != report["vault"]:
            print(f"已保存 {report['saved_vault']}，当前被环境变量覆盖")
        print("已确认" if report["confirmed"] else "未确认", report["issue"] or "可用")
    elif args.command == "build":
        _print_human(report, args.quiet)
    else:
        _print_command_report(report, args.quiet)
    return int(report.get("exit_code", 2))


def _print_command_report(report: dict, quiet: bool) -> None:
    if report.get("error"):
        print(f"ERROR {report['error']}: {report.get('message', '')}", file=sys.stderr)
        return
    for warning in report.get("warnings", []):
        print(f"WARN {warning['code']}: {warning['message']}", file=sys.stderr)
    if quiet:
        return
    command = report["operation"].removeprefix("topics_")
    prefix = "预演：" if report.get("dry_run") else ""
    if command == "new":
        label = "预演" if report.get("dry_run") else "已创建"
        print(f"{label} {report['path']}")
        for name in report.get("created", []):
            print(f"  + {name}")
        for name in report.get("kept", []):
            print(f"  = {name}（保留）")
        if report.get("registered"):
            print("  已在 topics/_registry.toml 登记")
    elif command == "add":
        print(f"{prefix}{report['action']}：{report['value']}")
    elif command == "search":
        for item in report["candidates"]:
            print(item["slug"], item["title"], "、".join(item["matched"]), sep="\t")
    elif command == "list":
        print(f"VAULT  {report['vault']}")
        if not report["topics"]:
            print("（暂无主题）")
        for entry in report["topics"]:
            label = "  [登记位置]" if entry["registered"] else ""
            print(f"{entry['slug']}\t{entry['path_rel']}\t{entry['title']}{label}")
        if not report.get("catalog_exists"):
            print("提示：位置索引尚未生成，运行 `uv run hydrolitagent topics build` 生成。")
    elif command == "show":
        label = "登记位置" if report["registered"] else "默认位置"
        print(f"主题 {report['slug']}（{report['title']}）")
        print(f"  位置    {report['path_rel']}（{label}）")
        print(f"  目录    {report['path']}")
        print(f"  入口    {report['index']}（{'存在' if report['index_exists'] else '缺失'}）")
        print(f"  映射    {report['mapping']}")
        print(f"  引用    {report['refs']}（{'存在' if report['refs_exists'] else '未创建'}）")
        print(f"  素材    {report['materials']}（{'存在' if report['materials_exists'] else '未创建'}）")
        print(
            f"  生成页  {report['generated']}（"
            f"{'存在' if report['generated_exists'] else '尚未生成'}）"
        )
        if not report.get("catalog_exists"):
            print("提示：位置索引尚未生成，运行 `uv run hydrolitagent topics build` 生成。")
    else:
        for item in report.get("removed", []):
            if item["kind"] == "material":
                print(f"{prefix}移出 {item['path']} → {item['trash']}")
            else:
                print(f"{prefix}删除引用：{item['value']}")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
