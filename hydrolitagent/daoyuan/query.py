"""Read live topic sources with the same PC list, show and ranking code."""

import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from hydrolitagent.topics import cli, config, scan, search
from scripts.hermes_video_preflight import Problem, clean

from .drive import checked, topic_folder

PARAMS = {
    "list": {"offset", "limit"},
    "show": {"slug", "offset", "limit"},
    "route": {"slug", "offset"},
    "search": {"query", "limit"},
    "recent": {"offset", "limit"},
}
REGISTRY = "topics/_registry.toml"


def page(rows, offset, limit):
    end = offset + limit
    return dict(total=len(rows), next=end if end < len(rows) else None), rows[
        offset:end
    ]


def recent(drive, offset, limit):
    # Only lsjson uses created dates. Never reinterpret times on a transfer.
    listing = json.loads(
        drive.call(
            "lsjson",
            "--drive-use-created-date",
            "-R",
            "--files-only",
            "--include",
            "/sources/videos/*.md",
            drive.remote,
        )
    )
    seen = set()
    videos = []
    for item in listing:
        path = checked(item["Path"])
        if Path(path).parent.as_posix() != "sources/videos" or not path.endswith(".md"):
            raise Problem("UNSAFE_PATH")
        if path.casefold() in seen:
            raise Problem("AMBIGUOUS_DRIVE_FILE")
        seen.add(path.casefold())
        created = datetime.fromisoformat(item["ModTime"])
        if created.tzinfo is None:
            raise Problem("INVALID_METADATA")
        videos.append(
            dict(
                title=Path(path).stem,
                path=path,
                created=created.astimezone(timezone.utc).isoformat(
                    timespec="microseconds"
                ),
            )
        )
    videos.sort(key=lambda v: (v["created"], v["path"]), reverse=True)
    info, items = page(videos, offset, limit)
    return dict(**info, videos=items, time_basis="drive_created")


def checkout(drive, root, op, slug):
    """List and route need no attachments, source notes, logs or video media."""
    files = drive.list_files(
        ["/" + REGISTRY, "/topics/*/mapping.toml", "/topics/*/index.md"]
    )
    drive.retrieve(root, files, {REGISTRY})
    registered, _ = config.load_registry(root / "topics", root, include_missing=True)
    folders = {
        name.split("/")[1]: "/".join(name.split("/")[:2])
        for name in files
        if name != REGISTRY and not name.split("/")[1].startswith("_")
    }
    for entry in registered:
        if entry.slug in folders:
            raise Problem("TOPIC_DUPLICATE_SLUG")
        folders[entry.slug] = topic_folder(entry.path_text)
    if len(folders) > 100:
        raise Problem("TOO_MANY_TOPICS")
    patterns = [f"/{topic_folder(t.path_text)}/mapping.toml" for t in registered]
    if op == "search":
        patterns.extend(
            f"/{topic_folder(folder)}/{name}"
            for folder in folders.values()
            for name in ("index.md", "refs.toml")
        )
    elif slug in folders:
        folder = topic_folder(folders[slug])
        patterns.append(f"/{folder}/index.md")
        if op == "show":
            patterns.append(f"/{folder}/refs.toml")
            # Native Drive documents have no MD5. No material content is read.
            files.update(drive.list_files([f"/{folder}/materials/**"], names_only=True))
    if patterns:
        files.update(drive.list_files(patterns))
    wanted = {folder + "/mapping.toml" for folder in folders.values()}
    selected = (
        folders.values()
        if op == "search"
        else [folders[slug]]
        if slug in folders
        else []
    )
    for folder in selected:
        wanted.add(folder + "/index.md")
        if op != "route":
            wanted.add(folder + "/refs.toml")
    drive.retrieve(root, files, wanted)
    # Preserve index presence for PC list diagnostics without reading routes.
    for path in files.keys() - wanted:
        if path.endswith("/index.md") and "/materials/" not in path:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).touch()
    return files


def location(row):
    return {k: row[k] for k in ("slug", "title", "path_rel", "registered")}


