"""Read live topic sources with the same PC list, show and ranking code."""

import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.drive import topic_folder
from hydrolitagent.topics import cli, config, scan, search

PARAMS = {
    "list": {"offset", "limit"},
    "show": {"slug", "offset", "limit"},
    "route": {"slug", "offset"},
    "search": {"query", "limit"},
}
REGISTRY = "topics/_registry.toml"
PREVIEW_PAGE = 5500


class _RedactedText(str):
    """A page sliced from an already fully redacted document."""


def page(rows, offset, limit):
    end = offset + limit
    return dict(total=len(rows), next=end if end < len(rows) else None), rows[
        offset:end
    ]


def checkout(reader, root, op, slug):
    """List and route need no attachments, source notes, logs or video media."""
    files = reader.list_files(
        ["/" + REGISTRY, "/topics/*/mapping.toml", "/topics/*/index.md"]
    )
    reader.retrieve(root, files, {REGISTRY})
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
            files.update(reader.list_files([f"/{folder}/materials/**"], names_only=True))
    if patterns:
        files.update(reader.list_files(patterns))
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
    reader.retrieve(root, files, wanted)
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


_FRONTMATTER = re.compile(
    r"\A(?P<bom>\ufeff?)(?P<open>---[ \t]*\r?\n)"
    r"(?P<body>.*?)(?P<close>\r?\n---[ \t]*(?=\r?\n|\Z))",
    re.S,
)
_FRONTMATTER_LINE = re.compile(
    r"^(?P<head>[ \t]*[A-Za-z0-9_.-]+[ \t]*:[ \t]*)"
    r"(?P<value>[^\r\n]*)(?P<eol>\r?\n|\Z)",
    re.M,
)
_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_LOCAL_FILE = "[本机文件]"


def _absolute_frontmatter_value(value):
    text = value.strip()
    if not text:
        return False
    if text.startswith(("/", "\\", "~/", "~\\")):
        return True
    if _DRIVE_PATH.match(text):
        return True
    return text.lower().startswith("file://")


def _redact_frontmatter_paths(text):
    """Hide absolute local source paths in documented frontmatter fields."""

    match = _FRONTMATTER.match(text)
    if not match:
        return text

    def replace_line(line):
        raw = line.group("value")
        right = raw[len(raw.rstrip(" \t")) :]
        content = raw[: len(raw) - len(right)] if right else raw
        if not content:
            return line.group(0)
        if content[:1] in ("'", '"'):
            quote = content[0]
            end = content.find(quote, 1)
            inner = content[1:] if end == -1 else content[1:end]
            rest = "" if end == -1 else content[end + 1 :]
            if _absolute_frontmatter_value(inner):
                content = quote + _LOCAL_FILE + quote + rest
        elif _absolute_frontmatter_value(content):
            content = _LOCAL_FILE
        return line.group("head") + content + right + line.group("eol")

    body = _FRONTMATTER_LINE.sub(replace_line, match.group("body"))
    if body == match.group("body"):
        return text
    return (
        match.group("bom")
        + match.group("open")
        + body
        + match.group("close")
        + text[match.end() :]
    )


def redact(value):
    """Remove URL credentials and signed parameters after PC ranking."""
    if isinstance(value, _RedactedText):
        return str(value)
    if isinstance(value, str):
        value = _redact_frontmatter_paths(value)
        # Desktop-only playback links can contain private account and folder names.
        value = re.sub(r'file:///[^\s<>"]+', "[本机文件]", value, flags=re.I)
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


def redacted_preview(text, offset=0, limit=PREVIEW_PAGE):
    """Redact the full document once, then slice one preview page."""
    redacted = redact(text)
    if type(offset) is not int or not 0 <= offset < len(redacted):
        raise Problem("INVALID_OFFSET")
    end = offset + limit
    page = _RedactedText(redacted[offset:end])
    return page, end if end < len(redacted) else None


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
    result = cli.show_topic(
        root, args["slug"], include_videos=(op == "show")
    )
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
        videos=list(result.get("videos", ())),
        route_available=result["index_exists"],
        refs=[v for k, v in items if k == "refs"],
        materials=[v for k, v in items if k == "materials"],
    )


def run(reader, op, args):
    """Run one supported read-only operation against a pinned library reader."""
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
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "vault"
        root.mkdir()
        files = checkout(reader, root, op, slug)
        return redact(query(root, files, op, args, offset, limit))
