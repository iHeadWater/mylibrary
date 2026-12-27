"""Registered web/video note reading and web-note staging plans.

Reading reuses the topic metadata checkout shared with ``archive.query`` so
custom registered topic locations, ``mapping.toml`` video associations and
``refs.toml`` entries are interpreted exactly once.  Note bodies are loaded
only after a registered association has been found, are redacted before
4000-character paging, and are never addressed by a caller supplied path.

Staging validates the raw ``schema_version=1`` evidence payload through
``capture.source.draft``, materializes a disposable Drive checkout under the
caller supplied private staging directory, applies the same link/file ref
rules as ``capture.archive.publish`` and returns a plan without publishing.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from hydrolitagent.archive import creation, notes, query
from hydrolitagent.archive.state import encode_changes
from hydrolitagent.capture.source import draft, source_id
from hydrolitagent.common import Problem, clean
from hydrolitagent.literature.video_notes import online
from hydrolitagent.storage.drive import CATALOG, MANIFEST, Drive, digest
from hydrolitagent.storage.local import Local
from hydrolitagent.topics import cli, scan, search
from hydrolitagent.topics.config import (
    SLUG_PATTERN,
    Ref,
    TopicsError,
    load_refs,
)

CATALOG_MD = creation.CATALOG_MD
PAGE_SIZE = 4000
_SENSITIVE_QUERY = re.compile(
    r"(token|secret|signature|password|api[-_]?key|authorization|credential|^sig$)",
    re.IGNORECASE,
)


def _problem_from_topics(exc):
    """Return a caller-safe ``Problem`` for a ``TopicsError``."""

    return Problem(getattr(exc, "code", "INVALID_REQUEST") or "INVALID_REQUEST")


def _offset(args):
    offset = args.get("offset", 0)
    if type(offset) is not int or offset < 0:
        raise Problem("INVALID_REQUEST")
    return offset


def _check_args(args, allowed):
    if not isinstance(args, dict) or args.keys() - allowed:
        raise Problem("INVALID_REQUEST")
    return _offset(args)


def _page(text, offset):
    """Redact ``text`` first, then slice one 4000-character page."""

    redacted = query.redact(text)
    if offset > len(redacted):
        return "", None
    end = offset + PAGE_SIZE
    return redacted[offset:end], end if end < len(redacted) else None


def _note_result(source_rel, topics, text, offset):
    markdown, nxt = _page(text, offset)
    return {
        "source": source_rel,
        "topics": list(topics),
        "markdown": markdown,
        "next": nxt,
    }


_BV_KEY = re.compile(r"BV[A-Za-z0-9]{10}")
_YOUTUBE_KEY = re.compile(r"youtube-[A-Za-z0-9_-]{11}")
_LOCAL_KEY = re.compile(r"local-[a-f0-9]{10}")
_KEY_FORMATS = (_BV_KEY, _YOUTUBE_KEY, _LOCAL_KEY)
_TRAILING_KEY = re.compile(
    r"[（(]((?:BV[A-Za-z0-9]{10})|(?:youtube-[A-Za-z0-9_-]{11})"
    r"|(?:local-[a-f0-9]{10}))[）)]\s*$"
)


def _supported_key(value):
    """Return whether ``value`` is a real video identifier format."""

    return isinstance(value, str) and any(
        pattern.fullmatch(value) for pattern in _KEY_FORMATS
    )


def _explicit_key(stem):
    """Return the identifier explicitly encoded by a note filename, if any.

    Only the bare filename and the conventional trailing ``（<id>）``
    suffix produced by the video naming rules count as an explicit
    identity hint.  An identifier merely mentioned inside a title is not
    the file identity and yields no hint.
    """

    if _supported_key(stem):
        return stem
    match = _TRAILING_KEY.search(stem)
    return match.group(1) if match else None


def _video_key(args):
    has_url = "url" in args
    has_id = "video_id" in args
    if has_url == has_id:
        raise Problem("INVALID_REQUEST")
    if has_url:
        try:
            return online.identify(args["url"])
        except online.SourceError:
            raise Problem("INVALID_LINK") from None
    key = args["video_id"]
    if not _supported_key(key):
        raise Problem("INVALID_REQUEST")
    return key


def _video_topics(entries, key, aliases=()):
    """Collect topic slugs registered for ``key`` or an alias of its note.

    Only real registrations count: ``mapping.toml`` videos, subtopic
    videos and ``refs.toml`` entries of kind ``video``.  A plain link
    placeholder (for example an unpromoted YouTube URL stored before a
    note existed) never substitutes for an archived video registration.
    """

    wanted = {key, *aliases}
    topics = []
    for entry in entries:
        mapping = entry.mapping
        values = set(mapping.videos)
        for sub in mapping.subtopics:
            values.update(sub.videos)
        values.update(ref.value for ref in entry.refs if ref.kind == "video")
        if values & wanted:
            topics.append(mapping.slug)
    return sorted(dict.fromkeys(topics))


def _same_link(ref, identity):
    if ref.kind != "link":
        return False
    try:
        return source_id(ref.value) == identity
    except TopicsError:
        return False


def _web_topics(entries, identity, note_rel):
    """Return slugs holding both the source link and the file ref.

    A lone link, a lone file reference, or the two references split
    across different topics do not register the note body for reading.
    """

    topics = []
    for entry in entries:
        has_link = any(_same_link(ref, identity) for ref in entry.refs)
        has_file = any(
            ref.kind == "file" and ref.value == note_rel for ref in entry.refs
        )
        if has_link and has_file:
            topics.append(entry.mapping.slug)
    return sorted(dict.fromkeys(topics))


def _recent_rows(reader, offset, limit):
    """Return paged recent-video rows for a Local or Drive reader."""

    if isinstance(reader, Drive):
        rows = [
            {"title": row["title"], "path": row["path"]}
            for row in reader.recent_videos()
        ]
        basis = "drive_created"
    elif isinstance(reader, Local):
        timed = reader.timed_files("sources/videos")
        ordered = sorted(
            timed.items(), key=lambda item: (item[1], item[0]), reverse=True
        )
        rows = [{"title": Path(path).stem, "path": path} for path, _mtime in ordered]
        basis = "mtime"
    else:
        raise Problem("INVALID_REQUEST")
    end = offset + limit
    return {
        "videos": rows[offset:end],
        "total": len(rows),
        "next": end if end < len(rows) else None,
        "time_basis": basis,
    }


def read(reader, tool, args):
    """Read one registered note or list recent videos through ``reader``.

    Args:
        reader: A ``storage.local.Local`` or ``storage.drive.Drive`` reader
            already pinned to exactly one library.
        tool: ``read_web_note``, ``read_video_note`` or
            ``list_recent_videos``.
        args: Business arguments only; offsets are character offsets for
            notes and row offsets for the recent-video list.

    Returns:
        A plain dict without vault keys.  Note results carry ``source``
        (vault relative), ``topics``, ``markdown`` and ``next``.

    Raises:
        Problem: For unknown tools, invalid or exclusive arguments,
            unregistered content, duplicates and unsafe metadata.
    """

    if not isinstance(reader, (Local, Drive)):
        raise Problem("INVALID_REQUEST")
    if tool == "list_recent_videos":
        offset = _check_args(args, {"offset", "limit"})
        limit = args.get("limit", 5)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise Problem("INVALID_REQUEST")
        return _recent_rows(reader, offset, limit)
    if tool not in ("read_web_note", "read_video_note"):
        raise Problem("INVALID_REQUEST")

    if tool == "read_web_note":
        offset = _check_args(args, {"url", "offset"})
        url = args.get("url")
        if not isinstance(url, str) or not clean(url, 4096):
            raise Problem("INVALID_REQUEST")
        try:
            identity = source_id(url)
        except TopicsError as exc:
            raise _problem_from_topics(exc) from None
        note_rel = f"sources/web/{identity}.md"
        key = identity
    else:
        offset = _check_args(args, {"url", "video_id", "offset"})
        key = _video_key(args)
        note_rel = None

    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "vault"
            root.mkdir()
            query.checkout(reader, root, "search", None)
            entries = search.catalog(root)

            if tool == "read_web_note":
                topics = _web_topics(entries, key, note_rel)
                if not topics:
                    raise Problem("NOT_REGISTERED")
                files = reader.list_files(["/sources/web/*.md"])
                if note_rel not in files:
                    raise Problem("NOT_REGISTERED")
                reader.retrieve(root, files, {note_rel})
                target = root / note_rel
                text = target.read_text(encoding="utf-8-sig")
                return _note_result(note_rel, topics, text, offset)

            files = reader.list_files(["/sources/videos/*.md"])
            if not files:
                raise Problem("NOT_REGISTERED")
            # Load only plausible candidates: files whose conventional
            # filename identity is a different video are excluded by
            # metadata alone, while arbitrarily named historical notes
            # stay discoverable.  A filename hint never proves identity;
            # every candidate body is verified by its frontmatter below.
            candidates = {
                rel for rel in files if (_explicit_key(Path(rel).stem) or key) == key
            }
            if not candidates:
                raise Problem("NOT_REGISTERED")
            reader.retrieve(root, files, candidates)
            matches = [
                video
                for video in scan.scan_videos(root)
                if key in video.keys
                and (not key.startswith("youtube-") or "video:" + key in video.keys)
            ]
            if not matches:
                raise Problem("NOT_REGISTERED")
            if len(matches) > 1:
                raise Problem("DUPLICATE_VIDEO")
            found = matches[0].path
            topics = _video_topics(entries, key, matches[0].keys)
            if not topics:
                raise Problem("NOT_REGISTERED")
            rel = found.relative_to(root).as_posix()
            text = found.read_text(encoding="utf-8-sig")
            return _note_result(rel, topics, text, offset)
    except TopicsError as exc:
        raise _problem_from_topics(exc) from None


def _validate_web_payload(payload):
    """Validate raw evidence and return the trusted draft item."""

    if not isinstance(payload, dict):
        raise Problem("INVALID_REQUEST")
    source = payload.get("source")
    if isinstance(source, dict):
        url = source.get("url")
        if isinstance(url, str):
            try:
                parsed = urlsplit(url)
                if parsed.username is not None or parsed.password is not None:
                    raise Problem("INVALID_LINK")
                if any(
                    _SENSITIVE_QUERY.search(name)
                    for name, _value in parse_qsl(parsed.query, keep_blank_values=True)
                ):
                    raise Problem("INVALID_LINK")
            except Problem:
                raise
            except ValueError:
                raise Problem("INVALID_LINK") from None
    try:
        item = draft(payload)
    except TopicsError as exc:
        raise _problem_from_topics(exc) from None
    if item.get("coverage") == "title":
        raise Problem("TITLE_ONLY")
    if not item.get("markdown") or not item.get("source_id"):
        raise Problem("INVALID_REQUEST")
    return item


def _load_existing_note(drive, root, before, note_rel, markdown):
    """Load only the target web note and verify any existing bytes."""

    if note_rel not in before:
        return False
    data = drive.read(note_rel)
    if digest(data) != before[note_rel]:
        raise Problem("REMOTE_CHANGED")
    if data.decode("utf-8") != markdown:
        raise Problem("NOTE_CONFLICT")
    target = root / note_rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return True


def _append_refs(refs_path, old, extra):
    current = tuple(old)
    for ref in extra:
        cli.record_video_ref(refs_path, current, ref)
        current = (*current, ref)
    loaded, warnings = load_refs(refs_path)
    if warnings or loaded != current:
        raise Problem("REF_CONFLICT")
    return loaded


def _plan_route(prefix, item, markdown):
    """Assemble the approval display route and redact it as a whole.

    The vault copy in the proposal keeps the original markdown URL;
    only this display text passes through ``query.redact`` so signed
    query parameters and credentials never reach the approver view.
    """

    return query.redact(f"{prefix}\n{item['title']} {item['url']}\n{markdown}")


def _ordered_changes(before, raw, *, slug, note_rel, refs_rel):
    """Filter unchanged files and order a plan's writes canonically.

    A newly added web body comes before the references to it, topic
    scaffold files precede those references, derived pages follow the
    source and its references, and the generated catalog JSON is last
    whenever it changed.  Files whose bytes still match the snapshot
    are omitted.
    """

    def rank(rel):
        if rel == note_rel:
            return 0
        if rel == refs_rel:
            return 2
        if rel == CATALOG:
            return 99
        if rel.startswith("topics/_generated/"):
            if rel == f"topics/_generated/{slug}.md":
                return 3
            if rel == CATALOG_MD:
                return 4
            if rel == MANIFEST:
                return 5
            return 6
        return 1

    changed = {
        rel: data for rel, data in raw.items() if before.get(rel) != digest(data)
    }
    return dict(sorted(changed.items(), key=lambda pair: rank(pair[0])))


def _finish_plan(
    before, raw, *, slug, note_rel, refs_rel, result, choices, similar, route
):
    """Build the shared plan shape with one key ordering everywhere."""

    changes = _ordered_changes(
        before, raw, slug=slug, note_rel=note_rel, refs_rel=refs_rel
    )
    return {
        "before": before,
        "choices": choices,
        "similar": similar,
        "route": route,
        "files": list(changes),
        "proposal": {"result": result, "files": encode_changes(changes, {})},
    }


def _check_built(root, slug, note_rel):
    generated = f"topics/_generated/{slug}.md"
    page_path = root / generated
    if not page_path.is_file():
        raise Problem("INDEX_INCOMPLETE")
    if Path(note_rel).name not in page_path.read_text(encoding="utf-8"):
        raise Problem("INDEX_INCOMPLETE")
    return generated


def _validate_data(data):
    if not isinstance(data, dict):
        raise Problem("INVALID_REQUEST")
    if data.keys() - {"web_note", "topic", "new_topic"}:
        raise Problem("INVALID_REQUEST")
    if "web_note" not in data:
        raise Problem("INVALID_REQUEST")
    has_topic = "topic" in data
    has_new = "new_topic" in data
    if has_topic == has_new:
        raise Problem("INVALID_REQUEST")
    slug = None
    spec = None
    if has_topic:
        slug = data["topic"]
        if not clean(slug, 128) or not SLUG_PATTERN.fullmatch(slug):
            raise Problem("INVALID_TOPIC")
    else:
        spec = creation.specification(data["new_topic"])
        slug = spec["slug"]
    item = _validate_web_payload(data["web_note"])
    return slug, spec, item


def stage_web(drive, root, data):
    """Plan a web-note write in a disposable Drive checkout.

    Args:
        drive: A ``storage.drive.Drive`` pinned to one library.
        root: An empty private staging directory created by the caller.
        data: ``{"web_note": <raw schema_version=1 payload>}`` plus exactly
            one of ``topic`` (existing slug) or ``new_topic``.

    Returns:
        The plan shape used by the existing publish chain (``before``,
        ``choices``, ``similar``, ``route``, ``files`` and ``proposal`` with
        base64 ``files``), or ``None`` when the change is already present.
        The source vault is never modified.

    Raises:
        Problem: For invalid or exclusive input, title-only or
            credential-bearing evidence, unknown topics, same-source
            content conflicts and inconsistent generated indexes.
    """

    if not isinstance(drive, Drive):
        raise Problem("INVALID_REQUEST")
    root = Path(root)
    if not root.is_dir() or any(root.iterdir()):
        raise Problem("INVALID_STAGING")
    slug, spec, item = _validate_data(data)
    note_rel = f"sources/web/{item['source_id']}.md"
    markdown = item["markdown"]
    generated = f"topics/_generated/{slug}.md"

    try:
        before, rows = drive.checkout(root)
        items = notes.catalog(root, rows)

        if spec is None:
            entry = next((e for e in items if e.mapping.slug == slug), None)
            row = next((r for r in rows if r["slug"] == slug), None)
            if entry is None or row is None:
                raise Problem("TOPIC_NOT_FOUND")
            if MANIFEST not in before or not (root / MANIFEST).is_file():
                raise Problem("INDEX_CONFLICT")
            baseline = cli.build(root, topic=slug)
            if not baseline["ok"] or baseline["dirty"]:
                raise Problem("INDEX_CONFLICT")
            for path in (generated, CATALOG, CATALOG_MD, MANIFEST):
                if (
                    path in before
                    and digest((root / path).read_bytes()) != before[path]
                ):
                    raise Problem("INDEX_CONFLICT")
            folder = entry.mapping.path.parent
            refs_path = folder / "refs.toml"
            old, warnings = load_refs(refs_path)
            if warnings:
                raise Problem("REF_CONFLICT")
            extra = []
            if not any(_same_link(ref, item["source_id"]) for ref in old):
                extra.append(Ref("link", item["url"], item["title"]))
            if not any(ref.kind == "file" and ref.value == note_rel for ref in old):
                extra.append(Ref("file", note_rel, item["title"] + " · 笔记"))
            note_exists = _load_existing_note(drive, root, before, note_rel, markdown)
            if not extra and note_exists:
                _check_built(root, slug, note_rel)
                return None
            raw_changes = {}
            if extra:
                _append_refs(refs_path, old, extra)
                raw_changes[refs_path.relative_to(root).as_posix()] = (
                    refs_path.read_bytes()
                )
            if not note_exists:
                target = root / note_rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(markdown.encode())
                raw_changes[note_rel] = markdown.encode()
            built = cli.build(root, topic=slug)
            if not built["ok"] or built["dirty"]:
                raise Problem("INDEX_CONFLICT")
            _check_built(root, slug, note_rel)
            for rel in (generated, CATALOG, CATALOG_MD, MANIFEST):
                raw_changes[rel] = (root / rel).read_bytes()
            result = {"topic": slug, "index": generated, "note": note_rel}
            return _finish_plan(
                before,
                raw_changes,
                slug=slug,
                note_rel=note_rel,
                refs_rel=refs_path.relative_to(root).as_posix(),
                result=result,
                choices=[row],
                similar=[],
                route=_plan_route("", item, markdown),
            )

        # New topic: reuse creation.stage for the topic creation
        # validation, scaffold, catalog checks and write ordering, then
        # register the web note on the topic it just created in staging.
        note_exists = _load_existing_note(drive, root, before, note_rel, markdown)
        result, changes, similar = creation.stage(root, drive, rows, before, spec)
        refs_path = root / spec["path"] / "refs.toml"
        old, warnings = load_refs(refs_path)
        if warnings:
            raise Problem("REF_CONFLICT")
        extra = [
            Ref("link", item["url"], item["title"]),
            Ref("file", note_rel, item["title"] + " · 笔记"),
        ]
        extra = [ref for ref in extra if ref not in old]
        if extra:
            _append_refs(refs_path, old, extra)
            changes[refs_path.relative_to(root).as_posix()] = refs_path.read_bytes()
        if not note_exists:
            target = root / note_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(markdown.encode())
            changes[note_rel] = markdown.encode()
        built = cli.build(root, topic=slug)
        if not built["ok"] or built["dirty"]:
            raise Problem("INDEX_CONFLICT")
        _check_built(root, slug, note_rel)
        for rel in (generated, CATALOG_MD, MANIFEST, CATALOG):
            changes[rel] = (root / rel).read_bytes()
        if len(changes[CATALOG]) > 2 * 1024 * 1024:
            raise Problem("CATALOG_TOO_LARGE")
        result = {**result, "note": note_rel}
        route_text = (root / spec["path"] / "index.md").read_text(encoding="utf-8")
        return _finish_plan(
            before,
            changes,
            slug=slug,
            note_rel=note_rel,
            refs_rel=refs_path.relative_to(root).as_posix(),
            result=result,
            choices=[spec],
            similar=similar,
            route=_plan_route(route_text, item, markdown),
        )
    except TopicsError as exc:
        raise _problem_from_topics(exc) from None
