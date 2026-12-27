"""Stage a verified Worker note and rebuild the selected PC topic."""

import os
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.literature.video_notes import online
from hydrolitagent.literature.video_notes.naming import folder_name
from hydrolitagent.storage.drive import CATALOG, MANIFEST, digest
from hydrolitagent.topics import cli, scan, search
from hydrolitagent.topics.config import SLUG_PATTERN, Ref, load_refs, topic_video_ids
from hydrolitagent.topics.scan import parse_frontmatter, video_paths

CATALOG_MD = "topics/_generated/_topics.md"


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


def additional_entries(items, primary_slug, additional):
    """Validate explicitly selected existing topics without changing files."""

    if not isinstance(additional, (list, tuple)):
        raise Problem("INVALID_REQUEST")
    by_slug = {item.mapping.slug: item for item in items}
    seen = {primary_slug}
    selected = []
    for value in additional:
        if not isinstance(value, str) or not SLUG_PATTERN.fullmatch(value):
            raise Problem("INVALID_REQUEST")
        if value in seen:
            raise Problem("INVALID_REQUEST")
        if value not in by_slug:
            raise Problem("INVALID_CHOICE")
        seen.add(value)
        selected.append(by_slug[value])
    return selected


def _selected(items, slug, additional):
    by_slug = {item.mapping.slug: item for item in items}
    if slug not in by_slug:
        raise Problem("INVALID_CHOICE")
    extras = additional_entries(items, slug, additional)
    slugs = sorted({slug, *(item.mapping.slug for item in extras)})
    return by_slug[slug], [by_slug[value] for value in slugs], slugs


def preflight(root, before, entries):
    """Check refs and reproduce selected pages/catalogs against the baseline."""

    if MANIFEST not in before or not (root / MANIFEST).is_file():
        raise Problem("INDEX_CONFLICT")
    snapshots = {}
    for entry in entries:
        slug = entry.mapping.slug
        refs_path = entry.mapping.path.parent / "refs.toml"
        old, warnings = load_refs(refs_path)
        if warnings:
            raise Problem("REF_CONFLICT")
        snapshots[slug] = (entry, refs_path, old)
    for entry in entries:
        slug = entry.mapping.slug
        report = cli.build(root, topic=slug)
        if not report["ok"] or report["dirty"]:
            raise Problem("INDEX_CONFLICT")
    paths = [
        *(f"topics/_generated/{entry.mapping.slug}.md" for entry in entries),
        CATALOG,
        CATALOG_MD,
        MANIFEST,
    ]
    for path in paths:
        if path in before:
            try:
                data = (root / path).read_bytes()
            except OSError:
                raise Problem("INDEX_STALE") from None
            if digest(data) != before[path]:
                raise Problem("INDEX_STALE")
    return snapshots


def discover(drive, root, key, *, require_source=False):
    """Match topics read-only for one exact video identity and its aliases."""

    _, rows = drive.checkout(root)
    items = catalog(root, rows)
    found = scan.match_videos(scan.scan_videos(root), key)
    if len(found) > 1:
        raise Problem("DUPLICATE_VIDEO")
    if require_source:
        if not found:
            raise Problem("NOT_FOUND")
        try:
            text = found[0].path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            raise Problem("SOURCE_CONFLICT") from None
        meta = parse_frontmatter(text)
        if meta.get("source_id") != "video:" + key:
            raise Problem("SOURCE_CONFLICT")
    aliases = scan.video_aliases(found[0]) if found else ()
    return [
        entry.mapping.slug
        for entry in search.video_topic_matches(items, key, aliases=aliases)
    ]


def _pc_parts(video):
    # Only verified Worker notes may be staged; never regenerate one locally.
    text, timeline = video.get("pc_body"), video.get("pc_timeline")
    if (
        not isinstance(text, str)
        or not text
        or not isinstance(timeline, list)
        or not all(isinstance(item, str) for item in timeline)
    ):
        raise Problem("INVALID_PC_NOTE")
    return text, timeline


