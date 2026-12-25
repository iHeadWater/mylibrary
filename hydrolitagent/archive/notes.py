"""Render a cited reading note and rebuild the selected PC topic in staging."""

import json
import os
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.literature.video_notes import fmt, online
from hydrolitagent.literature.video_notes.naming import folder_name
from hydrolitagent.storage.drive import CATALOG, MANIFEST, digest
from hydrolitagent.topics import cli, search
from hydrolitagent.topics.config import Ref, load_refs
from hydrolitagent.topics.scan import video_paths


def plain(value, limit=1600):
    if not clean(value, limit):
        raise Problem("INVALID_NOTE")
    return value.translate(str.maketrans("[]<>", "［］＜＞"))


def source(root, bv):
    found = video_paths(root, bv)
    if len(found) > 1:
        raise Problem("DUPLICATE_VIDEO")
    return found[0] if found else None


def catalog(root, rows):
    items = search.catalog(root)
    expected = {t["slug"]: (t["title"], t["path"]) for t in rows}
    actual = {
        e.mapping.slug: (
            e.mapping.title,
            e.mapping.path.parent.relative_to(root).as_posix(),
        )
        for e in items
    }
    if actual != expected:
        raise Problem("STALE_CATALOG")
    return items


def registration(note):
    if not isinstance(note, dict) or set(note) != {"topics"}:
        raise Problem("NO_VIDEO_EVIDENCE")
    return {
        "topics": note["topics"],
        "chapters": [],
        "summary": "待解读。仅登记视频素材，未分析内容。",
        "limits": "没有字幕或云端分析结果。原片已单独保存并核验。",
    }


def render(video, note):
    if (
        not isinstance(note, dict)
        or not isinstance(note.get("topics"), dict)
        or not note["topics"]
    ):
        raise Problem("INVALID_NOTE")
    if video.get("link_only"):
        if set(note) != {"topics"}:
            raise Problem("NO_VIDEO_EVIDENCE")
        return "仅保存 YouTube 链接（未解读）\n\n" + online.youtube_link(
            video["id"]
        ), []
    is_file = video.get("source") == "file"
    chapters = note.get("chapters")
    minimum = 0 if is_file and not video["cues"] else 1
    if not isinstance(chapters, list) or not minimum <= len(chapters) <= 60:
        raise Problem("INVALID_NOTE")
    title = plain(video["title"], 240)
    meta = {
        "title": title,
        "platform": "local" if is_file else online.platform(video["id"]),
        "source_id": "video:" + video["id"],
        "author": video["author"],
    }
    if is_file:
        kind = "飞书附件（缓存可能过期）" if video["attachment"] else "本地视频"
        description = f"{kind} · {plain(video['filename'], 300)} · {video['bytes']} 字节 · [原片](../../{video['original']})"
        meta.update(
            source_type="video",
            file_bytes=video["bytes"],
            original=video["original"],
            sha256=video["sha256"],
            md5=video["md5"],
            file_date=video["date"],
        )
        evidence = video["origin"]
    else:
        url = online.watch_url(video["id"])
        if meta["platform"] == "youtube":
            meta["url"] = url
        meta["duration_s"] = int(video["duration"])
        description = f"[原视频]({url}) · {plain(video['author'] or '未知作者')} · {fmt(video['duration'])}"
        evidence = video["origin"] + "。以下为道元解读，请对照原视频核实。"
    lines = [
        "---",
        *(
            key + ": " + json.dumps(val, ensure_ascii=False)
            for key, val in meta.items()
        ),
        "---",
        "",
        "# " + title,
        "",
        description,
        "",
        "依据：" + evidence,
        "",
        "## 核心观点",
        "",
        plain(note.get("summary")),
    ]
    timeline = []
    last = 0
    for chapter in chapters:
        i = chapter.get("cue") if isinstance(chapter, dict) else None
        if type(i) is not int or not last < i <= len(video["cues"]):
            raise Problem("INVALID_NOTE")
        last = i
        cue = video["cues"][i - 1]
        sec = int(cue["start"])
        stamp = (
            fmt(sec)
            if is_file
            else f"[{fmt(sec)}]({online.watch_url(video['id'], sec)})"
        )
        label = stamp + " " + plain(chapter.get("heading"), 100)
        timeline.append("- " + label)
        lines.extend(
            [
                "",
                "## " + label,
                "",
                plain(chapter.get("body"), 4000),
                "",
                ("> 云端画面描述　" if cue.get("visual") else "> 原文片段　")
                + plain(cue["text"][:240]),
            ]
        )
    if video["frames"]:
        lines.extend(["", "## 视频画面"])
        for frame in video["frames"]:
            name = frame["name"]
            lines.extend(
                [
                    "",
                    f"![{fmt(frame['second'])}](../../media/videos/{video['id']}/{name})",
                ]
            )
            description = note.get("visuals", {}).get(name)
            if description:
                lines.extend(["", plain(description)])
    lines.extend(["", "## 适用条件与局限", "", plain(note.get("limits")), ""])
    return "\n".join(lines), timeline


