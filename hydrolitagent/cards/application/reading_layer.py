"""A generated, human-readable layer over the product root.

The machine trees (``zotero/``, ``themes/``, ``evidence-packs/``) are
hash-chained: their bytes are recorded in ``_registry.json`` and rewritten only
by the pipeline that owns them. This module therefore never edits them. It reads
them and writes a separate layer that an Obsidian vault can navigate:

* ``<root>/HOME.md`` -- the entry page;
* ``<root>/cards/INDEX.md`` -- one row per parent item;
* ``<root>/cards/<parent_key>/card.md`` + ``figures/`` -- the reading edition;
* ``<root>/reading/themes/<theme_id>.md`` -- the current theme text with links
  recomputed for the moved layout.

Everything is deterministic: inputs are sorted, no timestamp is generated, and
files whose bytes already match are left untouched. Relative links are checked
after writing; a broken link makes the report fail instead of silently shipping.

This is orchestration only. It reads JSON and text from disk, so it depends on
neither adapters nor a model provider.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from hydrolitagent.cards.application.markdown_safety import escape_html_like
from hydrolitagent.cards.application.reading_citations import (
    EvidenceLabel as _EvidenceLabel,
    humanize_evidence,
    labels_for_entries,
    labels_for_theme,
)
from hydrolitagent.cards.application.reading_links import file_link as _file_link
from hydrolitagent.cards.application.reading_links import relative_path
from hydrolitagent.cards.card_validation import fingerprint
from hydrolitagent.cards.brief import (
    BRIEFS_DIRNAME,
    BRIEF_CARD_FILENAME,
    BRIEF_FILENAME,
)
from hydrolitagent.cards.domain.paper import MANIFEST_FILENAME
from hydrolitagent.cards.publication import atomic_bytes, atomic_text, text_hash

SCHEMA_VERSION = 1
OPERATION = "cards_index"

HOME_FILENAME = "HOME.md"
CARDS_DIRNAME = "cards"
INDEX_FILENAME = "INDEX.md"
READING_DIRNAME = "reading"
THEMES_DIRNAME = "themes"
LAYER_MANIFEST_FILENAME = ".reading-layer.json"
EVIDENCE_DIRNAME = "evidence-packs"
DRAFT_READINGS_DIRNAME = "draft-readings"
FIGURE_DIRNAME = "figures"

VALIDATION_PASS = "PASS"
VALIDATION_FAIL = "FAIL"
VALIDATION_MISSING = "未校验"
BANNER_MARKER = "待校验主体卡草稿"
THEME_BODY_MARKER = "\n---\n程序维护的来源引用"

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"})
_LINK_RE = re.compile(r"\]\((?:<([^>]+)>|([^)\s]+))\)")
_COMMENT_RE = re.compile(r"^<!--.*?-->\s*", re.DOTALL)

# Figure/table numbers come from two places: a caption starts with its label
# ("Figure 6. ...", "图 6：..."), while the body cites it in passing
# ("（Figure 6）", "Table 1", "Figure 6a"). Both use the same label vocabulary.
_TABLE_LABEL_RE = re.compile(r"^\s*(?:Table|表)\s*(\d+)", re.IGNORECASE)
_FIGURE_LABEL_RE = re.compile(r"^\s*(?:Figure|Fig\.?|图)\s*(\d+)", re.IGNORECASE)
_CAPTION_PREFIX_RE = re.compile(
    r"^\s*(?:Figure|Fig\.?|图|Table|表)\s*\d+[A-Za-z]?\s*[.．:：|｜–—-]?\s*",
    re.IGNORECASE,
)
_MENTION_FIGURE_RE = re.compile(r"(?:Figure|Fig\.?|图)\s*(\d+)", re.IGNORECASE)
_MENTION_TABLE_RE = re.compile(r"(?:Table|表)\s*(\d+)", re.IGNORECASE)
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")
# A table rendered as an image: ``page-018-table-1.png`` is table 1. The
# ``fig-N`` counter in figure filenames is per page ("the Nth crop on that
# page"), not a figure number, so it must not be read as one.
_TABLE_IMAGE_STEM_RE = re.compile(r"^page-\d+-table-(\d+)$", re.IGNORECASE)

CaptionKey = tuple[str, int]  # ("figure" | "table", number)


@dataclass(frozen=True)
class InlineFigure:
    """A figure file and the caption that tells the reader what it shows.

    ``path`` is relative to the card page (``figures/page-016-fig-1.png``);
    ``caption`` may be ``None`` when the conversion cache recorded no caption,
    in which case the figure can only go to the appendix.
    """

    path: str
    caption: str | None = None


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _timestamp(value: Any) -> datetime:
    """Parse an ISO timestamp; unreadable values sort first, never raise."""

    if not isinstance(value, str):
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_yaml_scalar(item) for item in value) + "]"
    # A JSON double-quoted string is a valid YAML double-quoted scalar and
    # escapes quotes, backslashes and control characters for us.
    return json.dumps(str(value), ensure_ascii=False)


def _md_text(value: Any) -> str:
    text = " ".join(str(value if value is not None else "").split())
    for character in ("\\", "|", "[", "]"):
        text = text.replace(character, "\\" + character)
    return text


def _safe_http_url(value: Any) -> str | None:
    """Only explicit http(s) URLs may become clickable links in generated pages."""

    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(ch.isspace() or ord(ch) < 32 or ch in "<>\"'`" for ch in text):
        return None
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return text


def _link_text(value: Any) -> str:
    """Escape a label for Markdown link text (including HTML tags with attributes)."""

    return html.escape(_md_text(value), quote=True)


_DOI_PATTERN = re.compile(r"^10\.\d+/\S+$")


def _safe_doi(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not _DOI_PATTERN.fullmatch(text):
        return None
    if any(ch.isspace() or ord(ch) < 32 or ch in "<>\"'`" for ch in text):
        return None
    return text


def _path_unsafe_output(root: Path, path: Path) -> bool:
    """Refuse generated writes through a link/junction or outside ``root``."""

    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in relative.parts:
        current = current / part
        try:
            if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
                return True
        except OSError:
            return True
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return True
    return False


_relative = relative_path


def _strip_banner(text: str) -> str:
    text = text.lstrip("﻿")
    if not text.startswith(">"):
        return text
    first, _, rest = text.partition("\n")
    if BANNER_MARKER not in first:
        return text
    return rest.lstrip("\n")


def _strip_leading_comments(text: str) -> str:
    previous = None
    while previous != text:
        previous = text
        text = _COMMENT_RE.sub("", text, count=1)
    return text.lstrip("\n")


def _status_of(latest: dict[str, Any] | None) -> str:
    if latest is None:
        return VALIDATION_MISSING
    status = latest.get("status")
    return status if isinstance(status, str) and status.strip() else VALIDATION_MISSING


def _bool_text(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "未知"


def _year_of(item: dict[str, Any]) -> int | None:
    date = item.get("date")
    if not isinstance(date, str):
        return None
    match = re.match(r"\s*(\d{4})", date)
    return int(match.group(1)) if match else None


# Zero-width and bidi isolates that Zotero wraps around creator names.
# Zero-width and bidi isolates (U+200B-U+200F, U+2066-U+2069, U+FEFF)
# that Zotero wraps around creator names.
_FORMAT_CHARS_RE = re.compile(
    "[" + chr(0x200B) + "-" + chr(0x200F)
    + chr(0x2066) + "-" + chr(0x2069) + chr(0xFEFF) + "]"
)


def _authors_of(item: dict[str, Any]) -> str | None:
    creators = item.get("creators")
    text = None
    if isinstance(creators, list):
        text = "；".join(str(value) for value in creators if str(value).strip()) or None
    elif isinstance(creators, str) and creators.strip():
        text = creators
    # Zotero's creatorSummary carries bidi isolates (⁨Eddin⁩); they show up as
    # stray boxes in every renderer and mean nothing to a reader. A name that is
    # *only* isolates has no text left, so treat it as absent.
    cleaned = _FORMAT_CHARS_RE.sub("", text) if text else ""
    return cleaned or None


def _write_text(path: Path, text: str, *, root: Path,
                written: list[str], unchanged: list[str]) -> None:
    data = (text if text.endswith("\n") else text + "\n").encode("utf-8")
    relative = path.relative_to(root).as_posix()
    if path.is_file() and path.read_bytes() == data:
        unchanged.append(relative)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, data.decode("utf-8"))
    written.append(relative)


def _read_layer_manifest(root: Path) -> list[str]:
    """Files the previous build owns; an unreadable manifest owns nothing."""

    try:
        payload = json.loads((root / LAYER_MANIFEST_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, list):
        return []
    return [item for item in files if isinstance(item, str)]


def _owned_layer_path(root: Path, relative: str) -> Path | None:
    """Resolve a manifest entry, refusing anything outside the layer's trees."""

    parts = Path(relative).parts
    if relative == HOME_FILENAME:
        owned = True
    elif parts and parts[0] == CARDS_DIRNAME:
        owned = True
    elif len(parts) >= 3 and parts[0] == READING_DIRNAME and parts[1] == THEMES_DIRNAME:
        owned = True
    else:
        owned = False
    if not owned:
        return None
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None
    return candidate


