#!/usr/bin/env python3
"""Ingest a local PDF that has no DOI and no arXiv id.

Some sources publish only as a PDF at a stable URL — lab technical reports
(``agenticlearning.ai`` AGL-TR-*), company reports (OpenAI), alphaXiv-exclusive
preprints. :func:`paper_to_zotero.build_item` cannot help there: there is no
identifier to resolve, so the record has to be assembled from the PDF itself
plus whatever the caller states explicitly.

The PDF lands in ``GDRIVE_PAPERS_PATH`` like every other linked_file attachment,
so the item behaves exactly like a DOI-backed one (Zotero stores a pointer, the
file lives in the linked-attachment base directory). Items are deduplicated by
exact title, so re-running the same ingest is idempotent.

Usage (via the download CLI)::

    python scripts/download_paper.py --add-from-pdf report.pdf \
        --pdf-title "GPT-6 as a Universal Foundation Model for Protein Biology" \
        --pdf-authors "Masatoshi Uehara;Edward Zhou" --pdf-date 2026-11-24

Environment variables::

    ZOTERO_API_KEY      Zotero Web API key
    ZOTERO_LIBRARY_ID   Numeric Zotero user library ID
    GDRIVE_PAPERS_PATH  Local path to the GDrive papers folder
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

from hydrolitagent.literature.download_pdf import _title_key, verify_pdf
from hydrolitagent.literature.zotero_sync import (
    _copy_to_gdrive,
    _create_attachment,
    get_gdrive_papers_path,
    get_zotero_client,
)

#: Zotero item types this entry point knows how to fill sensibly.
ITEM_TYPES = (
    "report",
    "preprint",
    "journalArticle",
    "conferencePaper",
    "bookSection",
    "book",
    "document",
    "thesis",
)

#: ``/Title`` values PDF producers write when they have no real title.
_PLACEHOLDER_TITLE = re.compile(
    r"^(untitled|no title|microsoft (word|powerpoint)\s*-|slide \d+|"
    r"presentation\d*|document\d*|paper\.(dvi|tex|pdf)|.*\.(dvi|tex|docx?|pptx?)|"
    r"latex|xdvipdfmx.*)$",
    re.IGNORECASE,
)

_CJK = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")

#: Front-matter lines that are labels, not the title.
_LEADING_LABELS = re.compile(
    r"^(preprint|article|research article|review|technical report|report|"
    r"letter|comment|perspective|contents lists.*|abstract)\b[:\s]*",
    re.IGNORECASE,
)


def _clean_title(text: str) -> str:
    """Collapse whitespace and drop a label prefix ("Preprint", "Article")."""
    flat = " ".join((text or "").split())
    return _LEADING_LABELS.sub("", flat).strip(" .;,-")


def extract_title(pdf_path: str | Path) -> str:
    """Best-effort title from PDF metadata, then from the first text line.

    Returns ``""`` when nothing trustworthy is found — the caller should then be
    asked for ``--pdf-title`` rather than storing a placeholder.
    """
    try:
        from pypdf import PdfReader
    except ImportError:  # pragma: no cover - pypdf is a hard dependency
        return ""

    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return ""

    raw = ((reader.metadata or {}).get("/Title") or "").strip()
    if raw and not _PLACEHOLDER_TITLE.match(raw):
        cleaned = _clean_title(raw)
        if len(cleaned) >= 8:
            return cleaned

    try:
        page_text = reader.pages[0].extract_text() or ""
    except Exception:
        return ""
    for line in (ln.strip() for ln in page_text.splitlines()):
        if len(line) < 8 or _PLACEHOLDER_TITLE.match(line):
            continue
        # Skip running heads, author lines and affiliations: a title line has
        # more words than a name list and no e-mail/@ marker.
        if "@" in line or line.lower().startswith(("doi", "http", "arxiv")):
            continue
        cleaned = _clean_title(line)
        if len(cleaned) >= 8:
            return cleaned
    return ""


def slug_from_title(title: str, max_len: int = 60) -> str:
    """Filesystem-safe filename stem for a title.

    Non-Latin titles (CJK and friends) leave no ASCII behind, so fall back to a
    short content hash instead of an empty stem.
    """
    ascii_part = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if len(ascii_part) >= 3:
        return ascii_part[:max_len].strip("-")
    return "paper-" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:12]


def find_by_title(zot, title: str) -> str | None:
    """Return the key of an item whose title matches exactly, else ``None``."""
    target = _title_key(title)
    if not target:
        return None
    try:
        hits = zot.items(q=title[:120], qmode="titleCreatorYear", limit=25)
    except Exception:
        return None
    for hit in hits:
        data = hit.get("data") or {}
        if _title_key(data.get("title") or "") == target:
            return data.get("key")
    return None


def _type_specific_fields(item_type: str, *, venue, institution,
                          report_number) -> dict:
    """Map the generic CLI inputs onto the fields the item type actually has."""
    fields: dict[str, str] = {}
    if item_type == "report":
        if institution:
            fields["institution"] = institution
        if report_number:
            fields["reportNumber"] = report_number
        fields.setdefault("reportType", "Technical report")
    elif item_type == "preprint":
        if venue:
            fields["repository"] = venue
    elif item_type == "journalArticle":
        if venue:
            fields["publicationTitle"] = venue
    elif item_type == "conferencePaper":
        if venue:
            fields["proceedingsTitle"] = venue
    elif item_type in ("book", "bookSection", "document", "thesis"):
        if venue:
            fields["publisher"] = venue
    return fields


def add_local_pdf(
    pdf_path: str | Path,
    *,
    title: str | None = None,
    authors: list[str] | None = None,
    date: str | None = None,
    item_type: str = "report",
    venue: str | None = None,
    abstract: str | None = None,
    url: str | None = None,
    institution: str | None = None,
    report_number: str | None = None,
    tags: list[str] | None = None,
    filename: str | None = None,
    notes: str | None = None,
    allow_duplicate: bool = False,
    dry_run: bool = False,
) -> dict:
    """Create a Zotero item + linked_file attachment for a DOI-less PDF.

    ``title`` defaults to what :func:`extract_title` reads from the PDF;
    ``authors`` are stored as single-field names (``{"name": "钟德钰"}``), which
    keeps CJK and consortium names intact instead of inventing a first/last
    split.

    ``allow_duplicate`` skips the title check. It exists for the case where the
    library already holds a *different* record under the same title — typically
    a ``blogPost`` saved from the project page, which shares the paper's title
    but is not the paper.

    Returns a result dict with ``ok``/``action``/``zotero_key`` ... Raises
    ``ValueError`` for invalid input (bad PDF, unknown item type, no title).
    """
    pdf = Path(pdf_path)
    if not pdf.exists():
        raise ValueError(f"PDF not found: {pdf}")
    if item_type not in ITEM_TYPES:
        raise ValueError(
            f"unknown item type {item_type!r}; choose one of {', '.join(ITEM_TYPES)}"
        )
    verify_pdf(pdf)  # raises ValueError when the file is not a usable PDF

    resolved_title = _clean_title(title or "") or extract_title(pdf)
    if not resolved_title:
        raise ValueError(
            "could not read a title from the PDF; pass --pdf-title explicitly"
        )

    gdrive_dir = get_gdrive_papers_path()
    dest_name = filename or f"{slug_from_title(resolved_title)}.pdf"
    creators = [{"creatorType": "author", "name": n.strip()}
                for n in (authors or []) if n and n.strip()]
    tag_list = [{"tag": t.strip()} for t in (tags or []) if t and t.strip()]

    result: dict = {
        "ok": True,
        "action": "created",
        "title": resolved_title,
        "item_type": item_type,
        "gdrive_path": str(Path(gdrive_dir) / dest_name),
    }

    if dry_run:
        result["action"] = "dry-run"
        result["creators"] = len(creators)
        return result

    zot = get_zotero_client()
    if not allow_duplicate:
        existing = find_by_title(zot, resolved_title)
        if existing:
            result.update({"action": "existing", "zotero_key": existing})
            return result

    template = zot.item_template(item_type)
    template.update({
        "title": resolved_title,
        "creators": creators,
        "abstractNote": abstract or "",
        "extra": notes or "",
    })
    if date:
        template["date"] = date
    if url:
        template["url"] = url
    if tag_list:
        template["tags"] = tag_list
    if _CJK.search(resolved_title):
        template["language"] = "zh-CN"
    template.update(_type_specific_fields(
        item_type, venue=venue, institution=institution,
        report_number=report_number))

    gdrive_path = _copy_to_gdrive(pdf, gdrive_dir, dest_name)
    result["gdrive_path"] = str(gdrive_path)

    response = zot.create_items([template])
    created = response.get("success", {})
    if not created:
        raise ValueError(f"Zotero rejected the item: {response.get('failed')}")
    parent_key = list(created.values())[0]

    attachment_key = _create_attachment(zot, parent_key, dest_name)
    result.update({"zotero_key": parent_key, "attachment_key": attachment_key})
    return result


def main(argv: list[str] | None = None) -> int:
    """Minimal standalone entry point (the download CLI is the main path)."""
    import argparse
    import json

    parser = argparse.ArgumentParser(
        description="Add a DOI-less local PDF to Zotero as a report/preprint.")
    parser.add_argument("pdf")
    parser.add_argument("--title")
    parser.add_argument("--authors", help="semicolon separated")
    parser.add_argument("--date")
    parser.add_argument("--item-type", default="report", choices=ITEM_TYPES)
    parser.add_argument("--venue")
    parser.add_argument("--abstract")
    parser.add_argument("--url")
    parser.add_argument("--institution")
    parser.add_argument("--report-number")
    parser.add_argument("--tags", help="semicolon separated")
    parser.add_argument("--filename")
    parser.add_argument("--notes", help="free text to put in extra")
    parser.add_argument("--allow-duplicate", action="store_true",
                        help="create even when the title already exists")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    split = lambda s: [p for p in (s or "").split(";") if p.strip()]
    try:
        result = add_local_pdf(
            args.pdf,
            title=args.title,
            authors=split(args.authors),
            date=args.date,
            item_type=args.item_type,
            venue=args.venue,
            abstract=args.abstract,
            url=args.url,
            institution=args.institution,
            report_number=args.report_number,
            tags=split(args.tags),
            filename=args.filename,
            notes=args.notes,
            allow_duplicate=args.allow_duplicate,
            dry_run=args.dry_run,
        )
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"{result['action']}: {result['title']}")
        if result.get("zotero_key"):
            print(f"  key: {result['zotero_key']}")
        if result.get("gdrive_path"):
            print(f"  pdf: {result['gdrive_path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
