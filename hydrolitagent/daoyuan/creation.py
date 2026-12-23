"""Plan a new PC topic (and optionally a video) entirely in private staging."""

import hashlib
import json
import re
import unicodedata

from hydrolitagent.topics import cli, search
from hydrolitagent.topics.config import SLUG_PATTERN
from hydrolitagent.topics.publish import read_manifest
from scripts.hermes_video_preflight import Problem, clean, entries

from . import notes, query
from .drive import CATALOG, MANIFEST, digest

CATALOG_MD = "topics/_generated/_topics.md"


def normalize(title):
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def specification(raw):
    if not isinstance(raw, dict) or raw.keys() - {"title", "slug", "goal", "steps"}:
        raise Problem("INVALID_TOPIC")
    title, goal, steps = raw.get("title"), raw.get("goal"), raw.get("steps")
    if not (
        clean(title, 240)
        and clean(goal, 600)
        and isinstance(steps, list)
        and 1 <= len(steps) <= 20
        and all(clean(step, 400) for step in steps)
    ):
        raise Problem("INVALID_TOPIC")
    title = notes.plain(" ".join(title.split()))
    slug = raw.get("slug")
    if "slug" not in raw:
        # The skill normally supplies a short English name for Chinese titles.
        slug = "-".join(re.findall("[a-z0-9]+", normalize(title)))[:70].rstrip("-")
        if not slug:
            slug = "topic-" + hashlib.sha256(title.encode()).hexdigest()[:10]
    if not clean(slug, 80) or not SLUG_PATTERN.fullmatch(slug):
        raise Problem("INVALID_TOPIC")
    return dict(
        slug=slug,
        title=title,
        goal=notes.plain(goal),
        steps=[notes.plain(s) for s in steps],
        path=f"topics/{slug}",
    )


def stage(root, drive, rows, before, spec, video=None, note=None):
    items = notes.catalog(root, rows)
    slug, title = spec["slug"], spec["title"]
    generated = f"topics/_generated/{slug}.md"
    if any(
        t.mapping.slug == slug or normalize(t.mapping.title) == normalize(title)
        for t in items
    ):
        raise Problem("TOPIC_EXISTS")
    if len(items) >= 100:
        raise Problem("TOO_MANY_TOPICS")
    drive.require_new_folder(slug)
    if (
        generated.casefold() in {k.casefold() for k in before}
        or (root / spec["path"]).exists()
    ):
        raise Problem("TOPIC_EXISTS")
    recorded = read_manifest(root / MANIFEST)
    for name in (CATALOG, CATALOG_MD):
        if (
            name not in before
            or recorded.get(name.split("/")[-1])
            != hashlib.sha256((root / name).read_bytes()).hexdigest()
        ):
            raise Problem("INDEX_CONFLICT")
    similar = query.redact(
        search.rank(items, title, limit=3, format_match=query.redact)
    )
    report = cli.create_topic(
        root, slug, title, goal=spec["goal"], steps=tuple(spec["steps"])
    )
    if not report["ok"] or report["kept"]:
        raise Problem("INDEX_CONFLICT")
    created = entries(json.loads((root / CATALOG).read_bytes()))
    if len(created) != len(rows) + 1:
        raise Problem("INDEX_INCOMPLETE")
    notes.catalog(root, created)
    result = dict(topic=slug, index=generated)
    changes = {}
    if video:
        # Use the existing video pipeline against the newly built local baseline.
        staged = before.copy()
        for name in (generated, CATALOG, CATALOG_MD, MANIFEST):
            staged[name] = digest((root / name).read_bytes())
        result, changes = notes.stage(root, created, staged, video, note, slug)
    result["created_topic"] = spec["path"]
    # Publish the JSON catalog last. The journal tracks this directory even
    # when the old catalog is still active during recovery.
    paths = [
        spec["path"] + "/" + name for name in ("index.md", "refs.toml", "mapping.toml")
    ]
    paths.extend([generated, CATALOG_MD, MANIFEST, CATALOG])
    for name in paths:
        changes.pop(name, None)
        changes[name] = (root / name).read_bytes()
    if len(changes[CATALOG]) > 2 * 1024 * 1024:
        raise Problem("CATALOG_TOO_LARGE")
    return result, changes, similar