def _write_layer_manifest(root: Path, files: set[str], *,
                          written: list[str], unchanged: list[str]) -> None:
    payload = {"schema_version": 1, "files": sorted(files)}
    _write_text(
        root / LAYER_MANIFEST_FILENAME,
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        root=root, written=written, unchanged=unchanged,
    )


def _delete_stale(previous: list[str], current: set[str], root: Path,
                  deleted: list[str]) -> None:
    """Remove pages this layer wrote before and no longer generates.

    Only paths recorded in the previous manifest are candidates, so files the
    user placed under ``cards/`` or ``reading/`` are never touched.
    """

    for relative in sorted(set(previous) - current):
        path = _owned_layer_path(root, relative)
        if path is None or not path.is_file():
            continue
        try:
            path.unlink()
        except OSError:
            continue
        deleted.append(relative)
    cards = root / CARDS_DIRNAME
    if not cards.is_dir():
        return
    for child in sorted(cards.iterdir(), reverse=True):
        if not child.is_dir():
            continue
        figures = child / FIGURE_DIRNAME
        if figures.is_dir() and not any(figures.iterdir()):
            figures.rmdir()
        try:
            child.rmdir()
        except OSError:
            pass


# --------------------------------------------------------------------------------------
# Inline figures
# --------------------------------------------------------------------------------------


def _caption_key(caption: str | None) -> CaptionKey | None:
    """``(kind, number)`` parsed from a caption's label, or ``None``."""

    if not isinstance(caption, str):
        return None
    text = caption.lstrip()
    match = _TABLE_LABEL_RE.match(text)
    if match:
        return ("table", int(match.group(1)))
    match = _FIGURE_LABEL_RE.match(text)
    if match:
        return ("figure", int(match.group(1)))
    return None


def _caption_text(caption: str | None) -> str:
    """The caption without its ``Figure N.`` / ``表 N：`` prefix."""

    if not isinstance(caption, str):
        return ""
    return _CAPTION_PREFIX_RE.sub("", caption, count=1).strip()


def _mentions(line: str) -> list[CaptionKey]:
    """Figure/table keys cited in ``line``, in the order they appear."""

    found = [(match.start(), ("figure", int(match.group(1))))
             for match in _MENTION_FIGURE_RE.finditer(line)]
    found += [(match.start(), ("table", int(match.group(1))))
              for match in _MENTION_TABLE_RE.finditer(line)]
    found.sort(key=lambda item: item[0])
    return [key for _, key in found]


def _paragraph_end(lines: list[str], index: int) -> int:
    """Last line index of the block that owns ``lines[index]``.

    A bullet owns only its own line (plus indented continuations) so the embed
    stays inside the list item; a prose paragraph runs to the next blank line,
    code fence or table row.
    """

    if _LIST_ITEM_RE.match(lines[index]):
        position = index + 1
        while (position < len(lines) and lines[position].strip()
               and lines[position][:1].isspace()
               and not _LIST_ITEM_RE.match(lines[position])):
            position += 1
        return position - 1
    position = index + 1
    while position < len(lines) and lines[position].strip():
        stripped = lines[position].lstrip()
        if stripped.startswith("```") or stripped.startswith("|"):
            break
        position += 1
    return position - 1


def _figure_block(figure: InlineFigure, key: CaptionKey | None, *, indent: str) -> list[str]:
    """The two Markdown lines that put one figure into the page."""

    if key is not None and key[0] == "table":
        alt, label = f"Table {key[1]}", f"表 {key[1]}"
    elif key is not None:
        alt, label = f"Figure {key[1]}", f"图 {key[1]}"
    else:
        alt, label = Path(figure.path).stem, ""
    lines = [f"{indent}![{alt}](<{figure.path}>)"]
    text = _caption_text(figure.caption)
    if text:
        lines.append(f"{indent}*{label}：{text}*" if label else f"{indent}*{text}*")
    elif label:
        # A synthesised caption ("Table 1") has a number but no prose; keep the
        # label so the reader still sees "表 1" under the picture.
        lines.append(f"{indent}*{label}*")
    return lines


def inline_figures(body: str, figures: Sequence[InlineFigure]) -> tuple[str, list[InlineFigure]]:
    """Insert each cited figure after the paragraph that first mentions it.

    Returns ``(new_body, unreferenced)`` where ``unreferenced`` holds the
    figures that never got inlined -- no parseable number, never cited, or only
    cited inside a code fence/table row. The caller renders those as an
    appendix. `body` is left untouched when nothing can be inserted.
    """

    if not figures:
        return body, []

    grouped: dict[CaptionKey, list[InlineFigure]] = {}
    for figure in figures:
        key = _caption_key(figure.caption)
        if key is not None:
            grouped.setdefault(key, []).append(figure)
    if not grouped:
        return body, list(figures)

    lines = body.split("\n")
    placed: set[CaptionKey] = set()
    # paragraph-end line index -> figures to write after it
    insertions: dict[int, list[tuple[CaptionKey, list[InlineFigure], bool]]] = {}
    in_code = False
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code or stripped.startswith("|"):
            continue
        for key in _mentions(line):
            if key in placed or key not in grouped:
                continue
            placed.add(key)
            end = _paragraph_end(lines, index)
            insertions.setdefault(end, []).append(
                (key, grouped[key], bool(_LIST_ITEM_RE.match(line)))
            )

    if not insertions:
        return body, list(figures)

    out: list[str] = []
    for index, line in enumerate(lines):
        out.append(line)
        entries = insertions.get(index)
        if not entries:
            continue
        out.append("")
        for position, (key, group, is_list) in enumerate(entries):
            if position:
                out.append("")
            indent = "    " if is_list else ""
            for figure in group:
                out.extend(_figure_block(figure, key, indent=indent))
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if following.strip():
            out.append("")

    unreferenced = [figure for figure in figures
                    if _caption_key(figure.caption) not in placed]
    return "\n".join(out), unreferenced