def stage_video(root, folder, video, note, slug, targets, text, timeline):
    bv = video["id"]
    found = scan.match_videos(scan.scan_videos(root), bv)
    if len(found) > 1:
        raise Problem("DUPLICATE_VIDEO")
    existing = found[0] if found else None
    body = text.encode()
    if existing is not None:
        if existing.path.read_bytes() != body:
            raise Problem("SOURCE_CONFLICT")
        full = existing.path
        aliases = scan.video_aliases(existing)
    else:
        full = root / "sources/videos" / (folder_name(video) + ".md")
        if full.exists():
            raise Problem("SOURCE_CONFLICT")
        aliases = ()
    detail = folder / "materials/视频解读" / full.name
    if detail.exists():
        raise Problem("INTERPRETATION_EXISTS")
    log = root / "log.md"
    logged = log.read_text(encoding="utf8") if log.exists() else ""
    pending_log = (
        log if bv not in logged and f"[[{full.stem}]]" not in logged else None
    )
    if existing is None:
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(body)
        targets.append(full)
    detail.parent.mkdir(parents=True, exist_ok=True)
    detail.write_text(
        interpretation(video, note, slug, timeline, full, folder), encoding="utf8"
    )
    targets.append(detail)
    if pending_log is not None:
        with log.open("ab") as f:
            f.write(f"\n- 视频入库 [[{full.stem}]]\n".encode())
        targets.append(pending_log)
    return full, detail, aliases


def _register_topics(entries, snapshots, video, aliases, targets):
    bv = video["id"]
    title = plain(video["title"])
    for entry in entries:
        if search.entry_registers_video(entry, bv, aliases=aliases):
            continue
        _, refs_path, old = snapshots[entry.mapping.slug]
        cli.register_ref(refs_path, Ref("video", bv, title), old=old)
        targets.append(refs_path)


def _rebuild(root, entries):
    for entry in entries:
        built = cli.build(root, topic=entry.mapping.slug)
        if not built["ok"] or built["dirty"]:
            raise Problem("INDEX_CONFLICT")


def _verify(root, entries, slug, video, aliases, full, detail, link_url):
    bv = video["id"]
    for entry in entries:
        selected_slug = entry.mapping.slug
        page = (
            root / "topics" / "_generated" / f"{selected_slug}.md"
        ).read_text(encoding="utf8")
        if link_url is not None:
            needed = [link_url]
        else:
            needed = ["sources/videos/" + full.name]
            if selected_slug == slug:
                needed.append("materials/视频解读/" + detail.name)
        if not all(part in page for part in needed):
            raise Problem("INDEX_INCOMPLETE")
        refs_now, warnings = load_refs(entry.mapping.path.parent / "refs.toml")
        if warnings:
            raise Problem("REF_CONFLICT")
        if link_url is None:
            wanted = {scan.normalize_video_id(bv)}
            wanted.update(scan.normalize_video_id(value) for value in aliases)
            registered = {
                scan.normalize_video_id(value)
                for value in topic_video_ids(entry.mapping, refs_now)
            }
            if not (wanted & registered):
                raise Problem("INDEX_INCOMPLETE")


def _changed_files(root, before, targets):
    changes = {}
    for path in targets:
        name = path.relative_to(root).as_posix()
        if name in changes:
            continue
        data = path.read_bytes()
        if digest(data) != before.get(name):
            changes[name] = data
    return changes


def stage(root, rows, before, video, note, slug, additional=()):
    items = catalog(root, rows)
    primary, entries, selected = _selected(items, slug, additional)
    link_only = bool(video.get("link_only"))
    if link_only and len(selected) > 1:
        raise Problem("INVALID_REQUEST")
    parts = None if link_only else _pc_parts(video)
    snapshots = preflight(root, before, entries)
    bv = video["id"]
    folder = primary.mapping.path.parent
    generated = "topics/_generated/" + slug + ".md"
    targets = []
    full = detail = None
    aliases = ()
    link_url = None
    if link_only:
        link_url = online.youtube_link(bv)
        ref = cli.youtube_placeholder(bv)
        _, refs_path, old = snapshots[slug]
        if not any(r.kind == ref.kind and r.value == ref.value for r in old):
            cli.record_video_ref(refs_path, old, ref)
            targets.append(refs_path)
        result = {"link": link_url, "index": generated, "topic": slug}
    else:
        full, detail, aliases = stage_video(
            root, folder, video, note, slug, targets, *parts
        )
        result = {
            "source": full.relative_to(root).as_posix(),
            "interpretation": detail.relative_to(root).as_posix(),
            "index": generated,
            "topic": slug,
        }
        if len(selected) > 1:
            result["selected_topics"] = list(selected)
        _register_topics(entries, snapshots, video, aliases, targets)
    _rebuild(root, entries)
    _verify(root, entries, slug, video, aliases, full, detail, link_url)
    targets.extend(
        root / "topics" / "_generated" / f"{value}.md" for value in selected
    )
    targets.extend(root / path for path in (CATALOG, CATALOG_MD, MANIFEST))
    return result, _changed_files(root, before, targets)
