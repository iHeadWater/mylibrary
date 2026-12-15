"""把主题映射渲染成一张确定性的素材索引页。

输出不含时间戳：同一输入必须得到同一份字节，发布层才能用哈希判断是否需要重写。
链接一律相对 ``topics/_generated/``，与阅读层保持同一套相对路径规则。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .config import SubTopic, TopicMapping
from .scan import VideoNote


@dataclass(frozen=True)
class RenderResult:
    filename: str
    text: str
    missing_videos: tuple[str, ...] = ()
    missing_themes: tuple[str, ...] = ()
    conflicts: tuple[dict, ...] = ()
    video_count: int = 0


@dataclass(frozen=True)
class _Assigned:
    video: VideoNote
    subtopic: SubTopic | None = None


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


def _link(text: str, target: Path, from_dir: Path) -> str:
    safe = text.replace("[", r"\[").replace("]", r"\]")
    return f"[{safe}](<{_relative(target, from_dir)}>)"


def _theme_link(theme_id: str, target: Path, from_dir: Path) -> str:
    return f"[{theme_id}]({_relative(target, from_dir)})"


def _resolve(mapping: TopicMapping, videos: tuple[VideoNote, ...]):
    by_key: dict[str, VideoNote] = {}
    for video in videos:
        for key in video.keys:
            by_key.setdefault(key, video)

    assigned: list[_Assigned] = []
    missing: list[str] = []
    used: set[Path] = set()
    for ref in mapping.videos:
        video = by_key.get(ref)
        if video is None:
            missing.append(ref)
        elif video.path not in used:
            used.add(video.path)
            assigned.append(_Assigned(video))
    for sub in mapping.subtopics:
        for ref in sub.videos:
            video = by_key.get(ref)
            if video is None:
                missing.append(ref)
            elif video.path not in used:
                used.add(video.path)
                assigned.append(_Assigned(video, sub))
    return assigned, missing, used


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


def render_topic(
    mapping: TopicMapping,
    videos: tuple[VideoNote, ...],
    theme_pages: dict[str, Path],
    *,
    other_referenced: frozenset[str] = frozenset(),
) -> RenderResult:
    from_dir = mapping.path.parent.parent / "_generated"
    assigned, missing_videos, used = _resolve(mapping, videos)
    missing_themes = tuple(theme for theme in mapping.themes if theme not in theme_pages)
    conflicts = _conflicts(mapping, assigned)

    lines: list[str] = [
        f"# {mapping.title} · 素材索引",
        "",
        f"> 自动生成，勿手改。来源：topics/{mapping.slug}/mapping.toml",
        "",
        "## 论文主题页",
        "",
    ]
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
            duration = human_duration(item.video.duration_s)
            if duration:
                detail.append(f"时长 {duration}")
            if item.video.author:
                detail.append(item.video.author)
            if item.subtopic is not None:
                detail.append(f"子题：{item.subtopic.title}")
            link = _link(item.video.title, item.video.path, from_dir)
            lines.append(" · ".join([f"- {link}", *detail]))
    else:
        lines.append("- 暂无已归类视频。")

    own = set(mapping.videos)
    for sub in mapping.subtopics:
        own.update(sub.videos)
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
    if report:
        lines.extend(["", "## 报告", "", *report])

    lines.append("")
    return RenderResult(
        filename=f"{mapping.slug}.md",
        text="\n".join(lines),
        missing_videos=tuple(missing_videos),
        missing_themes=missing_themes,
        conflicts=conflicts,
        video_count=len(assigned),
    )