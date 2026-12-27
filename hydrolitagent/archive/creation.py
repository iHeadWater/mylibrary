"""Plan a new PC topic (and optionally a video) entirely in private staging."""

import hashlib
import json
import re
import unicodedata
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.drive import (
    CATALOG,
    MANIFEST,
    MIB,
    digest,
    topic_folder,
)
from hydrolitagent.storage.validation import entries
from hydrolitagent.topics import cli, search
from hydrolitagent.topics.config import SLUG_PATTERN, TopicMapping
from hydrolitagent.topics.publish import read_manifest

from . import notes, query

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


def check_topic(root, items, before, spec):
    slug, title = spec["slug"], spec["title"]
    generated = f"topics/_generated/{slug}.md"
    if any(
        t.mapping.slug == slug or normalize(t.mapping.title) == normalize(title)
        for t in items
    ):
        raise Problem("TOPIC_EXISTS")
    if len(items) >= 100:
        raise Problem("TOO_MANY_TOPICS")
    if (
        generated.casefold() in {k.casefold() for k in before}
        or (root / spec["path"]).exists()
    ):
        raise Problem("TOPIC_EXISTS")
    return query.redact(search.rank(items, title, limit=3, format_match=query.redact))


def catalog_preview(root, drive, spec):
    """No vault scan or source-note checkout until the user chooses to save."""
    files = drive.list_files(["/topics/_generated/*", "/topics/_registry.toml"])
    if not {CATALOG, MANIFEST, CATALOG_MD} <= files.keys():
        raise Problem("INDEX_CONFLICT")
    drive.retrieve(root, files, {CATALOG, MANIFEST})
    catalog = (root / CATALOG).read_bytes()
    if (
        len(catalog) > 2 * MIB
        or read_manifest(root / MANIFEST).get("_topics.json")
        != hashlib.sha256(catalog).hexdigest()
    ):
        raise Problem("INDEX_CONFLICT")
    rows = entries(json.loads(catalog))
    if len(rows) >= 100:
        raise Problem("TOO_MANY_TOPICS")
    # Rank only validated catalog fields. Full PC metadata is checked at commit.
    items = []
    for row in rows:
        mapping = TopicMapping(
            slug=row["slug"],
            title=row["title"],
            themes=(),
            videos=(),
            subtopics=(),
            path=Path(topic_folder(row["path"])) / "mapping.toml",
            warnings=(),
        )
        items.append(search.Entry(mapping, (), ()))
    drive.require_new_folder(spec["slug"])
    similar = check_topic(root, items, files, spec)
    cli.create_topic(
        root,
        spec["slug"],
        spec["title"],
        goal=spec["goal"],
        steps=tuple(spec["steps"]),
        no_build=True,
    )
    route = (root / spec["path"] / "index.md").read_bytes()
    return files, similar, route, [row["path"] for row in rows]


def stage(
    root, drive, rows, before, spec, video=None, note=None, additional_topics=()
):
    drive.require_new_folder(spec["slug"])
    items = notes.catalog(root, rows)
    if not isinstance(additional_topics, (list, tuple)):
        raise Problem("INVALID_REQUEST")
    additional = tuple(additional_topics)
    if additional and not video:
        raise Problem("INVALID_REQUEST")
    if additional:
        extras = notes.additional_entries(items, spec["slug"], additional)
        notes.preflight(root, before, extras)
    slug, title = spec["slug"], spec["title"]
    generated = f"topics/_generated/{slug}.md"
    similar = check_topic(root, items, before, spec)
    recorded = read_manifest(root / MANIFEST)
    for name in (CATALOG, CATALOG_MD):
        if (
            name not in before
            or recorded.get(name.split("/")[-1])
            != hashlib.sha256((root / name).read_bytes()).hexdigest()
        ):
            raise Problem("INDEX_CONFLICT")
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
        result, changes = notes.stage(
            root,
            created,
            staged,
            video,
            note,
            slug,
            additional=additional,
        )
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


def publish_batches(drive, folder, result, expected, changes, inventory):
    """Only standalone topic creation has a fixed seven-file write set.

    Read back each batch into a fresh folder. In that same transfer, check
    the old hashes of the next batch before allowing any replacement.
    """
    slug = result["topic"]
    if not SLUG_PATTERN.fullmatch(slug) or result["created_topic"] != f"topics/{slug}":
        raise Problem("INVALID_TOPIC")
    new = {
        f"topics/{slug}/{name}" for name in ("index.md", "mapping.toml", "refs.toml")
    }
    new.add(f"topics/_generated/{slug}.md")
    pages = {CATALOG_MD, MANIFEST}
    if (
        changes.keys() != new | pages | {CATALOG}
        or not (pages | {CATALOG}) <= expected.keys()
    ):
        raise Problem("INVALID_WRITE_SET")
    for i, (batch, guard) in enumerate(
        ((new, pages), (pages, {CATALOG}), ({CATALOG}, set()))
    ):
        todo = {
            n: changes[n]
            for n in sorted(batch)
            if expected.get(n) != digest(changes[n])
        }
        if todo:
            if i > 0 and inventory() != expected:
                raise Problem("REMOTE_CHANGED")
            drive.upload_batch(folder / f"send-{i}", todo, create_only=i == 0)
            expected.update({name: digest(data) for name, data in todo.items()})
        check = folder / f"verify-{i}"
        check.mkdir()
        drive.retrieve(check, expected, batch | guard)
        if any((check / name).read_bytes() != changes[name] for name in batch):
            raise Problem("VERIFY_FAILED")