def public_url(match):
    try:
        raw = match[0]
        # Parentheses can be part of a URL as well as Markdown delimiters.
        extra = max(0, raw.count(")") - raw.count("("))
        trim = min(extra, len(raw) - len(raw.rstrip(")")))
        url = urlsplit(raw[: len(raw) - trim])
        if not url.hostname:
            raise ValueError
        _ = url.port  # Validate the authority before returning it.
        public = url._replace(
            netloc=url.netloc.rsplit("@", 1)[-1], query="", fragment=""
        ).geturl()
        return public + ")" * trim
    except ValueError:
        return "[链接]"


def redact(value):
    """Remove URL credentials and signed parameters after PC ranking."""
    if isinstance(value, str):
        # Adjacent Markdown links often have no whitespace between them.
        return re.sub(
            r'https?://(?:(?!https?://|\)[、，,]*\[)[^\s<>"])+',
            public_url,
            value,
            flags=re.I,
        )
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    return value


def query(root, files, op, args, offset, limit):
    if op == "search":
        return dict(
            candidates=search.rank(
                search.catalog(root), args["query"], limit, format_match=redact
            )
        )
    if op == "list":
        result = cli.list_topics(root)
        if not result["ok"]:
            raise Problem("INVALID_TOPIC_CONFIG")
        info, rows = page(result["topics"], offset, limit)
        return dict(**info, topics=[location(t) for t in rows])
    result = cli.show_topic(root, args["slug"])
    if not result["ok"]:
        raise Problem(result.get("error", "INVALID_TOPIC_CONFIG"))
    data = location(result)
    folder = root / data["path_rel"]
    if op == "route":
        if not result["index_exists"]:
            raise Problem("TOPIC_INDEX_MISSING")
        text = (folder / "index.md").read_text(encoding="utf-8-sig")
        info, body = page(redact(text), offset, 4000)
        return dict(**data, **info, markdown=body)
    prefix = data["path_rel"] + "/materials/"
    for name in files:
        if name.startswith(prefix):
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
    materials = scan.scan_materials(folder)
    refs, _ = config.load_refs(folder / config.REFS_FILENAME)
    mapping = config.load_mapping(
        folder / config.MAPPING_FILENAME,
        enforce_dir_name=False,
        expected_slug=data["slug"],
    )
    videos = list(
        dict.fromkeys(
            [
                *mapping.videos,
                *(v for sub in mapping.subtopics for v in sub.videos),
                *(r.value for r in refs if r.kind == "video"),
            ]
        )
    )
    assets = [
        ("refs", dict(kind=r.kind, title=r.title, value=r.value, sub=r.sub))
        for r in refs
    ] + [("materials", m.rel) for m in materials]
    info, items = page(assets, offset, limit)
    return dict(
        **data,
        **info,
        subtopics=result["subtopics"],
        themes=result["themes"],
        videos=videos,
        route_available=result["index_exists"],
        refs=[v for k, v in items if k == "refs"],
        materials=[v for k, v in items if k == "materials"],
    )


def run(drive, op, args):
    if op not in PARAMS or not isinstance(args, dict) or args.keys() - PARAMS[op]:
        raise Problem("INVALID_REQUEST")
    slug = args.get("slug")
    if op in ("show", "route") and (
        not clean(slug, 128) or not config.SLUG_PATTERN.fullmatch(slug)
    ):
        raise Problem("INVALID_SLUG")
    if op == "search" and not clean(args.get("query"), 512):
        raise Problem("INVALID_QUERY")
    limit = args.get("limit", 3 if op == "search" else 20)
    offset = args.get("offset", 0)
    if (
        type(limit) is not int
        or not 1 <= limit <= 50
        or type(offset) is not int
        or offset < 0
    ):
        raise Problem("INVALID_REQUEST")
    if op == "recent":
        return recent(drive, offset, limit)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "vault"
        root.mkdir()
        files = checkout(drive, root, op, slug)
        return redact(query(root, files, op, args, offset, limit))
