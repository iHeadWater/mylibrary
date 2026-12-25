"""Stage a verified Worker note and rebuild the selected PC topic."""

import os
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.literature.video_notes import online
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
    # Only verified Worker notes may be staged; never regenerate one locally.
    text, timeline = video.get("pc_body"), video.get("pc_timeline")
    if (
        not isinstance(text, str)
        or not text
        or not isinstance(timeline, list)
        or not all(isinstance(item, str) for item in timeline)
    ):
        raise Problem("INVALID_PC_NOTE")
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