# --------------------------------------------------------------------------------------
# Draft scan and current-draft selection
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Draft:
    directory: Path
    data: dict[str, Any]
    validations: tuple[dict[str, Any], ...]

    @property
    def draft_id(self) -> str:
        value = self.data.get("draft_id")
        return value if isinstance(value, str) and value else self.directory.name

    @property
    def parent_key(self) -> str:
        source = self.data.get("source") or {}
        value = source.get("parent_key")
        return value if isinstance(value, str) else ""

    @property
    def latest_validation(self) -> dict[str, Any] | None:
        if not self.validations:
            return None
        return max(self.validations, key=lambda item: _timestamp(item.get("validated_at")))

    @property
    def latest_bound_validation(self) -> dict[str, Any] | None:
        """The newest record only if it still describes these draft bytes.

        Mirrors ``draft_sources.inspect_draft``: a newer record always wins, but
        it is unusable when its ``draft_id`` or ``draft_sha256`` no longer match
        the draft on disk. A hand-edited draft must not keep advertising PASS.
        """

        latest = self.latest_validation
        if latest is None:
            return None
        try:
            current = fingerprint(self.data)
        except (ValueError, TypeError, OverflowError, RecursionError):
            return None
        if latest.get("draft_id") != self.draft_id or latest.get("draft_sha256") != current:
            return None
        return latest

    @property
    def created_at(self) -> datetime:
        return _timestamp(self.data.get("created_at"))


def _scan_drafts(root: Path, warnings: list[str], errors: list[str]) -> list[_Draft]:
    drafts: list[_Draft] = []
    for path in sorted((root / "zotero").glob("*/drafts/*/draft.json")):
        data = _load_json(path)
        if not isinstance(data, dict):
            errors.append(f"DRAFT_INVALID:{path.relative_to(root).as_posix()}")
            continue
        validations: list[dict[str, Any]] = []
        for validation_path in sorted((path.parent / "validations").glob("*/validation.json")):
            record = _load_json(validation_path)
            if isinstance(record, dict):
                validations.append(record)
        draft = _Draft(directory=path.parent, data=data, validations=tuple(validations))
        if not draft.parent_key:
            errors.append(f"DRAFT_SOURCE_MISSING:{path.relative_to(root).as_posix()}")
            continue
        drafts.append(draft)
    return drafts


def _group_drafts(drafts: list[_Draft]) -> dict[str, list[_Draft]]:
    groups: dict[str, list[_Draft]] = {}
    for draft in drafts:
        groups.setdefault(draft.parent_key, []).append(draft)
    return groups


