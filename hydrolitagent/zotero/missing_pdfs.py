"""List recent Zotero items that have no PDF attachment (and optionally fix them).

The recurring job is "a batch was just imported; some entries still lack a
PDF". One command answers that: scan items by ``dateAdded``, look at each
item's children, and report what is missing. ``--fix`` then runs the normal
download pipeline for entries that carry a DOI.

Usage::

    uv run python -m hydrolitagent.zotero.missing_pdfs --since 2026-11-25
    uv run python -m hydrolitagent.zotero.missing_pdfs --json --verify
    uv run python -m hydrolitagent.zotero.missing_pdfs --since 2026-11-25 --fix
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from hydrolitagent.literature.download_pdf import download_paper, verify_pdf
from hydrolitagent.literature.zotero_sync import (
    get_gdrive_papers_path,
    get_zotero_client,
)

PAGE_SIZE = 100
_MISSING = ("missing_pdf", "bad_pdf")


def _is_pdf_attachment(data: dict) -> bool:
    if data.get("itemType") != "attachment":
        return False
    ctype = (data.get("contentType") or "").lower()
    name = (data.get("filename") or data.get("title") or "").lower()
    return "pdf" in ctype or name.endswith(".pdf")


def _pdf_attachments(zot, key: str) -> list[dict]:
    out = []
    for child in zot.children(key):
        data = child.get("data") or {}
        if _is_pdf_attachment(data):
            out.append({
                "key": data.get("key", ""),
                "filename": data.get("filename") or data.get("title") or "",
            })
    return out


def _verify_pdfs(pdfs: list[dict], gdrive: Path | None) -> str:
    if gdrive is None:
        return "unverified"
    for pdf in pdfs:
        try:
            verify_pdf(gdrive / pdf["filename"])
        except (OSError, ValueError):
            return "bad_pdf"
    return "ok"


def find_missing_pdfs(*, since: str | None = None, limit: int | None = None,
                      verify: bool = False) -> list[dict]:
    """Return recent items with their PDF status, newest first.

    ``since`` (``YYYY-MM-DD``) stops the scan once ``dateAdded`` is older.
    ``verify`` checks the GDrive copies with ``verify_pdf`` and marks truncated
    files as ``bad_pdf`` instead of pretending they are fine.
    """
    zot = get_zotero_client()
    gdrive = None
    if verify:
        try:
            gdrive = get_gdrive_papers_path()
        except ValueError:
            gdrive = None

    rows: list[dict] = []
    start = 0
    while True:
        page = zot.top(sort="dateAdded", direction="desc",
                       limit=PAGE_SIZE, start=start)
        if not page:
            break
        for item in page:
            data = item.get("data") or {}
            if data.get("itemType") in ("note", "attachment"):
                continue  # top-level notes/attachments are not papers
            added = (data.get("dateAdded") or "")[:10]
            if since and added < since:
                return rows
            if limit is not None and len(rows) >= limit:
                return rows
            key = data.get("key", "")
            pdfs = _pdf_attachments(zot, key)
            if not pdfs:
                status = "missing_pdf"
            elif verify:
                status = _verify_pdfs(pdfs, gdrive)
            else:
                status = "ok"
            rows.append({
                "key": key,
                "title": data.get("title", ""),
                "dateAdded": added,
                "DOI": data.get("DOI", ""),
                "url": data.get("url", ""),
                "extra": data.get("extra", ""),
                "pdfs": pdfs,
                "status": status,
            })
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return rows


def _print_table(rows: list[dict]) -> None:
    for row in rows:
        marker = "OK " if row["status"] == "ok" else "!! "
        print(f"{marker}{row['key']}  {row['dateAdded']}  {row['title'][:70]}")
        if row["status"] != "ok":
            detail = row["DOI"] or row["url"] or row["extra"] or "(no DOI/url)"
            print(f"    {row['status']}: {detail}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="List recent Zotero items without a readable PDF attachment.",
    )
    parser.add_argument("--since", help="Only items added on/after this date (YYYY-MM-DD)")
    parser.add_argument("--limit", type=int, help="Stop after N items")
    parser.add_argument("--verify", action="store_true",
                        help="Check the GDrive copies with pypdf")
    parser.add_argument("--json", action="store_true", dest="json_out",
                        help="Machine-readable output")
    parser.add_argument("--out", type=Path,
                        help="Download directory for --fix (default: CLI default)")
    parser.add_argument("--cnki", action="store_true",
                        help="With --fix: allow the CNKI flow for chndoi records")
    parser.add_argument("--skip-existing", action="store_true",
                        help="With --fix: skip entries already in Zotero")
    parser.add_argument("--fix", action="store_true",
                        help="Run the download pipeline for entries that have a DOI "
                             "(overwrites a conflicting PDF, since the copy was "
                             "found unreadable or is missing)")
    args = parser.parse_args(argv)

    rows = find_missing_pdfs(since=args.since, limit=args.limit, verify=args.verify)
    missing = [r for r in rows if r["status"] in _MISSING]

    if args.json_out:
        print(json.dumps({
            "scanned": len(rows),
            "missing": len(missing),
            "items": missing,
        }, ensure_ascii=False, indent=2))
    else:
        _print_table(rows)
        print(f"\nscanned={len(rows)} missing={len(missing)}")

    if not args.fix:
        return 0

    fixed = failed = skipped = 0
    for row in missing:
        doi = (row.get("DOI") or "").strip()
        if not doi:
            skipped += 1
            print(f"SKIP {row['key']}: no DOI", file=sys.stderr)
            continue
        # An item already diagnosed as paywalled is left alone: re-running the
        # whole download flow for it only adds requests to publishers that
        # have already said no (and can get the session WAF-blocked).
        if "PDF: 不可用" in (row.get("extra") or ""):
            skipped += 1
            print(f"SKIP {row['key']}: PDF marked unavailable "
                  f"(PDF: 不可用) — remove that line from extra to retry",
                  file=sys.stderr)
            continue
        print(f"\n=== {row['key']} {doi}", flush=True)
        rc = download_paper(doi=doi, sync=True, replace=True,
                            out_dir=args.out, cnki=args.cnki,
                            skip_existing=args.skip_existing)
        if rc == 0:
            fixed += 1
        else:
            failed += 1
            print(f"FAILED {row['key']} (code {rc})", file=sys.stderr)
    print(f"\nfixed={fixed} failed={failed} skipped={skipped}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