def interpretation(video, note, slug, timeline, full, folder):
    link = Path(os.path.relpath(full, folder / "materials/视频解读")).as_posix()
    return "\n".join(
        [
            "# " + plain(video["title"]),
            "",
            plain(note["summary"]),
            "",
            "## 与本主题的关系",
            "",
            plain(note["topics"][slug]),
            "",
            *timeline,
            "",
            "## 适用条件与局限",
            "",
            plain(note["limits"]),
            "",
            f"[完整笔记](<{link}>)",
            "",
        ]
    )


def stage(root, rows, before, video, note, slug):
    items = catalog(root, rows)
    entry = next((i for i in items if i.mapping.slug == slug), None)
    if not entry:
        raise Problem("INVALID_CHOICE")
    folder = entry.mapping.path.parent
    generated = "topics/_generated/" + slug + ".md"
    # Reproduce the index first. A partial mirror must not replace a richer page.
    check = cli.build(root, topic=slug)
    if not check["ok"] or check["dirty"]:
        raise Problem("INDEX_CONFLICT")
    for path in (generated, CATALOG, "topics/_generated/_topics.md", MANIFEST):
        if path in before and digest((root / path).read_bytes()) != before[path]:
            raise Problem("INDEX_STALE")
    refs = folder / "refs.toml"
    old, warnings = load_refs(refs)
    if warnings:
        raise Problem("REF_CONFLICT")
    targets = []
    if video.get("link_only"):
        url = online.youtube_link(video["id"])
        ref = cli.youtube_placeholder(video["id"])
        result = {"link": url, "index": generated, "topic": slug}
        required = [url]
    else:
        full, detail = stage_video(root, folder, video, note, slug, targets)
        bv = video["id"]
        ref = Ref("video", bv, plain(video["title"]))
        if bv in entry.mapping.videos or any(
            bv in sub.videos for sub in entry.mapping.subtopics
        ):
            ref = None
        result = {
            "source": full.relative_to(root).as_posix(),
            "interpretation": detail.relative_to(root).as_posix(),
            "index": generated,
            "topic": slug,
        }
        required = ["sources/videos/" + full.name, "materials/视频解读/" + detail.name]
    if ref and not any(r.kind == ref.kind and r.value == ref.value for r in old):
        cli.record_video_ref(refs, old, ref)
        targets.append(refs)
    built = cli.build(root, topic=slug)
    if not built["ok"] or built["dirty"]:
        raise Problem("INDEX_CONFLICT")
    page = (root / generated).read_text(encoding="utf8")
    if not all(part in page for part in required):
        raise Problem("INDEX_INCOMPLETE")
    targets.extend(
        root / p for p in (generated, CATALOG, "topics/_generated/_topics.md", MANIFEST)
    )

    def rel(path):
        return path.relative_to(root).as_posix()

    return result, {
        rel(p): p.read_bytes()
        for p in targets
        if digest(p.read_bytes()) != before.get(rel(p))
    }


def stage_video(root, folder, video, note, slug, targets):
    bv = video["id"]
    if "pc_body" in video:
        text, timeline = video["pc_body"], video["pc_timeline"]
    else:
        text, timeline = render(video, note)
    filename = folder_name(video) + ".md"
    full = source(root, bv)
    if full is None:
        full = root / "sources/videos" / filename
        if full.exists():
            raise Problem("SOURCE_CONFLICT")
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(text.encode())
        targets.append(full)
    detail = folder / "materials/视频解读" / full.name
    if detail.exists():
        raise Problem("INTERPRETATION_EXISTS")
    detail.parent.mkdir(parents=True, exist_ok=True)
    detail.write_text(
        interpretation(video, note, slug, timeline, full, folder), encoding="utf8"
    )
    targets.append(detail)
    log = root / "log.md"
    logged = log.read_text(encoding="utf8") if log.exists() else ""
    if bv not in logged and f"[[{full.stem}]]" not in logged:
        with log.open("ab") as f:
            f.write(f"\n- 视频入库 [[{full.stem}]]\n".encode())
        targets.append(log)
    return full, detail
