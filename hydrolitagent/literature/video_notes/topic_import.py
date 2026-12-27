"""Shared draft selection and scoped local import into selected topics."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from hydrolitagent._config import resolve_literature_root

from . import assemble, links, local, modes, online
from .naming import folder_name

if TYPE_CHECKING:
    from hydrolitagent.topics import cli as topics_cli
    from hydrolitagent.topics import config as topics_config
    from hydrolitagent.topics import scan as topics_scan
    from hydrolitagent.topics import search as topics_search
    from hydrolitagent.topics import vault as topics_vault

VAULT_SOURCES = Path("sources") / "videos"
VAULT_MEDIA = Path("media") / "videos"
_LINK_TARGET_RE = re.compile(r"\[(?:\\.|[^\]])*\]\(<([^>]+)>\)")


class ImportProblem(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Draft:
    work: Path
    meta: dict
    target_key: str | None = None


@dataclass(frozen=True)
class NotePayload:
    name: str
    text: str
    images: tuple[Path, ...]
    uri: str | None


@dataclass(frozen=True)
class TopicStep:
    entry: topics_search.Entry
    refs_path: Path
    needs_ref: bool
    old_refs: tuple

    @property
    def slug(self) -> str:
        return self.entry.mapping.slug


@dataclass(frozen=True)
class ImportPlan:
    vault: Path
    key: str
    payload: NotePayload
    note_path: Path
    note_action: str
    media_dir: Path
    copy_media: tuple[tuple[Path, Path], ...]
    log_entry: str
    topics: tuple[TopicStep, ...]
    matched: tuple[str, ...]
    selected: tuple[str, ...]
    aliases: tuple[str, ...]
    new_ref: topics_config.Ref


def resolve_target(target: str) -> tuple[str, Path | None]:
    """Resolve an existing local file or one supported public video."""
    if not target.lower().startswith(("https://", "http://")):
        path = Path(target).expanduser()
        if path.is_file():
            return "file", path
    try:
        return online.platform(online.identify(target)), None
    except online.SourceError:
        raise SystemExit("需要 BV 号、受支持的视频链接或可读文件") from None


def read_meta(work: Path) -> dict:
    return json.loads((work / "meta.json").read_text(encoding="utf-8"))


def _log_update(vault: Path, entry: str, key: str) -> tuple[Path, str | None]:
    path = vault / "log.md"
    text = path.read_text(encoding="utf-8") if path.exists() else "# 变更日志\n"
    if f"[[{key}]]" in text:
        return path, None
    today = time.strftime("%Y-%m-%d")
    heading = f"## {today}"
    if heading in text:
        text = text.replace(heading, f"{heading}\n{entry}", 1)
    else:
        text = text.rstrip("\n") + f"\n\n{heading}\n{entry}\n"
    return path, text


def _write_atomic(path: Path, text: str) -> None:
    fd, name = tempfile.mkstemp(prefix=".video-notes-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def append_log(vault: Path, entry: str, *, key: str) -> tuple[Path, bool]:
    """往 ``log.md`` 追加一条，同一条笔记不重复记。"""
    path, updated = _log_update(vault, entry, key)
    if updated is None:
        return path, False
    _write_atomic(path, updated)
    return path, True


def resolve_draft(
    args: Any,
    *,
    find_existing: Callable[[str], Path | None],
    fallback_root: Callable[[], Path] | None = None,
) -> Draft:
    """Resolve the selected draft identically for standalone and scoped imports."""
    work = Path(args.work_dir).expanduser() if getattr(args, "work_dir", None) else None
    target_key = None
    if getattr(args, "target", None):
        kind, path = resolve_target(args.target)
        target_key = online.identify(args.target) if kind != "file" else local.fingerprint(path)
        if work is None:
            work = find_existing(target_key)
    elif work is None:
        raise ImportProblem("WORK_REQUIRED", "请提供视频链接、BV 号、文件或 --work-dir")
    if work is not None:
        mode = getattr(args, "mode", None)
        if mode:
            work = modes.draft_dir(work, mode)
        else:
            found = [
                d
                for name in modes.NAMES
                if (d := modes.draft_dir(work, name)).joinpath("note.md").is_file()
            ]
            if len(found) > 1:
                raise ImportProblem("MODE_AMBIGUOUS", "有多个模式的草稿，请用 --mode 指定要导入的一份")
            if found:
                work = found[0]
    if work is None or not (work / "note.md").exists():
        where = work if work is not None else (fallback_root() if fallback_root else "指定目录")
        raise ImportProblem("NOTE_NOT_FOUND", f"{where} 下没有 note.md，先跑一次 run")
    try:
        meta = read_meta(work)
    except (OSError, ValueError) as exc:
        raise ImportProblem("META_UNREADABLE", f"无法读取 {work / 'meta.json'}") from exc
    if not isinstance(meta, dict):
        raise ImportProblem("META_UNREADABLE", f"{work / 'meta.json'} 格式无效")
    return Draft(work, meta, target_key)


def prepare_note(work: Path, meta: dict, *, no_html_link: bool) -> NotePayload:
    name = folder_name(meta)
    images = tuple(sorted((work / "images").glob("*.jpg")))
    uri = None if no_html_link else links.player_uri(work)
    text = assemble.to_vault_links((work / "note.md").read_text(encoding="utf-8"), name)
    if no_html_link:
        text = links.detach(text)
    elif uri:
        text = links.attach(text, uri)
    return NotePayload(name, text, images, uri)


def _check_path(vault: Path, path: Path, label: str, *, kind: str | None = None) -> Path:
    """Keep scoped writes inside the vault and never through links/junctions."""
    from hydrolitagent.topics import config as topics_config

    path = Path(path)
    try:
        rel = path.relative_to(vault)
    except ValueError:
        raise ImportProblem("PATH_OUTSIDE_VAULT", f"{label} 越出 vault：{path}") from None
    current = vault
    for part in rel.parts:
        current = current / part
        if topics_config.is_redirected(current):
            raise ImportProblem("TARGET_REDIRECTED", f"{label} 是链接或 junction：{path}")
    if current.exists():
        if kind == "dir" and not current.is_dir():
            raise ImportProblem("TARGET_INVALID", f"{label} 不是目录：{path}")
        if kind == "file" and not current.is_file():
            raise ImportProblem("TARGET_INVALID", f"{label} 不是文件：{path}")
    return current


def _require_manifest_owner(
    vault: Path, path: Path, manifest: dict[str, str]
) -> None:
    _check_path(vault, path, "目标生成文件", kind="file")
    if not path.exists():
        return
    if manifest.get(path.name) != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ImportProblem(
            "GENERATED_OWNERSHIP_INVALID",
            f"生成文件 {path.name} 的清单归属缺失或已变化，拒绝覆盖；"
            "请在本机重新运行 uv run hydrolitagent topics build 重建索引后再试。",
        )


def _resolve_vault(args: Any, *, writing: bool) -> Path:
    from hydrolitagent.topics import vault as topics_vault

    choice = topics_vault.resolve(getattr(args, "vault", None), resolve_literature_root)
    if writing and not choice.confirmed:
        raise ImportProblem(
            "VAULT_SELECTION_REQUIRED",
            "首次写入需要明确的主题库：请传 --vault <根目录>，"
            "或先运行 topics config set-vault；不会创建或使用回退目录。",
        )
    choice.require(writing=writing)
    return choice.root


def _validate_flags(args: Any, *, into_vault: bool) -> None:
    if getattr(args, "topic", None) and getattr(args, "match_topics", False):
        raise ImportProblem("SOURCE_ARGS_UNSUPPORTED", "--topic 与 --match-topics 不能同时使用")
    if getattr(args, "link_only", False):
        raise ImportProblem("SOURCE_ARGS_UNSUPPORTED", "--link-only 不能与 --topic/--match-topics 一起使用")
    if getattr(args, "match_topics", False) and into_vault:
        raise ImportProblem(
            "MATCH_TOPICS_REQUIRES_EXPLICIT_SELECTION",
            "用 --match-topics 写入被拒绝：请先核对匹配主题，"
            "再用明确的 --topic <slug>（可重复）重新提交已确认的主题列表。",
        )


def _plan_import(
    args: Any,
    *,
    find_existing: Callable[[str], Path | None],
    fallback_root: Callable[[], Path] | None,
) -> ImportPlan:
    from hydrolitagent.topics import cli as topics_cli
    from hydrolitagent.topics import catalog as topics_catalog
    from hydrolitagent.topics import config as topics_config
    from hydrolitagent.topics import publish as topics_publish
    from hydrolitagent.topics import scan as topics_scan
    from hydrolitagent.topics import search as topics_search

    draft = resolve_draft(args, find_existing=find_existing, fallback_root=fallback_root)
    raw_id = draft.meta.get("id")
    key = topics_scan.normalize_video_id(raw_id) if isinstance(raw_id, str) else ""
    target = topics_scan.normalize_video_id(draft.target_key) if draft.target_key else None
    if not topics_scan.is_video_id(key) or (target is not None and target != key):
        raise ImportProblem("SOURCE_MISMATCH", f"来源 ID 不合法或与指定来源不符：{raw_id}")
    payload = prepare_note(
        draft.work, draft.meta, no_html_link=bool(getattr(args, "no_html_link", False))
    )
    source_id = topics_scan.parse_frontmatter(payload.text.removeprefix("\ufeff")).get("source_id")
    if topics_scan.normalize_video_id(source_id) != key:
        raise ImportProblem("SOURCE_MISMATCH", "note.md 的 source_id 缺失或与草稿不符")

    vault = _resolve_vault(args, writing=bool(args.into_vault))
    entries = topics_search.catalog(vault)
    index = topics_scan.build_video_index(topics_scan.scan_videos(vault))
    found = index.match(key)
    if len(found) > 1:
        raise ImportProblem(
            "DUPLICATE_VIDEO",
            "库内有多份同一来源 ID 的视频笔记：" + "、".join(v.path.name for v in found),
        )
    note_found = found[0] if found else None
    aliases = index.resolved_aliases(note_found) if note_found else ()
    matches = topics_search.video_topic_matches(entries, key, aliases=aliases)
    matched = tuple(entry.mapping.slug for entry in matches)
    if args.match_topics:
        selected_entries = list(matches)
    else:
        by_slug = {entry.mapping.slug: entry for entry in entries}
        requested = [str(slug).strip() for slug in (getattr(args, "topic", None) or [])]
        unknown = sorted({slug for slug in requested if slug not in by_slug})
        if unknown:
            raise ImportProblem("TOPIC_NOT_FOUND", "主题不存在：" + "、".join(unknown))
        selected_entries = [by_slug[slug] for slug in sorted(set(requested))]
    selected = tuple(entry.mapping.slug for entry in selected_entries)

    name = payload.name
    dest_note = vault / VAULT_SOURCES / f"{name}.md"
    media_dir = vault / VAULT_MEDIA / name
    topics_root = topics_config.resolve_topics_root(vault)
    log_path = vault / "log.md"
    for path, label, kind in (
        (dest_note, "目标视频笔记", "file"),
        (media_dir, "目标媒体目录", "dir"),
        (log_path, "log.md", "file"),
    ):
        _check_path(vault, path, label, kind=kind)

    if note_found is not None:
        existing = note_found.path
        _check_path(vault, existing, "已有视频笔记", kind="file")
        if existing.resolve() != dest_note.resolve():
            raise ImportProblem("VIDEO_NOTE_CONFLICT", f"同一来源 ID 已有其他文件名的笔记，拒绝写入：{existing.name}")
        current_text = existing.read_text(encoding="utf-8")
        existing_source = topics_scan.parse_frontmatter(current_text.removeprefix("\ufeff")).get("source_id")
        if topics_scan.normalize_video_id(existing_source) != key or current_text != payload.text:
            raise ImportProblem("VIDEO_NOTE_CONFLICT", f"已有视频笔记内容不同或来源不符，拒绝覆盖：{existing.name}")
        note_action, note_path = "unchanged", existing
    else:
        if dest_note.exists():
            raise ImportProblem("TARGET_DIRTY", f"目标视频笔记已存在且来源未知，拒绝覆盖：{dest_note.name}")
        note_action, note_path = "create", dest_note

    copy_media = []
    for src in payload.images:
        target_path = media_dir / src.name
        _check_path(vault, target_path, "目标图片", kind="file")
        if target_path.exists():
            if target_path.read_bytes() != src.read_bytes():
                raise ImportProblem("TARGET_DIRTY", f"目标图片已有不同内容，拒绝覆盖：{target_path.name}")
        else:
            copy_media.append((src, target_path))

    if log_path.exists():
        log_path.read_text(encoding="utf-8")
    meta_title = draft.meta.get("title", "")
    log_entry = f"- 视频笔记「{meta_title}」→ [[{name}]]（{len(payload.images)} 图）"
    new_ref = topics_config.Ref("video", key, str(meta_title or "").strip())

    generated_dir = topics_root / "_generated"
    manifest_path = generated_dir / topics_publish.MANIFEST_FILENAME
    _check_path(vault, manifest_path, "生成清单", kind="file")
    manifest = topics_publish.read_manifest(manifest_path)
    steps = []
    for entry in selected_entries:
        refs_path = entry.mapping.path.parent / "refs.toml"
        _check_path(vault, refs_path, "refs.toml", kind="file")
        step = TopicStep(
            entry,
            refs_path,
            not topics_search.entry_registers_video(entry, key, aliases=aliases),
            entry.refs,
        )
        if step.needs_ref:
            topics_cli.preview_ref(step.refs_path, new_ref, old=step.old_refs)
        generated = generated_dir / f"{step.slug}.md"
        _check_path(vault, generated, "目标生成页", kind="file")
        report = topics_cli.build(vault, topic=step.slug, dry_run=True)
        dirty = [str(file) for file in (report.get("dirty") or [])]
        if dirty:
            raise ImportProblem(
                "DIRTY_GENERATED_TARGET",
                f"主题 {step.slug} 的生成页被手改，拒绝覆盖："
                + "、".join(dirty)
                + "；请在本机重新运行 uv run hydrolitagent topics build 重建索引后再试。",
            )
        if not report.get("ok") or report.get("exit_code") != 0:
            raise ImportProblem(
                str(report.get("error") or "TOPIC_TARGET_INVALID"),
                f"主题 {step.slug} 生成检查未通过：{report.get('message') or report.get('exit_code')}",
            )
        topic_entry = next(
            (item for item in (report.get("topics") or []) if item.get("slug") == step.slug),
            {},
        )
        if (
            step.needs_ref
            or note_action == "create"
            or topic_entry.get("written")
            or topic_entry.get("removed")
        ):
            _require_manifest_owner(vault, generated, manifest)
        steps.append(step)

    existing_slugs = {
        entry.mapping.slug
        for entry in entries
        if (generated_dir / f"{entry.mapping.slug}.md").is_file()
    }
    projected_catalog = topics_catalog.render_catalog(
        [entry.mapping for entry in entries],
        vault,
        topics_root,
        generated_dir,
        available_generated=existing_slugs | set(selected),
    )
    for catalog_name in (topics_catalog.CATALOG_JSON, topics_catalog.CATALOG_MD):
        catalog_path = generated_dir / catalog_name
        _check_path(vault, catalog_path, "目标目录清单", kind="file")
        if catalog_path.exists():
            expected = projected_catalog[catalog_name].encode("utf-8")
            if catalog_path.read_bytes() != expected:
                _require_manifest_owner(vault, catalog_path, manifest)

    return ImportPlan(
        vault, key, payload, note_path, note_action, media_dir,
        tuple(copy_media), log_entry, tuple(steps),
        matched, selected, aliases, new_ref,
    )


def _error_report(
    code: str,
    message: str,
    *,
    dry_run: bool,
    matched: tuple[str, ...] = (),
    selected: tuple[str, ...] = (),
    **extra,
) -> dict:
    return {
        "operation": "video_import",
        "ok": False,
        "dry_run": dry_run,
        "matched_topics": list(matched),
        "selected_topics": list(selected),
        "error": code,
        "message": message,
        "exit_code": 2,
        **extra,
    }


def _preview_report(plan: ImportPlan) -> dict:
    return {
        "operation": "video_import",
        "ok": True,
        "dry_run": True,
        "matched_topics": list(plan.matched),
        "selected_topics": list(plan.selected),
        "note": str(plan.note_path.resolve()),
        "exit_code": 0,
    }


def _verify_topic(plan: ImportPlan, step: TopicStep) -> dict:
    from hydrolitagent.topics import cli as topics_cli
    from hydrolitagent.topics import config as topics_config
    from hydrolitagent.topics import scan as topics_scan

    show = topics_cli.show_topic(plan.vault, step.slug)
    if not show.get("ok"):
        raise ImportProblem(show.get("error") or "TOPIC_SHOW_FAILED", show.get("message") or f"主题 {step.slug} 查询失败")
    refs, _ = topics_config.load_refs(step.refs_path)
    union = list(topics_config.topic_video_ids(step.entry.mapping, refs))
    if list(show.get("videos") or []) != union:
        raise ImportProblem("VIDEO_UNION_MISMATCH", f"主题 {step.slug} 的 show.videos 与 topic_video_ids 不一致")
    wanted = {topics_scan.normalize_video_id(value) for value in (plan.key, *plan.aliases)}
    if not wanted & {topics_scan.normalize_video_id(value) for value in union}:
        raise ImportProblem("VIDEO_NOT_REGISTERED", f"主题 {step.slug} 未登记视频 {plan.key}")
    if not show.get("generated_exists"):
        raise ImportProblem("VIDEO_PAGE_MISSING", f"主题 {step.slug} 生成页不存在")
    generated = Path(show["generated"])
    page = generated.read_text(encoding="utf-8")
    if "## 视频" not in page:
        raise ImportProblem("VIDEO_SECTION_MISSING", f"主题 {step.slug} 生成页缺少 视频 段")
    section = page.split("## 视频", 1)[1].split("\n## ", 1)[0]
    try:
        note_target = Path(os.path.relpath(plan.note_path, generated.parent)).as_posix()
    except ValueError:
        note_target = plan.note_path.as_posix()
    rows = []
    for line in section.splitlines():
        if line.startswith("- "):
            targets = _LINK_TARGET_RE.findall(line)
            if note_target in targets:
                rows.append((line, targets))
    if len(rows) != 1:
        raise ImportProblem("VIDEO_ROW_MISMATCH", f"主题 {step.slug} 的视频段应恰有一行指向笔记 {plan.note_path.name}，实际 {len(rows)} 行")
    row_line, targets = rows[0]
    expected = {note_target} | {
        ref.value for ref in refs
        if ref.kind == "link"
        and topics_scan.normalize_video_id(topics_scan.identify_video_link(ref.value) or "") in wanted
    }
    if plan.payload.uri:
        expected.add(plan.payload.uri)
    if sorted(targets) != sorted(expected):
        raise ImportProblem("VIDEO_ROW_LINK_MISMATCH", f"主题 {step.slug} 的视频行链接与预期不符")
    return {"ok": True, "slug": step.slug, "row": row_line, "videos": union}


def _apply_plan(plan: ImportPlan) -> dict:
    from hydrolitagent.topics import cli as topics_cli
    from hydrolitagent.topics import config as topics_config

    vault = plan.vault

    def stop(code: str, message: str, index: int = 0, slug: str | None = None) -> dict:
        failed = {"error": code, "message": message}
        if slug is not None:
            failed["slug"] = slug
        return _error_report(
            code,
            message,
            dry_run=False,
            matched=plan.matched,
            selected=plan.selected,
            partial=True,
            recoverable=True,
            failed=[failed],
            remaining_topics=[step.slug for step in plan.topics[index:]],
        )

    try:
        if plan.note_action == "create":
            _check_path(vault, plan.note_path, "目标视频笔记", kind="file")
            if plan.note_path.exists():
                raise ImportProblem("TARGET_CHANGED", f"目标视频笔记在预检后出现：{plan.note_path.name}")
            plan.note_path.parent.mkdir(parents=True, exist_ok=True)
            plan.media_dir.mkdir(parents=True, exist_ok=True)
            plan.note_path.write_text(plan.payload.text, encoding="utf-8")
        else:
            if plan.note_path.read_text(encoding="utf-8") != plan.payload.text:
                raise ImportProblem("VIDEO_NOTE_CONFLICT", f"已有视频笔记在预检后发生变化：{plan.note_path.name}")
            if plan.copy_media:
                plan.media_dir.mkdir(parents=True, exist_ok=True)
        for src, target in plan.copy_media:
            _check_path(vault, target, "目标图片", kind="file")
            if target.exists():
                if target.read_bytes() != src.read_bytes():
                    raise ImportProblem("TARGET_DIRTY", f"目标图片在预检后发生变化：{target.name}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        log_path = vault / "log.md"
        _check_path(vault, log_path, "log.md", kind="file")
        _, updated = _log_update(vault, plan.log_entry, plan.payload.name)
        if updated is not None:
            from hydrolitagent.topics.publish import atomic_write_text

            atomic_write_text(log_path, updated)
    except Exception as exc:  # noqa: BLE001
        code = exc.code if isinstance(exc, ImportProblem) else "SCOPED_IMPORT_PARTIAL_FAILURE"
        return stop(code, f"导入阶段失败，部分内容已写入，可重跑恢复：{exc}")

    for index, step in enumerate(plan.topics):
        try:
            if step.needs_ref:
                topics_cli.register_ref(step.refs_path, plan.new_ref, old=step.old_refs)
        except Exception as exc:  # noqa: BLE001
            code = exc.code if isinstance(exc, topics_config.TopicsError) else "REGISTRATION_FAILED"
            return stop(code, f"主题 {step.slug} 注册失败，已完成部分可重跑恢复：{exc}", 0, step.slug)

    for index, step in enumerate(plan.topics):
        try:
            built = topics_cli.build(vault, topic=step.slug, dry_run=False)
            if not built.get("ok") or built.get("exit_code") != 0:
                return stop(
                    "SCOPED_IMPORT_BUILD_FAILED",
                    f"主题 {step.slug} 构建失败：{built.get('error') or built.get('dirty') or built.get('warnings') or built.get('exit_code')}",
                    index,
                    step.slug,
                )
        except Exception as exc:  # noqa: BLE001
            return stop(
                "SCOPED_IMPORT_BUILD_FAILED",
                f"主题 {step.slug} 构建失败，已注册内容保留，可修复后重跑恢复：{exc}",
                index,
                step.slug,
            )

    verification = {}
    for index, step in enumerate(plan.topics):
        try:
            verification[step.slug] = _verify_topic(plan, step)
        except Exception as exc:  # noqa: BLE001
            return stop(
                "SCOPED_IMPORT_VERIFICATION_FAILED",
                f"主题 {step.slug} 验证失败，注册与构建结果保留，可修复后重跑恢复：{exc}",
                index,
                step.slug,
            )

    return {
        "operation": "video_import",
        "ok": True,
        "dry_run": False,
        "matched_topics": list(plan.matched),
        "selected_topics": list(plan.selected),
        "vault": str(vault),
        "note": str(plan.note_path.resolve()),
        "verification": verification,
        "exit_code": 0,
    }


def run_scoped_import(
    args: Any,
    *,
    find_existing: Callable[[str], Path | None],
    fallback_root: Callable[[], Path] | None = None,
) -> dict:
    from hydrolitagent.topics import config as topics_config

    into_vault = bool(getattr(args, "into_vault", False))
    dry_run = not into_vault
    try:
        _validate_flags(args, into_vault=into_vault)
        plan = _plan_import(args, find_existing=find_existing, fallback_root=fallback_root)
        return _apply_plan(plan) if into_vault else _preview_report(plan)
    except ImportProblem as exc:
        return _error_report(exc.code, str(exc), dry_run=dry_run)
    except SystemExit as exc:
        message = exc.code if isinstance(exc.code, str) else "无法识别来源"
        return _error_report("SOURCE_UNSUPPORTED", message or "无法识别来源", dry_run=dry_run)
    except topics_config.TopicsError as exc:
        return _error_report(exc.code, str(exc), dry_run=dry_run)
    except (OSError, UnicodeDecodeError, ValueError, RuntimeError, KeyError) as exc:
        return _error_report("SCOPED_IMPORT_FAILED", str(exc), dry_run=dry_run)
