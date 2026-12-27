"""把主题映射渲染成一张确定性的素材索引页。

输出不含时间戳：同一输入必须得到同一份字节，发布层才能用哈希判断是否需要重写。
链接一律相对 ``topics/_generated/``（或调用方传入的 ``generated_dir``），与阅读层
保持同一套相对路径规则。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from hydrolitagent.literature.video_notes.links import markdown as player_link

from .config import INDEX_FILENAME, Ref, TopicMapping
from .scan import Material, ResolvedFileRef, VideoNote, match_videos

_PLACEHOLDER_TITLE = re.compile(r"YouTube · [A-Za-z0-9_-]{11}")


@dataclass(frozen=True)
class RenderResult:
    filename: str
    text: str
    missing_videos: tuple[str, ...] = ()
    missing_themes: tuple[str, ...] = ()
    missing_files: tuple[str, ...] = ()
    outside_files: tuple[str, ...] = ()
    conflicts: tuple[dict, ...] = ()
    video_count: int = 0
    material_count: int = 0


@dataclass(frozen=True)
class _Assigned:
    video: VideoNote
    sub_label: str = ""
    title: str = ""
    links: tuple[Ref, ...] = ()


def human_duration(seconds: int | None) -> str:
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _relative(target: Path, from_dir: Path) -> str:
    try:
        return Path(os.path.relpath(target, from_dir)).as_posix()
    except ValueError:
        # Windows 跨盘符：保留绝对路径，链接检查会跳过这类目标。
        return target.as_posix()


def _escape_text(text: str) -> str:
    clean = "".join(ch if ord(ch) >= 32 else " " for ch in text)
    clean = " ".join(clean.split())
    return (
        clean.replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("[", r"\[")
        .replace("]", r"\]")
    )


def _link(text: str, target: Path, from_dir: Path) -> str:
    return f"[{_escape_text(text)}](<{_relative(target, from_dir)}>)"


def _external_link(text: str, url: str) -> str:
    label = _escape_text(text)
    safe = _safe_external_url(url)
    if safe is None:
        return label
    return f"[{label}](<{safe}>)"


def _safe_external_url(url: str) -> str | None:
    if not isinstance(url, str):
        return None
    encoded = "".join(
        f"%{ord(ch):02X}"
        if ord(ch) < 32 or ord(ch) == 127 or ch in '<>"\\ '
        else ch
        for ch in url
    )
    try:
        parsed = urlsplit(encoded)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    return encoded


def _is_placeholder_title(title: str) -> bool:
    return bool(title and _PLACEHOLDER_TITLE.fullmatch(title))


def _link_video_key(value: str) -> str | None:
    from hydrolitagent.literature.video_notes import online

    try:
        return online.identify(value)
    except online.SourceError:
        return None


def _theme_link(theme_id: str, target: Path, from_dir: Path) -> str:
    return f"[{theme_id}]({_relative(target, from_dir)})"


def _sub_label(mapping: TopicMapping, slug: str) -> str:
    if not slug:
        return ""
    for sub in mapping.subtopics:
        if sub.slug == slug:
            return sub.title
    return slug


def _resolve(
    mapping: TopicMapping,
    videos: tuple[VideoNote, ...],
    video_refs: tuple[Ref, ...] = (),
    link_refs: tuple[Ref, ...] = (),
):
    assigned: list[_Assigned] = []
    missing: list[str] = []
    conflicts: list[dict] = []
    used: set[Path] = set()
    extra_refs: dict[Path, list[Ref]] = {}
    registrations: list[tuple[VideoNote, str]] = []

    def take(value: str, sub_label: str = "", source_ref: Ref | None = None) -> None:
        candidates = match_videos(videos, value)
        if not candidates:
            missing.append(value)
            return
        if len(candidates) > 1:
            conflicts.append(
                {
                    "code": "DUPLICATE_VIDEO",
                    "message": f"视频引用 {value} 对应多份笔记，未关联",
                    "video": value,
                }
            )
            return
        video = candidates[0]
        if source_ref is not None:
            extra_refs.setdefault(video.path, []).append(source_ref)
        if video.path in used:
            return
        used.add(video.path)
        registrations.append((video, sub_label))

    for ref in mapping.videos:
        take(ref)
    for sub in mapping.subtopics:
        for ref in sub.videos:
            take(ref, sub.title)
    for ref in video_refs:
        take(ref.value, _sub_label(mapping, ref.sub), ref)

    grouped: dict[Path, list[Ref]] = {}
    ungrouped: list[Ref] = []
    resolved_videos = [video for video, _sub in registrations]
    for ref in link_refs:
        key = _link_video_key(ref.value)
        matches = match_videos(resolved_videos, key) if key else ()
        if len(matches) == 1:
            grouped.setdefault(matches[0].path, []).append(ref)
        elif len(matches) > 1:
            conflicts.append(
                {
                    "code": "DUPLICATE_VIDEO",
                    "message": f"链接 {ref.value} 对应多份笔记，未分组",
                }
            )
            ungrouped.append(ref)
        else:
            ungrouped.append(ref)

    for video, sub_label in registrations:
        links = tuple(grouped.get(video.path, ()))
        refs_for_video = tuple(extra_refs.get(video.path, ()))
        title = ""
        for ref in (*links, *refs_for_video):
            if ref.title and not _is_placeholder_title(ref.title):
                title = ref.title
                break
        if not title:
            title = video.title
        sub = sub_label
        if not sub:
            for ref in (*links, *refs_for_video):
                if ref.sub:
                    sub = _sub_label(mapping, ref.sub)
                    break
        assigned.append(_Assigned(video, sub, title, links))
    return assigned, ungrouped, missing, used, conflicts


def _conflicts(mapping: TopicMapping, assigned: list[_Assigned]) -> tuple[dict, ...]:
    result: list[dict] = []
    for item in assigned:
        if item.video.themes and mapping.slug not in item.video.themes:
            result.append(
                {
                    "code": "THEME_CONFLICT",
                    "message": f"{item.video.title} 的 frontmatter themes 不含 {mapping.slug}",
                    "video": item.video.title,
                }
            )
    return tuple(result)


def _material_groups(materials: tuple[Material, ...]) -> list[tuple[str, list[Material]]]:
    groups: dict[str, list[Material]] = {}
    for item in materials:
        groups.setdefault(item.group, []).append(item)
    # 平铺文件（group 为空）排在最前，其余按组名排序；组内保持 rel 顺序。
    return [(name, groups[name]) for name in sorted(groups, key=lambda name: (name != "", name))]


def render_topic(
    mapping: TopicMapping,
    videos: tuple[VideoNote, ...],
    theme_pages: dict[str, Path],
    *,
    other_referenced: frozenset[str] = frozenset(),
    generated_dir: Path | None = None,
    materials: tuple[Material, ...] = (),
    file_refs: tuple[ResolvedFileRef, ...] = (),
    link_refs: tuple[Ref, ...] = (),
    video_refs: tuple[Ref, ...] = (),
    catalog_name: str | None = None,
) -> RenderResult:
    from_dir = (
        Path(generated_dir)
        if generated_dir is not None
        else mapping.path.parent.parent / "_generated"
    )
    assigned, ungrouped_links, missing_videos, used, video_conflicts = _resolve(
        mapping, videos, video_refs, link_refs
    )
    missing_themes = tuple(theme for theme in mapping.themes if theme not in theme_pages)
    conflicts = (*_conflicts(mapping, assigned), *video_conflicts)

    lines: list[str] = [
        f"# {mapping.title} · 素材索引",
        "",
        f"> 自动生成，勿手改。来源：{_relative(mapping.path, from_dir)}",
    ]
    index_path = mapping.path.parent / INDEX_FILENAME
    if index_path.is_file():
        lines.append(f"> 学习路线：{_link('index.md', index_path, from_dir)}")
    if catalog_name:
        lines.append(f"> 全部主题：{_link('主题目录', from_dir / catalog_name, from_dir)}")
    lines.append("")

    lines.extend(["## 论文主题页", ""])
    if mapping.themes:
        for theme in mapping.themes:
            page = theme_pages.get(theme)
            if page is None:
                lines.append(f"- 缺失：{theme} 尚未生成（先跑 `cards index`）")
            else:
                lines.append(f"- {_theme_link(theme, page, from_dir)}")
    else:
        lines.append("- 未指定论文主题。")

    lines.extend(["", f"## 视频（{len(assigned)}）", ""])
    if assigned:
        for item in assigned:
            detail: list[str] = []
            if item.video.player_url:
                detail.append(player_link(item.video.player_url))
            duration = human_duration(item.video.duration_s)
            if duration:
                detail.append(f"时长 {duration}")
            if item.video.author:
                detail.append(_escape_text(item.video.author))
            if item.sub_label:
                detail.append(f"子题：{_escape_text(item.sub_label)}")
            for ref in item.links:
                label = (
                    ref.title
                    if ref.title
                    and not _is_placeholder_title(ref.title)
                    and ref.title != item.title
                    else "原始链接"
                )
                detail.append(_external_link(label, ref.value))
            link = _link(item.title or item.video.title, item.video.path, from_dir)
            lines.append(" · ".join([f"- {link}", *detail]))
    else:
        lines.append("- 暂无已归类视频。")

    scanned_paths = {item.path.resolve() for item in materials}
    ok_refs: list[ResolvedFileRef] = []
    missing_files: list[str] = []
    outside_files: list[str] = []
    for item in file_refs:
        if item.status == "missing":
            missing_files.append(item.ref.value)
        elif item.status == "outside":
            outside_files.append(item.ref.value)
        elif item.path is not None and item.path.resolve() not in scanned_paths:
            ok_refs.append(item)

    material_count = len(materials) + len(ok_refs)
    lines.extend(["", f"## 资料（{material_count}）", ""])
    if material_count:
        block: list[str] = []
        for group, items in _material_groups(materials):
            if group:
                if block and block[-1] != "":
                    block.append("")
                block.extend([f"### {group}", ""])
            for item in items:
                block.append(f"- {_link(item.name, item.path, from_dir)}")
        while block and block[-1] == "":
            block.pop()
        if block:
            lines.extend(block)
        if ok_refs and block:
            lines.append("")
        for item in ok_refs:
            assert item.path is not None
            detail: list[str] = []
            if item.ref.sub:
                detail.append(f"子题：{_sub_label(mapping, item.ref.sub)}")
            link = _link(item.ref.title or item.path.name, item.path, from_dir)
            lines.append(" · ".join([f"- {link}", *detail]))
    else:
        lines.append("- 暂无资料。")

    lines.extend(["", f"## 链接（{len(ungrouped_links)}）", ""])
    if ungrouped_links:
        for ref in ungrouped_links:
            lines.append(f"- {_external_link(ref.title or ref.value, ref.value)}")
    else:
        lines.append("- 暂无链接。")

    own = set(mapping.videos)
    for sub in mapping.subtopics:
        own.update(sub.videos)
    own.update(ref.value for ref in video_refs)
    excluded = own | set(other_referenced)
    unfiled = sorted(
        (
            video
            for video in videos
            if video.path not in used and not set(video.keys) & excluded
        ),
        key=lambda video: video.path.name,
    )
    lines.extend(["", f"## 未归类视频（{len(unfiled)}）", ""])
    if unfiled:
        for video in unfiled:
            lines.append(f"- {_link(video.title, video.path, from_dir)}")
    else:
        lines.append("- 无。")

    report: list[str] = []
    for ref in missing_videos:
        report.append(f"- 缺失视频引用：{ref}")
    for theme in missing_themes:
        report.append(f"- 缺失主题页：{theme}")
    for item in conflicts:
        report.append(f"- 冲突：{item['message']}")
    for ref in missing_files:
        report.append(f"- 缺失文件引用：{ref}")
    for ref in outside_files:
        report.append(f"- 文件在 vault 之外，未链接：{ref}")
    if report:
        lines.extend(["", "## 报告", "", *report])

    lines.append("")
    return RenderResult(
        filename=f"{mapping.slug}.md",
        text="\n".join(lines),
        missing_videos=tuple(missing_videos),
        missing_themes=missing_themes,
        missing_files=tuple(missing_files),
        outside_files=tuple(outside_files),
        conflicts=conflicts,
        video_count=len(assigned),
        material_count=material_count,
    )
