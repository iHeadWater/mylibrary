"""Download a paper PDF by DOI, arXiv id or OpenReview, with browser automation.

Thin CLI shell: the download logic lives in
``hydrolitagent/literature/download_pdf.py`` (curl-first sources, metadata,
setup check, orchestration) and ``hydrolitagent/literature/download_browser.py``
(paywalled publisher flows). This script only parses arguments and forwards to
``download_pdf.download_paper`` so the documented entry point keeps working with
the same flags and exit codes:

Usage:
  uv run python scripts/download_paper.py --doi 10.1029/2026GL125188
  uv run python scripts/download_paper.py --doi 10.1016/j.jhydrol.2026.136272 --sync
  uv run python scripts/download_paper.py --arxiv 2608.18495 --sync
  uv run python scripts/download_paper.py --doi 10.1038/s43017-026-00819-6 --resolve-only
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 包已并入 hydrolitagent，加仓库根即可导入（与 paper_input.py / paper_validate.py 同款薄壳）。
sys.path[:0] = [str(ROOT)]

from hydrolitagent.literature.download_pdf import (  # noqa: E402
    DEFAULT_OUT,
    download_paper,
    setup_check,
)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Download a paper PDF by DOI, arXiv id or OpenReview, with browser automation."
    )
    g = ap.add_mutually_exclusive_group(required=False)
    g.add_argument("--doi", help="Paper DOI, e.g. 10.1029/2026GL125188")
    g.add_argument("--arxiv", help="arXiv id, e.g. 2608.18495")
    g.add_argument("--title",
                   help="Paper title; resolved to a DOI via Crossref (refuses "
                        "ambiguous matches and lists the candidates instead)")
    g.add_argument("--openreview",
                   help="OpenReview forum URL or id; fetch official metadata/PDF "
                        "and create the profile's conferencePaper or journalArticle")
    g.add_argument("--sync-conference", type=Path,
                   help="CSV manifest (zotero_key,openreview_url) of existing "
                        "Zotero items to reconcile from OpenReview")
    g.add_argument("--verify-conference", type=Path,
                   help="Read-only verification of manifest items against "
                        "official OpenReview metadata and PDFs")
    g.add_argument("--missing-pdf", action="store_true",
                   help="List recent Zotero items that have no readable PDF "
                        "instead of downloading one paper")
    g.add_argument("--batch", type=Path,
                   help="File with one DOI / arXiv id / OpenReview URL / title "
                        "per line; each entry is downloaded in this process")
    g.add_argument("--add-from-pdf", type=Path, metavar="PDF",
                   help="Zotero-ingest a local PDF that has no DOI/arXiv id "
                        "(lab reports, company PDFs); metadata comes from the "
                        "file unless --pdf-* overrides are given")
    ap.add_argument("--attach", type=Path,
                    help="Attach this local PDF to the item for --doi instead "
                         "of downloading anything")
    # Metadata overrides for --add-from-pdf (a PDF-only source has no registry
    # record to read these from).
    ap.add_argument("--pdf-title", help="With --add-from-pdf: item title")
    ap.add_argument("--pdf-authors",
                    help="With --add-from-pdf: authors, semicolon separated "
                         "(stored as single-field names)")
    ap.add_argument("--pdf-date", help="With --add-from-pdf: date, e.g. 2026-11-24")
    ap.add_argument("--pdf-item-type", default="report",
                    help="With --add-from-pdf: Zotero item type (default report)")
    ap.add_argument("--pdf-venue",
                    help="With --add-from-pdf: repository / journal / publisher")
    ap.add_argument("--pdf-abstract", help="With --add-from-pdf: abstract text")
    ap.add_argument("--pdf-institution",
                    help="With --add-from-pdf: institution (report items)")
    ap.add_argument("--pdf-report-number",
                    help="With --add-from-pdf: report number, e.g. AGL-TR-2026-04")
    ap.add_argument("--pdf-tags",
                    help="With --add-from-pdf: tags, semicolon separated")
    ap.add_argument("--pdf-filename",
                    help="With --add-from-pdf: filename to use in GDrive")
    ap.add_argument("--pdf-allow-duplicate", action="store_true",
                    help="With --add-from-pdf: create the item even when an "
                         "item with the same title exists (e.g. a blogPost "
                         "saved from the project page)")
    ap.add_argument("--pdf-source-url",
                    help="With --add-from-pdf: source URL recorded on the item")
    ap.add_argument("--dry-run", action="store_true",
                    help="With --add-from-pdf or --sync-conference: preview, write nothing")
    ap.add_argument("--cnki", action="store_true",
                    help="Download through the logged-in browser session "
                         "(CNKI article page → download control)")
    ap.add_argument("--since",
                    help="With --missing-pdf: only items added on/after YYYY-MM-DD")
    ap.add_argument("--limit", type=int,
                    help="With --missing-pdf: stop after N items")
    ap.add_argument("--json", action="store_true",
                   help="With --missing-pdf, --sync-conference or --verify-conference: "
                        "machine-readable output")
    ap.add_argument("--verify", action="store_true",
                    help="With --missing-pdf: check the GDrive copies with pypdf")
    ap.add_argument("--fix", action="store_true",
                    help="With --missing-pdf: run the download pipeline for "
                         "entries that carry a DOI")
    ap.add_argument("--setup-check", action="store_true",
                    help="Verify .env / Zotero API / GDrive dir, print next steps")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output directory")
    ap.add_argument("--resolve-only", action="store_true",
                    help="With --doi, --title or --openreview: show metadata and exit")
    ap.add_argument("--sync", action="store_true", help="Sync to Zotero after download")
    ap.add_argument("--landing-url",
                    help="Publisher article page, for DOI resolvers that fail "
                         "(CNKI-registered Chinese journals)")
    ap.add_argument("--pdf-url",
                    help="Direct PDF URL, for CNKI-registered Chinese journals "
                         "whose article page cannot be parsed")
    ap.add_argument("--replace", action="store_true",
                    help="With --sync: overwrite the GDrive PDF when the "
                         "existing attachment is a different version")
    ap.add_argument("--refresh-pdf", action="store_true",
                    help="With OpenReview: re-fetch the official PDF, compare "
                         "SHA-256, and explicitly replace the single stale attachment")
    ap.add_argument("--check-pdf", action="store_true",
                    help="With --verify-conference: fetch current official PDFs "
                         "and compare SHA-256 without changing Zotero")
    ap.add_argument("--skip-existing", action="store_true",
                    help="With --sync: skip the DOI entirely when it is already "
                         "in Zotero (default attaches/updates)")
    return ap


_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_DOI_IN_TEXT = re.compile(r"10\.\d{4,9}/[^\s]+")
_ARXIV_RE = re.compile(r"^(?:arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?$", re.IGNORECASE)


def _read_batch_lines(path: Path) -> list[str]:
    """Decode a batch list as UTF-8 (BOM tolerated) or GBK, whichever fits."""
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding).splitlines()
        except UnicodeDecodeError:
            continue
    raise ValueError(f"cannot decode batch list: {path}")


def _classify_target(line: str) -> dict:
    """Turn one batch line into download_paper kwargs (DOI → arXiv → title)."""
    text = line.strip()
    if re.search(r"openreview\.net/(?:forum|pdf)\?", text, re.IGNORECASE) \
            or text.lower().startswith("openreview:"):
        from hydrolitagent.literature.conference_papers import parse_forum_id
        return {"openreview": parse_forum_id(text)}
    if text.lower().startswith(("http", "doi:")):
        match = _DOI_IN_TEXT.search(text)
        if match:
            return {"doi": match.group(0).rstrip(".,;)]}")}
    doi = text.rstrip(".,;")
    if _DOI_RE.match(doi):
        return {"doi": doi}
    match = _ARXIV_RE.match(text)
    if match:
        # arXiv versions are not part of the DOI; drop the vN suffix.
        return {"arxiv": match.group(1)}
    return {"title": text}


def _run_batch(path: Path, args) -> int:
    entries: list[tuple[str, dict]] = []
    for raw in _read_batch_lines(path):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append((line, _classify_target(line)))

    or_ids = [kw["openreview"] for _, kw in entries if "openreview" in kw]
    fetched = None
    or_error = ""
    or_library = None
    if or_ids:
        from hydrolitagent.literature import conference_papers
        try:
            fetched = conference_papers.fetch_openreview(
                or_ids, out_dir=args.out, refresh_pdfs=args.refresh_pdf)
        except Exception as e:
            or_error = str(e)
            print(f"OpenReview prefetch failed: {e}", file=sys.stderr, flush=True)
        if args.sync and not or_error:
            try:
                from hydrolitagent.literature.zotero_sync import get_zotero_client
                or_library = conference_papers.ConferenceLibraryIndex.from_zotero(
                    get_zotero_client())
            except Exception as e:
                or_error = str(e)
                print(f"OpenReview library snapshot failed: {e}",
                      file=sys.stderr, flush=True)

    ok = failed = 0
    for line, kw in entries:
        print(f"=== {line}", flush=True)
        if "openreview" in kw:
            from hydrolitagent.literature import conference_papers
            if or_error:
                rc = 1
            else:
                rc = conference_papers.ingest_openreview(
                    kw["openreview"],
                    out_dir=args.out,
                    sync=args.sync,
                    replace=args.replace,
                    skip_existing=args.skip_existing,
                    fetched=fetched,
                    library=or_library,
                    refresh_pdf=args.refresh_pdf,
                )
        else:
            rc = download_paper(
                **kw,
                out_dir=args.out,
                sync=args.sync,
                replace=args.replace,
                skip_existing=args.skip_existing,
                cnki=args.cnki,
            )
            if args.sync:
                # DOI/arXiv work may have created or changed items in this
                # mixed batch; do not reuse the pre-batch OpenReview snapshot.
                or_library = None
        if rc == 0:
            ok += 1
        else:
            failed += 1
            print(f"FAILED: {line} (code {rc})", file=sys.stderr)
    print(f"\ndone: ok={ok} failed={failed}")
    return 0 if failed == 0 else 1


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    # Never silently discard a read-only request on a path that may write.
    if args.dry_run and not (args.add_from_pdf or args.sync_conference):
        ap.error("--dry-run requires --add-from-pdf or --sync-conference")
    if args.resolve_only and (args.attach or not (args.doi or args.title or args.openreview)):
        ap.error("--resolve-only requires --doi, --title or --openreview without --attach")
    if args.check_pdf and not args.verify_conference:
        ap.error("--check-pdf requires --verify-conference")

    if args.setup_check:
        return setup_check()
    if args.verify_conference:
        from hydrolitagent.literature import download_pdf as download_pdf_module
        from hydrolitagent.literature import conference_papers

        download_pdf_module._ensure_utf8_stdio()
        return conference_papers.verify_conference_manifest(
            args.verify_conference, check_pdf=args.check_pdf,
            json_output=args.json)
    if args.sync_conference:
        from hydrolitagent.literature import download_pdf as download_pdf_module
        from hydrolitagent.literature import conference_papers

        download_pdf_module._ensure_utf8_stdio()
        return conference_papers.sync_conference_manifest(
            args.sync_conference, dry_run=args.dry_run,
            refresh_pdf=args.refresh_pdf, json_output=args.json)
    if args.add_from_pdf:
        from hydrolitagent.literature import download_pdf as download_pdf_module
        from hydrolitagent.literature.local_pdf import add_local_pdf

        download_pdf_module._ensure_utf8_stdio()
        split = lambda s: [p for p in (s or "").split(";") if p.strip()]
        try:
            result = add_local_pdf(
                args.add_from_pdf,
                title=args.pdf_title,
                authors=split(args.pdf_authors),
                date=args.pdf_date,
                item_type=args.pdf_item_type,
                venue=args.pdf_venue,
                abstract=args.pdf_abstract,
                institution=args.pdf_institution,
                report_number=args.pdf_report_number,
                tags=split(args.pdf_tags),
                filename=args.pdf_filename,
                url=args.pdf_source_url,
                allow_duplicate=args.pdf_allow_duplicate,
                dry_run=args.dry_run,
            )
        except ValueError as e:
            print(f"FAILED: {e}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        elif result["action"] == "existing":
            print(f"OK — already in Zotero as {result['zotero_key']}")
        elif result["action"] == "dry-run":
            print(f"[dry-run] {result['title']}")
            print(f"  type: {result['item_type']} | creators: {result['creators']}")
            print(f"  pdf would land at: {result['gdrive_path']}")
        else:
            print("OK — Zotero item created")
            print(f"  Key:        {result['zotero_key']}")
            print(f"  Title:      {result['title']}")
            print(f"  Attachment: {result['attachment_key']} "
                  f"(linked_file -> {Path(result['gdrive_path']).name})")
        return 0
    if args.attach:
        if not args.doi:
            ap.error("--attach requires --doi")
        from hydrolitagent.literature import download_pdf as download_pdf_module
        from hydrolitagent.literature.zotero_sync import sync_pdf

        download_pdf_module._ensure_utf8_stdio()
        rc = sync_pdf(args.attach, args.doi, replace=args.replace,
                      skip_existing=args.skip_existing)
        if rc:
            print(f"FAILED: Zotero sync failed (code {rc})", file=sys.stderr)
            return 3
        return 0
    if args.batch:
        return _run_batch(args.batch, args)
    if args.missing_pdf:
        from hydrolitagent.zotero.missing_pdfs import main as missing_main

        missing_argv = []
        if args.since:
            missing_argv += ["--since", args.since]
        if args.limit:
            missing_argv += ["--limit", str(args.limit)]
        if args.json:
            missing_argv.append("--json")
        if args.verify:
            missing_argv.append("--verify")
        if args.out:
            missing_argv += ["--out", str(args.out)]
        if args.cnki:
            missing_argv.append("--cnki")
        if args.skip_existing:
            missing_argv.append("--skip-existing")
        if args.fix:
            missing_argv.append("--fix")
        return missing_main(missing_argv)
    if not (args.doi or args.arxiv or args.title or args.openreview):
        ap.error("one of --doi / --arxiv / --title / --missing-pdf / --openreview / "
                 "--sync-conference / --verify-conference / --setup-check is required")

    return download_paper(
        doi=args.doi,
        arxiv=args.arxiv,
        out_dir=args.out,
        sync=args.sync,
        resolve_only=args.resolve_only,
        title=args.title,
        landing_url=args.landing_url,
        pdf_url=args.pdf_url,
        replace=args.replace,
        skip_existing=args.skip_existing,
        cnki=args.cnki,
        openreview=args.openreview,
        refresh_pdf=args.refresh_pdf,
    )


if __name__ == "__main__":
    sys.exit(main())