def _scan_briefs(root: Path, warnings: list[str]) -> list[dict[str, Any]]:
    """Read lightweight brief records; malformed records never stop the layer."""

    base = root / BRIEFS_DIRNAME
    if base.is_symlink() or not base.is_dir():
        if base.exists() or base.is_symlink():
            warnings.append(f"BRIEF_INVALID:{BRIEFS_DIRNAME}")
        return []
    briefs: list[dict[str, Any]] = []
    for path in sorted(base.glob(f"*/{BRIEF_FILENAME}")):
        try:
            path.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        if path.is_symlink():
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        if (
            not isinstance(record, dict)
            or record.get("kind") != "brief"
            or record.get("schema_version") != 1
        ):
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        key = path.parent.name
        item = (record.get("source") or {}).get("item") if isinstance(record.get("source"), dict) else None
        body = record.get("body_markdown")
        if (
            not isinstance(item, dict)
            or record.get("parent_key") != key
            or not re.fullmatch(r"[A-Z0-9]{8}", key)
            or not isinstance(body, str)
            or not body.strip()
            or record.get("body_sha256") != text_hash(body)
        ):
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        source = record.get("source") if isinstance(record.get("source"), dict) else {}
        raw_attachment = source.get("attachment_key")
        if not isinstance(raw_attachment, str) or not re.fullmatch(r"[A-Z0-9]{8}", raw_attachment):
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        raw_date = record.get("created_at")
        if not isinstance(raw_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        try:
            datetime.strptime(raw_date, "%Y-%m-%d")
        except ValueError:
            warnings.append(f"BRIEF_INVALID:{path.relative_to(root).as_posix()}")
            continue
        meta = record.get("meta") if isinstance(record.get("meta"), dict) else {}
        raw_links = meta.get("links") if isinstance(meta.get("links"), list) else []
        links: list[tuple[str, str]] = []
        for link in raw_links:
            if not isinstance(link, dict):
                continue
            label, url = link.get("label"), link.get("url")
            if isinstance(label, str) and label.strip() and _safe_http_url(url):
                links.append((label.strip(), url))
        briefs.append(
            {
                "parent_key": key,
                "title": item.get("title") if isinstance(item.get("title"), str) else key,
                "authors": item.get("authors_full") or _authors_of(item),
                "year": _year_of(item),
                "venue": item.get("venue") if isinstance(item.get("venue"), str) else None,
                "doi": _safe_doi(item.get("doi")),
                "url": _safe_http_url(item.get("url")),
                "attachment_key": raw_attachment,
                "body_markdown": escape_html_like(body.rstrip()),
                "created_at": raw_date,
                "basis": meta.get("basis") if isinstance(meta.get("basis"), str) else None,
                "links": links,
            }
        )
    return sorted(briefs, key=lambda item: item["parent_key"])


def _reading_accepted(record: dict[str, Any]) -> bool:
    status = record.get("reading_status")
    if isinstance(status, str):
        return status in {"VERIFIED", "OCR_ASSISTED"}
    return record.get("reading_verified") is True


def _select_current(group: list[_Draft]) -> tuple[_Draft, str]:
    """R3: pass+verified beats newer-but-unverified; ties go to the newest."""

    eligible = [
        draft for draft in group
        if (latest := draft.latest_bound_validation) is not None
        and latest.get("status") == VALIDATION_PASS
        and _reading_accepted(latest)
    ]
    if eligible:
        chosen = max(
            eligible,
            key=lambda draft: (
                _timestamp(draft.latest_validation.get("validated_at")),  # type: ignore[union-attr]
                draft.created_at,
                draft.draft_id,
            ),
        )
        return chosen, "最新校验 PASS 且 reading_verified=true"
    chosen = max(group, key=lambda draft: (draft.created_at, draft.draft_id))
    return chosen, "没有 PASS+verified 的草稿；取最新创建的一份"


# --------------------------------------------------------------------------------------
# Figure cache
# --------------------------------------------------------------------------------------


def _converter_of(draft: _Draft) -> tuple[str, str]:
    data = draft.data
    for key in ("reading_record", "source_access"):
        record = data.get(key)
        if isinstance(record, dict):
            converter_id = record.get("converter_id")
            converter_version = record.get("converter_version")
            if isinstance(converter_id, str) and isinstance(converter_version, str):
                return converter_id, converter_version
    provenance = data.get("provenance")
    if isinstance(provenance, dict):
        converter_id = provenance.get("converter_id")
        converter_version = provenance.get("converter_version")
        if isinstance(converter_id, str) and isinstance(converter_version, str):
            return converter_id, converter_version
    return "", ""


def _figure_source(draft: _Draft, runtime_dir: Path) -> Path | None:
    """Exact converter cache first; then any sibling conversion of the same PDF.

    The recorded converter wins. A different version (the usual cause of a miss
    after a converter upgrade) still produced the same figures from the same PDF,
    so it is a safe fallback -- but it is never guessed across PDFs.
    """

    source = draft.data.get("source") or {}
    pdf_sha256 = source.get("pdf_sha256")
    if not isinstance(pdf_sha256, str) or not pdf_sha256:
        return None
    paper_dir = runtime_dir / "papers" / pdf_sha256
    converter_id, converter_version = _converter_of(draft)
    if converter_id:
        exact = paper_dir / f"{converter_id}-{converter_version}" / FIGURE_DIRNAME
        if exact.is_dir():
            return exact
    if not paper_dir.is_dir():
        return None
    candidates = sorted(
        directory / FIGURE_DIRNAME
        for directory in paper_dir.iterdir()
        if directory.is_dir()
    )
    preferred = [path for path in candidates if converter_id and path.parent.name.startswith(converter_id)]
    for path in preferred + candidates:
        if path.is_dir():
            return path
    return None


def _copy_figures(source_dir: Path, target_dir: Path, *, root: Path,
                  written: list[str], unchanged: list[str]) -> list[Path]:
    copied: list[Path] = []
    wanted = sorted(
        path for path in source_dir.iterdir()
        if path.is_file() and path.suffix.lower() in _IMAGE_SUFFIXES
    )
    for source in wanted:
        target = target_dir / source.name
        try:
            data = source.read_bytes()
        except OSError:
            continue
        relative = target.relative_to(root).as_posix()
        if target.is_file() and target.read_bytes() == data:
            unchanged.append(relative)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_bytes(target, data)
            written.append(relative)
        copied.append(target)
    # Drop images a previous run copied but the cache no longer has, so the
    # card never embeds a stale picture that is not part of this reading.
    if target_dir.is_dir():
        keep = {path.name for path in copied}
        for stale in sorted(target_dir.iterdir()):
            if stale.is_file() and stale.suffix.lower() in _IMAGE_SUFFIXES and stale.name not in keep:
                stale.unlink()
                written.append(stale.relative_to(root).as_posix())
    return copied


def _figure_captions(figures_dir: Path) -> dict[str, str]:
    """Filename -> caption, from the cache manifest plus the filename itself.

    The manifest records figures, not tables: a table with no recoverable
    Markdown is rendered to ``page-NNN-table-N.png`` and its number survives
    only in that filename. Synthesising ``Table N`` for those lets a body that
    cites "（表 1）" find its picture. A manifest caption always wins.
    """

    payload = _load_json(figures_dir.parent / MANIFEST_FILENAME)
    entries = payload.get("figures") if isinstance(payload, dict) else None
    captions: dict[str, str] = {}
    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            caption = item.get("caption")
            if isinstance(path, str) and isinstance(caption, str):
                captions.setdefault(Path(path).name, caption)
    try:
        images = sorted(path for path in figures_dir.iterdir() if path.is_file())
    except OSError:
        images = []
    for path in images:
        match = _TABLE_IMAGE_STEM_RE.match(path.stem)
        if match:
            captions.setdefault(path.name, f"Table {int(match.group(1))}")
    return captions


# --------------------------------------------------------------------------------------
# Theme pool and readings
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Theme:
    theme_id: str
    title: str
    status: str
    directory: Path
    source_file: Path
    readings: tuple[dict[str, Any], ...]


def _scan_themes(root: Path, warnings: list[str], errors: list[str]) -> list[_Theme]:
    themes_dir = root / THEMES_DIRNAME
    registry = themes_dir / "_registry.json"
    if not registry.is_file():
        # A vault that has never run the theme pool is normal; a registry that
        # exists but cannot be read is not, and must not silently drop themes.
        warnings.append("THEMES_REGISTRY_ABSENT")
        return []
    payload = _load_json(registry)
    record = payload.get("record") if isinstance(payload, dict) else None
    entries = record.get("themes") if isinstance(record, dict) else None
    if not isinstance(entries, dict):
        errors.append("THEMES_REGISTRY_INVALID")
        return []
    themes: list[_Theme] = []
    for theme_id in sorted(entries):
        entry = entries[theme_id]
        if not isinstance(entry, dict):
            continue
        if entry.get("status") == "SUPERSEDED":
            continue
        current = entry.get("current") or {}
        relative = current.get("directory")
        if not isinstance(relative, str):
            errors.append(f"THEME_VERSION_MISSING:{theme_id}")
            continue
        directory = themes_dir / relative
        source_file = directory / "revised.md"
        if not source_file.is_file():
            source_file = directory / "initial.md"
        if not source_file.is_file():
            errors.append(f"THEME_VERSION_MISSING:{theme_id}")
            continue
        readings = current.get("readings")
        title = entry.get("title")
        themes.append(_Theme(
            theme_id=theme_id,
            title=title if isinstance(title, str) and title.strip() else theme_id,
            status=entry.get("status") if isinstance(entry.get("status"), str) else "",
            directory=directory,
            source_file=source_file,
            readings=tuple(ref for ref in (readings or []) if isinstance(ref, dict)),
        ))
    return themes


def _scan_readings(root: Path) -> dict[str, list[Path]]:
    """``EV-<key>`` -> reading.md files, sorted by reading id."""

    found: dict[str, list[Path]] = {}
    base = root / EVIDENCE_DIRNAME / DRAFT_READINGS_DIRNAME
    for path in sorted(base.glob("*/readings/*/reading.md")):
        evidence_id = path.parents[2].name
        found.setdefault(evidence_id, []).append(path)
    return found


def _theme_readings_text(theme: _Theme, root: Path, card_paths: dict[str, Path],
                         page_dir: Path, labels: dict[str, _EvidenceLabel],
                         order: Sequence[str]) -> str:
    """The bibliography: mentioned sources first, in the order the prose names them."""

    positions = {key: index for index, key in enumerate(order)}
    ranked: list[tuple[int, dict[str, Any]]] = []
    for ref in theme.readings:
        source = ref.get("source") or {}
        parent_key = source.get("parent_key")
        rank = positions.get(parent_key, len(order)) if isinstance(parent_key, str) else len(order)
        ranked.append((rank, ref))
    ranked.sort(key=lambda item: item[0])

    lines: list[str] = []
    for _, ref in ranked:
        source = ref.get("source") or {}
        evidence_id = source.get("evidence_id")
        parent_key = source.get("parent_key")
        relative = ref.get("directory")
        label = labels.get(parent_key) if isinstance(parent_key, str) else None
        heading = label.display if label is not None else evidence_id
        if not isinstance(heading, str) or not heading:
            # A malformed ref with no key and no evidence id has nothing to name.
            continue
        if label is not None and label.doi:
            heading = f"{heading}. doi:{label.doi}"
        parts: list[str] = []
        card = card_paths.get(parent_key) if isinstance(parent_key, str) else None
        if card is not None:
            parts.append(_file_link("证据卡", card, page_dir))
        if isinstance(relative, str):
            reading = root / EVIDENCE_DIRNAME / relative / "reading.md"
            if reading.is_file():
                parts.append(_file_link("定向精读", reading, page_dir))
        lines.append(f"- {heading}" + (f"\n  {' · '.join(parts)}" if parts else ""))
    return "\n".join(lines)


def _theme_page(theme: _Theme, root: Path, card_paths: dict[str, Path],
                page_dir: Path, labels: dict[str, _EvidenceLabel]) -> str:
    body = _strip_leading_comments(theme.source_file.read_text(encoding="utf-8"))
    marker = body.find(THEME_BODY_MARKER)
    if marker != -1:
        body = body[:marker]
    body = body.rstrip()
    if not body.startswith("#"):
        body = f"# {theme.title}\n\n{body}"
    body, order = humanize_evidence(body, labels, page_dir)
    # After the rewrite: humanize_evidence inserts ``[label](<path>)`` links,
    # and escaping before it would treat those destinations as prose.
    body = escape_html_like(body)
    source_note = theme.source_file.relative_to(root).as_posix()
    links = _theme_readings_text(theme, root, card_paths, page_dir, labels, order)
    lines = [
        f"> 本页由 `uv run hydrolitagent cards index` 生成；源文件在 `{source_note}`（机器产物，不要手改）。",
        "",
        body,
        "",
    ]
    # The revision bookkeeping is kept beside the prose, not inside it: a reader
    # who wants it follows one link, and the page stays readable (#33).
    audit_file = theme.source_file.parent / "revised.audit.md"
    if audit_file.is_file():
        lines += [
            f"> 审计记录（与初版相比的修订、原文/推理归属）："
            f"{_file_link('revised.audit.md', audit_file, page_dir)}",
            "",
        ]
    lines += [
        "---",
        "",
        "## 参考",
        "",
        links or "- 当前版本没有登记来源。",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# Card pages
# --------------------------------------------------------------------------------------


def _front_matter(entry: dict[str, Any]) -> str:
    fields = (
        ("title", entry["title"]),
        ("authors", entry["authors"]),
        ("year", entry["year"]),
        ("venue", entry["venue"]),
        ("doi", entry["doi"]),
        ("url", entry["url"]),
        ("zotero_key", entry["parent_key"]),
        ("status", entry["status"]),
        ("validated_at", entry["validated_at"]),
        ("reading_verified", entry["reading_verified"]),
        ("source_pdf", entry["source_pdf"]),
        ("tags", entry["tags"]),
    )
    lines = ["---"]
    lines.extend(f"{name}: {_yaml_scalar(value)}" for name, value in fields)
    lines.append("---")
    return "\n".join(lines)


def _status_line(entry: dict[str, Any]) -> str:
    line = (
        f"> 状态：{entry['status']} · "
        f"production_eligible：{_bool_text(entry['production_eligible'])} · "
        f"scientific_correctness_verified：{_bool_text(entry['scientific_correctness_verified'])} · "
        f"reading_verified：{entry['reading_verified_display']} · "
        f"当前草稿：`{entry['draft_id']}`"
    )
    if entry.get("ocr_assisted"):
        pages = "、".join(str(page) for page in entry.get("ocr_pages") or ()) or "部分"
        line += f" · 第 {pages} 页为 OCR 识别，引文需对照扫描件复核"
    return line


def _related_themes_text(entry: dict[str, Any], path: Path,
                         theme_paths: dict[str, Path],
                         theme_titles: dict[str, str]) -> str:
    lines: list[str] = []
    for theme_id in entry["theme_ids"]:
        theme_path = theme_paths.get(theme_id)
        if theme_path is None:
            continue
        label = _md_text(theme_titles.get(theme_id, theme_id))
        lines.append(f"- {_file_link(label, theme_path, path.parent)}")
    return "\n".join(lines)


def _reading_links_text(entry: dict[str, Any], path: Path) -> str:
    lines = [
        f"- {_file_link(_md_text(reading.parent.name), reading, path.parent)} "
        f"（{_md_text(reading.parents[2].name)}）"
        for reading in entry["readings"]
    ]
    return "\n".join(lines)


def _appendix_text(figures: list[InlineFigure]) -> str:
    """The trailing gallery: only the figures the body never cited."""

    blocks = [
        "\n".join(_figure_block(figure, _caption_key(figure.caption), indent=""))
        for figure in figures
    ]
    return "\n\n".join(blocks)


def _card_page(entry: dict[str, Any], path: Path,
               theme_paths: dict[str, Path],
               theme_titles: dict[str, str]) -> str:
    source_lines = [
        f"- Zotero 条目：[在 Zotero 中打开](zotero://select/library/items/{entry['parent_key']})"
    ]
    if entry["attachment_key"]:
        source_lines.append(
            f"- PDF 附件：[打开 PDF](zotero://open-pdf/library/items/{entry['attachment_key']})"
        )
    safe_doi = _safe_doi(entry.get("doi"))
    if safe_doi:
        source_lines.append(f"- DOI：[{_link_text(safe_doi)}](<https://doi.org/{safe_doi}>)")
    if entry.get("url"):
        source_lines.append(f"- 论文链接：<{entry['url']}>")
    related = _related_themes_text(entry, path, theme_paths, theme_titles)
    readings = _reading_links_text(entry, path)
    lines = [
        _front_matter(entry),
        "",
        _status_line(entry),
        "",
        entry["body"].rstrip(),
        "",
        "## 来源",
        "",
        "\n".join(source_lines),
        "",
        "## 相关主题",
        "",
        related or "- 暂无（该卡尚未被任何候选主题引用）",
        "",
        "## 定向精读",
        "",
        readings or "- 暂无定向精读记录",
        "",
    ]
    if entry["unreferenced"]:
        lines.extend([
            "## 未在正文引用的图",
            "",
            _appendix_text(entry["unreferenced"]),
            "",
        ])
    elif entry["figure_warning"]:
        lines.extend([
            f"> 警告：{entry['figure_warning']} —— 转换缓存里没有这篇论文的插图，"
            "本页没有内嵌图。",
            "",
        ])
    return "\n".join(lines)


def _brief_front_matter(brief: dict[str, Any]) -> str:
    named: dict[str, str] = {}
    for label, url in brief.get("links", ()):
        key = label.casefold().replace(" ", "")
        if key in {"arxiv", "openreview", "code"}:
            named.setdefault(key, url)
    source_pdf = (
        f"zotero://open-pdf/library/items/{brief['attachment_key']}"
        if brief.get("attachment_key")
        else None
    )
    fields: list[tuple[str, Any]] = [
        ("title", brief["title"]),
        ("authors", brief["authors"]),
        ("year", brief["year"]),
        ("venue", brief["venue"]),
        ("doi", brief["doi"]),
        ("url", brief["url"]),
        ("zotero_key", brief["parent_key"]),
        ("card_type", "brief"),
        ("created_at", brief["created_at"]),
        ("source_pdf", source_pdf),
        ("tags", []),
    ]
    fields.extend((key, value) for key, value in named.items())
    if brief.get("basis"):
        fields.append(("basis", brief["basis"]))
    lines = ["---"]
    lines.extend(f"{name}: {_yaml_scalar(value)}" for name, value in fields)
    lines.append("---")
    return "\n".join(lines)


def _brief_page(brief: dict[str, Any]) -> str:
    source_lines = [
        f"- Zotero 条目：[在 Zotero 中打开](zotero://select/library/items/{brief['parent_key']})"
    ]
    if brief.get("attachment_key"):
        source_lines.append(
            f"- PDF 附件：[打开 PDF](zotero://open-pdf/library/items/{brief['attachment_key']})"
        )
    safe_doi = _safe_doi(brief.get("doi"))
    if safe_doi:
        source_lines.append(f"- DOI：[{_link_text(safe_doi)}](<https://doi.org/{safe_doi}>)")
    if brief.get("url"):
        source_lines.append(f"- 论文链接：<{brief['url']}>")
    for label, url in brief.get("links", ()):
        source_lines.append(f"- {_link_text(label)}：<{url}>")
    date_text = brief.get("created_at") or "—"
    lines = [
        _brief_front_matter(brief),
        "",
        f"> 快读卡 · 非证据卡 · 未做证据校验 · 卡片日期：{date_text}",
        "",
        brief["body_markdown"].rstrip(),
        "",
        "## 来源",
        "",
        "\n".join(source_lines),
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# Home and index
# --------------------------------------------------------------------------------------


def _index_page(
    entries: list[dict[str, Any]],
    root: Path,
    briefs: Sequence[dict[str, Any]] = (),
) -> str:
    lines = [
        "# 文献卡索引",
        "",
        "> 本页由 `uv run hydrolitagent cards index` 生成。每篇论文只列**当前选中**的一份草稿；"
        "机器原稿在 `zotero/` 下，不要手改。",
        "",
        "| 条目 | 标题 | 年份 | 状态 | 校验时间 | 选中草稿 | 选择依据 | 卡片 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    index_path = root / CARDS_DIRNAME / INDEX_FILENAME
    for entry in entries:
        card_path = root / CARDS_DIRNAME / entry["parent_key"] / "card.md"
        year = entry["year"] if entry["year"] is not None else "—"
        validated = entry["validated_at"] or "—"
        lines.append(
            f"| `{entry['parent_key']}` "
            f"| {_link_text(entry['title'])} "
            f"| {year} "
            f"| {entry['status']} "
            f"| {_md_text(validated)} "
            f"| `{entry['draft_id']}` "
            f"| {_md_text(entry['reason'])} "
            f"| {_file_link('阅读版', card_path, index_path.parent)} |"
        )
    if not entries:
        lines.append("| — | 还没有可读的草稿 | — | — | — | — | — | — |")
    lines.append("")
    if briefs:
        lines.extend(["## 快读卡", ""])
        for brief in briefs:
            card_path = root / CARDS_DIRNAME / brief["parent_key"] / BRIEF_CARD_FILENAME
            lines.append(
                f"- {_file_link(_link_text(brief['title']), card_path, index_path.parent)} · "
                f"`{brief['parent_key']}`"
            )
        lines.append("")
    return "\n".join(lines)


def _home_page(
    entries: list[dict[str, Any]],
    themes: list[_Theme],
    root: Path,
    briefs: Sequence[dict[str, Any]] = (),
) -> str:
    home = root / HOME_FILENAME
    lines = [
        "# 文献阅读层",
        "",
        "> 本页由 `uv run hydrolitagent cards index` 生成。机器产物在 `zotero/`、`themes/`、"
        "`evidence-packs/`；本层（`HOME.md`、`cards/`、`reading/`）可以随时重建，不要手改。",
        "",
        "## 怎么读",
        "",
        "1. 在 Obsidian 里选 **Open folder as vault**，指向**产物根**（默认 `outputs/`）。",
        "2. 从本页开始：下面每一行都能点到卡片或主题。",
        "3. 卡片底部有来源、相关主题与定向精读；图直接内嵌在卡片页。",
        "",
        "## 文献卡",
        "",
    ]
    if entries:
        for entry in entries:
            card_path = root / CARDS_DIRNAME / entry["parent_key"] / "card.md"
            year = f"{entry['year']} · " if entry["year"] is not None else ""
            lines.append(
                f"- {_file_link(_link_text(entry['title']), card_path, home.parent)} · "
                f"{year}{entry['status']}"
            )
    else:
        lines.append("- 还没有可读的草稿；先跑 `evidence-generate` 与 `evidence-validate`。")
    lines.extend(["", "## 快读卡", ""])
    if briefs:
        for brief in briefs:
            card_path = root / CARDS_DIRNAME / brief["parent_key"] / BRIEF_CARD_FILENAME
            lines.append(
                f"- {_file_link(_link_text(brief['title']), card_path, home.parent)} · 快读卡 · "
                f"`{brief['parent_key']}`"
            )
    else:
        lines.append("- 还没有快读卡；先跑 `cards brief`。")
    lines.extend(["", f"- 全部卡片：[文献卡索引](<{CARDS_DIRNAME}/{INDEX_FILENAME}>)", "", "## 主题", ""])
    theme_index = root / THEMES_DIRNAME / "index.md"
    theme_paths = {theme.theme_id: root / READING_DIRNAME / THEMES_DIRNAME / f"{theme.theme_id}.md"
                   for theme in themes}
    if theme_index.is_file():
        lines.append(f"- 主题池入口（机器产物）：{_file_link('themes/index.md', theme_index, home.parent)}")
    for theme in themes:
        lines.append(
            f"- {_file_link(_md_text(theme.title), theme_paths[theme.theme_id], home.parent)} · "
            f"{_md_text(theme.status)}"
        )
    if not themes:
        lines.append("- 还没有候选主题。")
    lines.extend([
        "",
        "## 说明",
        "",
        "- 阅读层是**生成物**：重跑 `cards index` 会更新 `HOME.md`、`cards/` 与 `reading/`。",
        "- 生成清单 `.reading-layer.json` 记录本层写过的文件；已删除草稿或退休主题的旧页会随重建清理。",
        "- 旧目录 `survey-ai-scientist/`、`_archive/` 与其他 vault 杂项**不在**本阅读层。",
        "- 卡片状态取自最新 `validation.json`；`PASS` 只表示确定性规则通过，不证明科学正确。",
        "- 快读卡（`card_brief.md`）是轻量阅读笔记，未经证据卡校验；不要当成 `PASS` 的证据卡。",
        "",
    ])
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# Link self-check
# --------------------------------------------------------------------------------------


def _link_scan_text(text: str) -> str:
    """Remove code and math spans that merely look like markdown links.

    LaTeX such as ``\\mathrm{SHT}[(u*\\kappa)](l,m)`` matches the markdown
    ``](target)`` shape and would otherwise be reported as a broken link on a
    generated brief page.
    """

    lines = text.split("\n")
    without_fences: list[str] = []
    fence_char = ""
    fence_len = 0
    for line in lines:
        marker = re.match(r"[ \t]*(`{3,}|~{3,})", line)
        if fence_len:
            if marker and marker.group(1)[0] == fence_char and len(marker.group(1)) >= fence_len:
                fence_char, fence_len = "", 0
            continue
        if marker:
            fence_char, fence_len = marker.group(1)[0], len(marker.group(1))
            continue
        without_fences.append(line)
    text = "\n".join(without_fences)

    # Inline code first: backticks may contain a literal ``$$`` that must not
    # pair with a later display-math opener and hide a real link between them.
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == "`":
            end = index
            while end < len(text) and text[end] == "`":
                end += 1
            run = end - index
            closing = text.find("`" * run, end)
            if closing != -1:
                index = closing + run
                continue
            out.append(text[index:end])
            index = end
            continue
        out.append(text[index])
        index += 1
    text = "".join(out)

    # Math: skip escaped dollars so ``\\$5 ... \\$10`` cannot hide a link.
    out = []
    index = 0
    while index < len(text):
        if text[index] == "\\" and index + 1 < len(text):
            out.append(text[index:index + 2])
            index += 2
            continue
        if text.startswith("$$", index):
            closing = text.find("$$", index + 2)
            if closing != -1:
                index = closing + 2
                continue
            out.append("$$")
            index += 2
            continue
        if text[index] == "$":
            closing = index + 1
            while closing < len(text) and text[closing] not in "\n$":
                if text[closing] == "\\":
                    closing += 2
                    continue
                closing += 1
            if closing < len(text) and text[closing] == "$":
                index = closing + 1
                continue
            out.append("$")
            index += 1
            continue
        out.append(text[index])
        index += 1
    return "".join(out)


def _check_links(paths: list[Path], root: Path) -> tuple[int, list[dict[str, str]]]:
    checked = 0
    broken: list[dict[str, str]] = []
    for path in sorted(paths):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for match in _LINK_RE.finditer(_link_scan_text(text)):
            target = match.group(1) or match.group(2) or ""
            target = target.split("#", 1)[0].strip()
            if not target:
                continue
            if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("/"):
                continue
            checked += 1
            if not (path.parent / target).exists():
                broken.append({
                    "file": path.relative_to(root).as_posix(),
                    "target": target,
                })
    return checked, broken


# --------------------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------------------


def build_reading_layer(root: Path, *, runtime_dir: Path | None = None) -> dict[str, Any]:
    """Generate the reading layer under ``root`` and return a machine report."""

    root = Path(root)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "operation": OPERATION,
        "ok": False,
        "root": str(root),
        "runtime_dir": str(runtime_dir) if runtime_dir is not None else None,
        "written": [],
        "unchanged": [],
        "deleted": [],
        "warnings": [],
        "errors": [],
        "links_checked": 0,
        "broken_links": [],
        "card_count": 0,
        "theme_count": 0,
        "brief_count": 0,
    }
    if not root.is_dir():
        report["error"] = {"code": "READING_ROOT_MISSING", "message": f"产物根不存在：{root}"}
        return report
    runtime = Path(runtime_dir) if runtime_dir is not None else root.parent / ".runtime"
    report["runtime_dir"] = str(runtime)

    written: list[str] = report["written"]
    unchanged: list[str] = report["unchanged"]
    warnings: list[str] = report["warnings"]
    errors: list[str] = report["errors"]

    drafts = _scan_drafts(root, warnings, errors)
    themes = _scan_themes(root, warnings, errors)
    briefs = _scan_briefs(root, warnings)
    previous_owned = set(_read_layer_manifest(root))
    if not errors:
        preflight = [
            root / HOME_FILENAME,
            root / CARDS_DIRNAME / INDEX_FILENAME,
        ]
        preflight.extend(
            root / READING_DIRNAME / THEMES_DIRNAME / f"{theme.theme_id}.md"
            for theme in themes
        )
        for parent_key in {draft.parent_key for draft in drafts}:
            preflight.append(root / CARDS_DIRNAME / parent_key / "card.md")
            preflight.append(root / CARDS_DIRNAME / parent_key / FIGURE_DIRNAME)
        preflight.extend(
            root / CARDS_DIRNAME / brief["parent_key"] / BRIEF_CARD_FILENAME
            for brief in briefs
        )
        unsafe = [
            path.relative_to(root).as_posix()
            for path in preflight
            if _path_unsafe_output(root, path)
        ]
        errors.extend(f"OUTPUT_PATH_UNSAFE:{value}" for value in unsafe)
    if not errors:
        for brief in briefs:
            card_rel = f"{CARDS_DIRNAME}/{brief['parent_key']}/{BRIEF_CARD_FILENAME}"
            card_path = root / card_rel
            if card_path.exists() and card_rel not in previous_owned:
                # A previous build may have written the page and failed before
                # updating the manifest. Byte-identical output is ours; a
                # different file is the user's and stays untouched.
                try:
                    existing_page = card_path.read_text(encoding="utf-8") if card_path.is_file() else None
                except OSError:
                    existing_page = None
                if existing_page != _brief_page(brief):
                    errors.append(f"BRIEF_TARGET_OCCUPIED:{card_rel}")
    if errors:
        # Fail closed: a partial scan would silently remove cards or themes from
        # an otherwise good vault, so keep the previous pages untouched.
        report["error"] = {
            "code": "READING_LAYER_SCAN_DEGRADED",
            "message": "阅读层未重建：有输入无法读取，已保留上一次完整结果",
            "details": list(errors),
        }
        return report
    reading_index = _scan_readings(root)
    theme_titles = {theme.theme_id: theme.title for theme in themes}
    groups = _group_drafts(drafts)
    # EV -> theme ids whose current version cites it, and EV -> its reading refs.
    theme_readings: dict[str, list[str]] = {}
    theme_reading_refs: dict[str, list[dict[str, Any]]] = {}
    for theme in themes:
        for ref in theme.readings:
            evidence_id = (ref.get("source") or {}).get("evidence_id")
            if not isinstance(evidence_id, str):
                continue
            theme_readings.setdefault(evidence_id, []).append(theme.theme_id)
            theme_reading_refs.setdefault(evidence_id, []).append(ref)

    generated: list[Path] = []
    figure_paths: list[Path] = []
    card_paths: dict[str, Path] = {}
    entries: list[dict[str, Any]] = []

    for parent_key in sorted(groups):
        chosen, reason = _select_current(groups[parent_key])
        data = chosen.data
        source = data.get("source") or {}
        item = source.get("item") if isinstance(source.get("item"), dict) else {}
        latest = chosen.latest_bound_validation
        if latest is None and chosen.latest_validation is not None:
            warnings.append(f"VALIDATION_STALE:{parent_key}")
        status = _status_of(latest)
        evidence_id = f"EV-{parent_key}"
        tags = sorted(set(theme_readings.get(evidence_id, [])))

        card_dir = root / CARDS_DIRNAME / parent_key
        card_path = card_dir / "card.md"
        source_figures = _figure_source(chosen, runtime)
        copied: list[Path] = []
        warning = ""
        if source_figures is None:
            warning = f"FIGURE_CACHE_MISSING:{parent_key}"
            warnings.append(warning)
        else:
            copied = _copy_figures(
                source_figures, card_dir / FIGURE_DIRNAME, root=root,
                written=written, unchanged=unchanged,
            )
            figure_paths.extend(copied)

        required_readings = [
            root / EVIDENCE_DIRNAME / ref["directory"] / "reading.md"
            for ref in theme_reading_refs.get(evidence_id, [])
            if isinstance(ref.get("directory"), str)
        ]
        ordered = list(dict.fromkeys(required_readings))
        remaining = [
            path for path in reading_index.get(evidence_id, [])
            if path not in ordered
        ]
        readings = [path for path in ordered if path.is_file()]
        readings.extend(path for path in remaining if path.is_file())

        captions = _figure_captions(source_figures) if source_figures is not None else {}
        figure_assets = [
            InlineFigure(
                path=f"{FIGURE_DIRNAME}/{path.name}",
                caption=captions.get(path.name),
            )
            for path in copied
        ]
        body, unreferenced = inline_figures(
            escape_html_like(_strip_banner(data.get("card_body_markdown") or "")),
            figure_assets,
        )

        entry = {
            "parent_key": parent_key,
            "draft_id": chosen.draft_id,
            "reason": reason,
            "title": item.get("title") if isinstance(item.get("title"), str) else parent_key,
            "authors": _authors_of(item),
            "year": _year_of(item),
            "venue": item.get("venue") if isinstance(item.get("venue"), str) else None,
            "doi": _safe_doi(item.get("doi")),
            "url": _safe_http_url(item.get("url")),
            "attachment_key": source.get("attachment_key") if isinstance(source.get("attachment_key"), str) else "",
            "status": status,
            "validated_at": latest.get("validated_at") if latest else None,
            "reading_verified": latest.get("reading_verified") if latest else None,
            "reading_verified_display": _bool_text(latest.get("reading_verified") if latest else None),
            # Pages read from a picture rather than from a text layer (#72).
            "ocr_assisted": latest.get("ocr_assisted") if latest else None,
            "ocr_pages": (latest.get("ocr_pages") if latest else None) or [],
            "production_eligible": latest.get("production_eligible") if latest else data.get("production_eligible"),
            "scientific_correctness_verified": (
                latest.get("scientific_correctness_verified") if latest
                else data.get("scientific_correctness_verified")
            ),
            "source_pdf": (
                f"zotero://open-pdf/library/items/{source['attachment_key']}"
                if isinstance(source.get("attachment_key"), str) else None
            ),
            "tags": tags,
            "theme_ids": tags,
            "body": body,
            "unreferenced": unreferenced,
            "figure_warning": warning,
            "readings": readings,
        }
        entries.append(entry)
        card_paths[parent_key] = card_path

    # Theme pages need the card path map, so write them after selection.
    theme_labels = labels_for_entries(entries, card_paths)
    theme_paths: dict[str, Path] = {}
    for theme in themes:
        theme_path = root / READING_DIRNAME / THEMES_DIRNAME / f"{theme.theme_id}.md"
        theme_paths[theme.theme_id] = theme_path
        labels = labels_for_theme(theme_labels, theme.readings)
        _write_text(theme_path, _theme_page(theme, root, card_paths, theme_path.parent, labels),
                    root=root, written=written, unchanged=unchanged)
        generated.append(theme_path)

    for entry in entries:
        card_path = card_paths[entry["parent_key"]]
        _write_text(card_path, _card_page(entry, card_path, theme_paths, theme_titles),
                    root=root, written=written, unchanged=unchanged)
        generated.append(card_path)

    for brief in briefs:
        card_path = root / CARDS_DIRNAME / brief["parent_key"] / BRIEF_CARD_FILENAME
        _write_text(card_path, _brief_page(brief), root=root,
                    written=written, unchanged=unchanged)
        generated.append(card_path)

    index_path = root / CARDS_DIRNAME / INDEX_FILENAME
    _write_text(index_path, _index_page(entries, root, briefs), root=root,
                written=written, unchanged=unchanged)
    generated.append(index_path)

    home_path = root / HOME_FILENAME
    _write_text(home_path, _home_page(entries, themes, root, briefs), root=root,
                written=written, unchanged=unchanged)
    generated.append(home_path)

    checked, broken = _check_links(generated, root)
    report["links_checked"] = checked
    report["broken_links"] = broken
    report["card_count"] = len(entries)
    report["theme_count"] = len(themes)
    report["brief_count"] = len(briefs)

    # The manifest is the ownership record for stale-page cleanup: only files a
    # previous build wrote may be deleted, never user notes dropped into the
    # same trees.
    current = {path.relative_to(root).as_posix() for path in [*generated, *figure_paths]}
    _delete_stale(_read_layer_manifest(root), current, root, report["deleted"])
    _write_layer_manifest(root, current, written=written, unchanged=unchanged)

    report["ok"] = not broken
    return report


# --------------------------------------------------------------------------------------
# Auto-refresh wrapper
# --------------------------------------------------------------------------------------

REFRESH_FAILED = "READING_LAYER_REFRESH_FAILED"


def failed_refresh(exc: BaseException) -> dict[str, Any]:
    """The compact report an auto-refresh leaves behind when generation blows up."""

    return {
        "ok": False,
        "written": 0,
        "unchanged": 0,
        "deleted": [],
        "errors": [],
        "links_checked": 0,
        "broken_links": [],
        "error": {
            "code": REFRESH_FAILED,
            "message": f"{type(exc).__name__}: {exc}",
        },
    }


def refresh(root: Path, *, runtime_dir: Path | None = None) -> dict[str, Any]:
    """Rebuild the reading layer without ever raising.

    Called after a command has already written its product. A reader-facing
    page failing to regenerate must not turn a successful ``finalize`` into a
    failed one, so every IO error becomes a structured report instead of an
    exception. The counts mirror the fields a caller prints: ``written`` and
    ``unchanged`` are numbers, ``broken_links`` is the checker's list.
    """

    try:
        report = build_reading_layer(root, runtime_dir=runtime_dir)
    except Exception as exc:  # noqa: BLE001 - reported, never re-raised on this path
        return failed_refresh(exc)
    return {
        "ok": bool(report.get("ok")),
        "root": report.get("root"),
        "written": len(report.get("written") or []),
        "unchanged": len(report.get("unchanged") or []),
        "deleted": list(report.get("deleted") or []),
        "errors": list(report.get("errors") or []),
        "links_checked": report.get("links_checked", 0),
        "broken_links": list(report.get("broken_links") or []),
        "warnings": list(report.get("warnings") or []),
        "error": report.get("error"),
    }


__all__ = ["InlineFigure", "build_reading_layer", "failed_refresh", "inline_figures", "refresh"]
