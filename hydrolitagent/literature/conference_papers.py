#!/usr/bin/env python3
"""OpenReview conference-paper ingestion and Zotero conference metadata sync.

Two reusable entry points live here:

- :func:`ingest_openreview` — fetch one paper's official OpenReview note/PDF
  and create (or update) its Zotero ``conferencePaper`` item.
- :func:`sync_conference_manifest` — walk a CSV manifest of existing Zotero
  keys and reconcile their conference metadata from OpenReview (idempotent;
  ``dry_run`` available).  Child attachments/notes are never touched.

All field construction is pure (:func:`record_from_note`,
:func:`build_conference_item_data`, :func:`apply_conference_fields`) so it can
be tested without Zotero or the network.

Metadata source: OpenReview API v2 (``/notes?id=<forum>``).  The public API is
fronted by a Cloudflare Turnstile challenge; in testing it cleared only in a
visible stealth-Chrome window.  One Playwright context is kept for the whole
fetch so a batch pays the challenge at most once.
"""

from __future__ import annotations

import asyncio
import csv
import html
import json
import re
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from hydrolitagent._config import PROJECT_ROOT, load_toml

OPENREVIEW_API = "https://api2.openreview.net/notes"
OPENREVIEW_FORUM = "https://openreview.net/forum"
OPENREVIEW_PDF = "https://openreview.net/pdf"
OPENREVIEW_BROWSER_TIMEOUT_S = 120.0
OPENREVIEW_API_TIMEOUT_MS = 30_000
OPENREVIEW_PDF_TIMEOUT_MS = 120_000
OPENREVIEW_RETRY_DELAYS_S = (2.0, 5.0, 10.0, 20.0, 40.0)
OPENREVIEW_PDF_DELAY_S = 1.0

DEFAULT_PROFILES_PATH = PROJECT_ROOT / "configs" / "conference_profiles.toml"

#: Zotero's conferencePaper fields (from ``item_template("conferencePaper")``)
#: plus the system keys carried by a fetched item.  Used to strip preprint-only
#: fields such as ``genre``/``repository``/``archiveID`` when changing type.
CONFERENCE_ITEM_FIELDS = frozenset({
    "itemType", "title", "creators", "abstractNote", "proceedingsTitle",
    "conferenceName", "publisher", "place", "date", "eventPlace", "volume",
    "issue", "numberOfVolumes", "pages", "series", "seriesNumber", "DOI",
    "ISBN", "citationKey", "url", "accessDate", "ISSN", "archive",
    "archiveLocation", "shortTitle", "language", "libraryCatalog",
    "callNumber", "rights", "extra", "tags", "collections", "relations",
})
SYSTEM_ITEM_FIELDS = frozenset({"key", "version", "dateAdded", "dateModified"})

#: Preprint fields whose values are worth keeping as provenance in ``extra``
#: before the field itself is dropped by the itemType change.
_PROVENANCE_FIELDS = ("genre", "repository", "archiveID")


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConferenceProfile:
    """Curated venue metadata for one OpenReview venue prefix."""

    key: str
    short_name: str = ""
    proceedings_title: str = ""
    conference_name: str = ""
    publisher: str = ""
    date: str = ""


@dataclass(frozen=True)
class ConferenceRecord:
    """Normalized metadata from an accepted OpenReview conference note."""

    forum: str
    title: str
    authors: tuple[str, ...]
    abstract: str
    venue: str
    venueid: str
    bibtex: str
    pdf_url: str
    year: str = ""
    booktitle: str = ""

    @property
    def url(self) -> str:
        return f"{OPENREVIEW_FORUM}?id={self.forum}"


@dataclass
class OpenReviewFetchResult:
    """What one OpenReview browser session fetched."""

    records: dict[str, ConferenceRecord]
    pdf_paths: dict[str, Path]


class OpenReviewError(RuntimeError):
    """OpenReview fetch failed (challenge, missing note, bad PDF)."""


# ---------------------------------------------------------------------------
# Pure parsing / field construction
# ---------------------------------------------------------------------------


def parse_forum_id(value: str) -> str:
    """Accept a forum/pdf URL, ``openreview:<id>`` or a bare forum id."""
    text = (value or "").strip()
    if not text:
        raise ValueError("empty OpenReview id")
    match = re.search(r"openreview\.net/(?:forum|pdf)\?[^\s#]*\bid=([A-Za-z0-9_-]+)",
                      text, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.fullmatch(r"(?:openreview:\s*)?([A-Za-z0-9_-]+)", text, re.IGNORECASE)
    if match:
        return match.group(1)
    raise ValueError(f"not an OpenReview forum URL or id: {value!r}")


def _content_value(content: Mapping[str, Any], key: str) -> Any:
    raw = content.get(key)
    if isinstance(raw, dict) and "value" in raw:
        return raw["value"]
    return raw


def clean_openreview_title(text: str) -> str:
    """Undo OpenReview's title quirks (HTML entities, escaped TeX line breaks)."""
    text = html.unescape(text or "")
    # OpenReview stores a literal ``\\\\`` for a title line break; keep single
    # backslashes (TeX commands inside math) intact.
    text = re.sub(r"\\{2,}\s*", " ", text)
    return " ".join(text.split())


def _bibtex_field(bibtex: str, name: str) -> str:
    """Extract one braced/quoted field from a BibTeX record."""
    if not bibtex:
        return ""
    match = re.search(rf"(?<![A-Za-z]){re.escape(name)}\s*=\s*", bibtex, re.IGNORECASE)
    if not match:
        return ""
    i = match.end()
    if i >= len(bibtex):
        return ""
    if bibtex[i] == "{":
        depth = 0
        for j in range(i, len(bibtex)):
            if bibtex[j] == "{":
                depth += 1
            elif bibtex[j] == "}":
                depth -= 1
                if depth == 0:
                    return " ".join(bibtex[i + 1:j].split())
        return ""
    if bibtex[i] == '"':
        end = bibtex.find('"', i + 1)
        if end > i:
            return " ".join(bibtex[i + 1:end].split())
        return ""
    # Bare value (e.g. year = 2026)
    bare = re.match(r"[^,\n]+", bibtex[i:])
    return " ".join(bare.group(0).split()) if bare else ""


def record_from_note(note: Mapping[str, Any]) -> ConferenceRecord:
    """Turn an OpenReview API note into a :class:`ConferenceRecord`."""
    if not isinstance(note, Mapping):
        raise ValueError("OpenReview note is not an object")
    content = note.get("content") or {}
    if not isinstance(content, Mapping):
        raise ValueError("OpenReview note has no content object")

    forum = str(note.get("forum") or note.get("id") or "").strip()
    title = clean_openreview_title(str(_content_value(content, "title") or ""))
    if not forum or not title:
        raise ValueError("OpenReview note is missing forum id or title")

    venue = str(_content_value(content, "venue") or "").strip()
    venueid = str(_content_value(content, "venueid") or "").strip()
    if not venue or re.search(r"\b(submitted|withdrawn|rejected)\b", venue, re.IGNORECASE):
        raise ValueError(f"OpenReview record {forum} is not an accepted venue (venue={venue!r})")

    raw_authors = _content_value(content, "authors") or []
    if isinstance(raw_authors, str):
        raw_authors = [raw_authors]
    authors = tuple(str(name).strip() for name in raw_authors if str(name).strip())
    abstract = str(_content_value(content, "abstract") or "").strip()
    bibtex = str(_content_value(content, "_bibtex") or "")
    raw_pdf = str(_content_value(content, "pdf") or "")
    if raw_pdf.startswith("/"):
        pdf_url = "https://openreview.net" + raw_pdf
    elif raw_pdf.startswith("http"):
        pdf_url = raw_pdf
    else:
        pdf_url = f"{OPENREVIEW_PDF}?id={urllib.parse.quote(forum)}"

    booktitle = _bibtex_field(bibtex, "booktitle")
    year = _bibtex_field(bibtex, "year")
    if not re.fullmatch(r"(?:19|20)\d{2}", year):
        year_match = re.search(r"\b(?:19|20)\d{2}\b", venue)
        year = year_match.group(0) if year_match else ""

    return ConferenceRecord(
        forum=forum,
        title=title,
        authors=authors,
        abstract=abstract,
        venue=venue,
        venueid=venueid,
        bibtex=bibtex,
        pdf_url=pdf_url,
        year=year,
        booktitle=booktitle,
    )


def load_conference_profiles(path: str | Path | None = None) -> dict[str, ConferenceProfile]:
    """Load ``configs/conference_profiles.toml`` -> {venue_prefix: profile}."""
    config_path = Path(path) if path is not None else DEFAULT_PROFILES_PATH
    if not config_path.exists():
        return {}
    raw = load_toml(config_path)
    entries = raw.get("profiles", raw)
    profiles: dict[str, ConferenceProfile] = {}
    if not isinstance(entries, Mapping):
        return profiles
    for key, values in entries.items():
        if not isinstance(values, Mapping):
            continue
        profiles[str(key)] = ConferenceProfile(
            key=str(key),
            short_name=str(values.get("short_name") or ""),
            proceedings_title=str(values.get("proceedings_title") or ""),
            conference_name=str(values.get("conference_name") or ""),
            publisher=str(values.get("publisher") or ""),
            date=str(values.get("date") or ""),
        )
    return profiles


def find_profile(venueid: str, profiles: Mapping[str, ConferenceProfile]) -> ConferenceProfile | None:
    """Longest matching venueid prefix wins (``NeurIPS.cc/2026`` covers tracks)."""
    if not venueid:
        return None
    for key in sorted(profiles, key=len, reverse=True):
        if venueid == key or venueid.startswith(key + "/"):
            return profiles[key]
    return None


def _venue_label(record: ConferenceRecord, profile: ConferenceProfile | None) -> str:
    """``NeurIPS 2026 Evaluations... spotlight`` -> ``Evaluations..., Spotlight``."""
    short = (profile.short_name if profile else "") or ""
    venue = record.venue.strip()
    suffix = ""
    if short and venue.lower().startswith(short.lower()):
        suffix = venue[len(short):].strip(" :-")
    if not short:
        return venue
    if not suffix:
        return short
    words = suffix.split()
    if words and words[-1].lower() in ("oral", "spotlight", "poster"):
        base = " ".join(words[:-1])
        role = words[-1].capitalize()
        label = f"{base}, {role}" if base else role
    else:
        label = suffix
    return f"{short} ({label})"


def published_line(record: ConferenceRecord, profile: ConferenceProfile | None) -> str:
    """The human-readable venue line written to Zotero ``extra``."""
    return "Published at " + _venue_label(record, profile)


def _merge_extra(old: Mapping[str, Any] | None, record: ConferenceRecord,
                 profile: ConferenceProfile | None) -> str:
    old_extra = (old or {}).get("extra") or ""
    existing = [line.strip() for line in old_extra.splitlines() if line.strip()]
    # Managed lines are rewritten.  ``Published at ...`` is the repo's existing
    # convention; an older venue line is superseded, not duplicated.
    others = [line for line in existing
              if not line.startswith("Published at ")
              and not re.match(r"^openreview\s*:", line, re.IGNORECASE)]

    # When converting a preprint, preserve values of fields that conferencePaper
    # does not have.  Keep an already-present ``key: value`` line untouched.
    if old:
        for field in _PROVENANCE_FIELDS:
            value = old.get(field)
            if not isinstance(value, str) or not value.strip():
                continue
            prefix = re.compile(rf"^{re.escape(field)}\s*:", re.IGNORECASE)
            if not any(prefix.match(line) for line in others):
                others.append(f"{field}: {value.strip()}")

    return "\n".join([published_line(record, profile), *others,
                      f"openreview: {record.forum}"])


def _scalar_fields(record: ConferenceRecord,
                   profile: ConferenceProfile | None) -> dict[str, str]:
    date = (profile.date if profile and profile.date else record.year) or ""
    proceedings = (profile.proceedings_title if profile and profile.proceedings_title
                   else record.booktitle or record.venue)
    conference = (profile.conference_name if profile and profile.conference_name
                  else record.booktitle or record.venue)
    fields: dict[str, str] = {
        "itemType": "conferencePaper",
        "title": record.title,
        "abstractNote": record.abstract,
        "date": date,
        "proceedingsTitle": proceedings,
        "conferenceName": conference,
        "url": record.url,
        "language": "en",
    }
    if profile and profile.publisher:
        fields["publisher"] = profile.publisher
    return fields


def _creators_from_record(record: ConferenceRecord) -> list[dict[str, str]]:
    # One-field names: never guess how to split a display name (Chinese names,
    # compound surnames, consortium authors).
    return [{"creatorType": "author", "name": name} for name in record.authors]


def build_conference_item_data(record: ConferenceRecord,
                               profile: ConferenceProfile | None = None) -> dict[str, Any]:
    """Zotero data for a brand-new conferencePaper (no key/version)."""
    data: dict[str, Any] = dict(_scalar_fields(record, profile))
    if record.authors:
        data["creators"] = _creators_from_record(record)
    data["extra"] = _merge_extra(None, record, profile)
    return data


def _norm_title(text: str) -> str:
    return re.sub(r"[\W_]+", " ", (text or "").lower(), flags=re.UNICODE).strip()


def apply_conference_fields(old: Mapping[str, Any], record: ConferenceRecord,
                            profile: ConferenceProfile | None = None) -> dict[str, Any]:
    """Return ``old`` upgraded to a conferencePaper with official venue fields.

    Existing creators/abstract/DOI/tags are preserved (only gap-filled from the
    OpenReview record).  A title whose normalized form already matches the
    official title is left byte-for-byte alone (keeps en-dashes/capitalization
    from a curated item); a materially different title is replaced.
    """
    new: dict[str, Any] = {
        key: value for key, value in old.items()
        if key in CONFERENCE_ITEM_FIELDS or key in SYSTEM_ITEM_FIELDS
    }
    scalar = _scalar_fields(record, profile)
    new["itemType"] = "conferencePaper"
    if not old.get("title") or _norm_title(str(old.get("title") or "")) != _norm_title(record.title):
        new["title"] = record.title
    for key in ("date", "proceedingsTitle", "conferenceName", "publisher", "url", "language"):
        value = scalar.get(key)
        if value:
            new[key] = value
    if not new.get("creators") and record.authors:
        new["creators"] = _creators_from_record(record)
    if not str(new.get("abstractNote") or "").strip() and record.abstract:
        new["abstractNote"] = record.abstract
    new["extra"] = _merge_extra(old, record, profile)
    return new


# ---------------------------------------------------------------------------
# OpenReview fetch (Playwright, one context per call)
# ---------------------------------------------------------------------------


def _is_pdf_bytes(body: bytes) -> bool:
    return body[:5] == b"%PDF-" and b"%%EOF" in body[-8192:]


async def _get_note(ctx, forum: str, *, log: Callable[[str], None]) -> dict[str, Any]:
    """GET one /notes?id= note, backing off on 429 and flagging 403 challenges."""
    url = f"{OPENREVIEW_API}?id={urllib.parse.quote(forum)}"
    for attempt in range(len(OPENREVIEW_RETRY_DELAYS_S) + 1):
        resp = await ctx.request.get(url, timeout=OPENREVIEW_API_TIMEOUT_MS)
        if resp.status == 200:
            try:
                data = await resp.json()
            except Exception as exc:
                raise OpenReviewError(f"OpenReview returned non-JSON for {forum}: {exc}") from exc
            notes = data.get("notes") or []
            if not notes:
                raise OpenReviewError(f"OpenReview note not found: {forum}")
            # Prefer the forum's own note (not a reply) when several are returned.
            for note in notes:
                if str(note.get("id") or "") == forum:
                    return note
            return notes[0]
        if resp.status == 429:
            if attempt < len(OPENREVIEW_RETRY_DELAYS_S):
                delay = _retry_delay(resp.headers, attempt)
                log(f"  OpenReview rate limit (429) for {forum}; waiting {delay:.0f}s")
                await asyncio.sleep(delay)
                continue
            raise OpenReviewError(f"OpenReview rate limit persisted for {forum}")
        if resp.status == 403:
            raise OpenReviewError(
                f"OpenReview challenge still active for {forum}; complete the browser check and retry")
        text = (await resp.text())[:160].replace("\n", " ")
        raise OpenReviewError(f"OpenReview returned HTTP {resp.status} for {forum}: {text}")
    raise OpenReviewError(f"OpenReview request failed for {forum}")


def _retry_delay(headers: Mapping[str, str], attempt: int) -> float:
    raw = headers.get("retry-after") or headers.get("Retry-After") or ""
    try:
        return max(float(raw), 1.0)
    except (TypeError, ValueError):
        return OPENREVIEW_RETRY_DELAYS_S[min(attempt, len(OPENREVIEW_RETRY_DELAYS_S) - 1)]


async def _wait_for_openreview(page, forum: str,
                               timeout_s: float = OPENREVIEW_BROWSER_TIMEOUT_S) -> bool:
    """Warm the session by visiting a forum page until Turnstile clears."""
    deadline = time.monotonic() + timeout_s
    await page.goto(f"{OPENREVIEW_FORUM}?id={forum}", wait_until="domcontentloaded", timeout=60_000)
    while time.monotonic() < deadline:
        try:
            title = (await page.title() or "").lower()
            url = page.url or ""
        except Exception:
            title, url = "", ""
        if "openreview.net/forum" in url and "/challenge" not in url and "verifying your browser" not in title:
            return True
        await asyncio.sleep(1.5)
    return False


async def _fetch_openreview_async(
    forum_ids: Sequence[str],
    pdf_dests: Mapping[str, Path] | None,
    *,
    log: Callable[[str], None],
    headless: bool,
    timeout_s: float,
) -> OpenReviewFetchResult:
    from playwright.async_api import async_playwright

    from hydrolitagent.literature.download_browser import launch_stealth

    downloads_dir = (Path(pdf_dests[next(iter(pdf_dests))]).parent if pdf_dests
                     else Path(tempfile.gettempdir()) / "mylibrary-openreview")
    downloads_dir.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        ctx = await launch_stealth(pw, downloads_dir, headless=headless)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            if not await _wait_for_openreview(page, forum_ids[0], timeout_s=timeout_s):
                raise OpenReviewError(
                    "OpenReview browser verification did not clear; complete it in the visible "
                    "window (or rerun) and retry")
            notes: dict[str, dict[str, Any]] = {}
            for index, forum in enumerate(forum_ids, 1):
                notes[forum] = await _get_note(ctx, forum, log=log)
                if index % 10 == 0:
                    log(f"  OpenReview metadata {index}/{len(forum_ids)}")
                await asyncio.sleep(0.25)

            records = {forum: record_from_note(notes[forum]) for forum in forum_ids}
            pdf_paths: dict[str, Path] = {}
            if pdf_dests:
                # A PDF is fetched once.  An already-downloaded valid copy is
                # reused (metadata is still refreshed above).
                for index, forum in enumerate(forum_ids, 1):
                    dest = Path(pdf_dests[forum])
                    if dest.exists():
                        cached = dest.read_bytes()
                        if _is_pdf_bytes(cached[:8192] + cached[-8192:]):
                            pdf_paths[forum] = dest
                            continue
                    body = await _get_pdf(ctx, records[forum].pdf_url, forum, log=log)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_name(dest.name + ".tmp")
                    tmp.write_bytes(body)
                    tmp.replace(dest)
                    pdf_paths[forum] = dest
                    if index < len(forum_ids):
                        await asyncio.sleep(OPENREVIEW_PDF_DELAY_S)
            return OpenReviewFetchResult(records=records, pdf_paths=pdf_paths)
        finally:
            await ctx.close()


async def _get_pdf(ctx, url: str, forum: str, *, log: Callable[[str], None]) -> bytes:
    for attempt in range(len(OPENREVIEW_RETRY_DELAYS_S) + 1):
        resp = await ctx.request.get(url, timeout=OPENREVIEW_PDF_TIMEOUT_MS)
        body = await resp.body()
        if resp.status == 200 and _is_pdf_bytes(body):
            return body
        if resp.status == 429:
            if attempt < len(OPENREVIEW_RETRY_DELAYS_S):
                delay = max(_retry_delay(resp.headers, attempt), 10.0)
                log(f"  OpenReview PDF rate limit (429) for {forum}; waiting {delay:.0f}s")
                await asyncio.sleep(delay)
                continue
            raise OpenReviewError(f"OpenReview PDF rate limit persisted for {forum}")
        if resp.status == 403:
            raise OpenReviewError(
                f"OpenReview PDF challenge still active for {forum}; complete verification and retry")
        snippet = body[:160].decode("utf-8", "replace").replace("\n", " ")
        raise OpenReviewError(f"OpenReview PDF fetch failed ({resp.status}) for {forum}: {snippet}")
    raise OpenReviewError(f"OpenReview PDF fetch failed for {forum}")


def fetch_openreview(
    forum_ids: Sequence[str],
    *,
    out_dir: str | Path | None = None,
    download_pdfs: bool = True,
    log: Callable[[str], None] = print,
) -> OpenReviewFetchResult:
    """Fetch notes (and optionally PDFs) for forum ids using one browser session.

    PDFs land in ``out_dir/openreview.<forum>.pdf``.  The visible stealth Chrome
    window is intentional: OpenReview's Turnstile challenge did not clear in
    headless mode during implementation; a user can complete it in that window
    and the run continues automatically.
    """
    ids: list[str] = []
    for value in forum_ids:
        forum = parse_forum_id(value)
        if forum not in ids:
            ids.append(forum)
    if not ids:
        return OpenReviewFetchResult(records={}, pdf_paths={})
    pdf_dests: dict[str, Path] | None = None
    if out_dir is not None and download_pdfs:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        pdf_dests = {forum: out / f"openreview.{forum}.pdf" for forum in ids}
    log(f"OpenReview: {len(ids)} note(s){' + PDF' if pdf_dests else ''}")
    try:
        return asyncio.run(_fetch_openreview_async(
            ids, pdf_dests, log=log, headless=False, timeout_s=OPENREVIEW_BROWSER_TIMEOUT_S))
    except OpenReviewError:
        raise
    except Exception as exc:
        raise OpenReviewError(f"OpenReview browser fetch failed: {type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------------------
# Zotero sync
# ---------------------------------------------------------------------------


class ConferenceSyncError(RuntimeError):
    pass


def _is_success(resp: Any) -> bool:
    if resp is False:
        return False
    status = getattr(resp, "status_code", None)
    if isinstance(status, int) and status >= 400:
        return False
    return True


def find_existing_record_item(zot, record: ConferenceRecord,
                              zotero_key: str | None = None) -> dict[str, Any] | None:
    """Find the Zotero item to update: explicit key, ``openreview:`` line or title."""
    if zotero_key:
        try:
            item = zot.item(zotero_key)
        except Exception as exc:
            raise ConferenceSyncError(f"Zotero item {zotero_key} not found: {exc}") from exc
        data = (item or {}).get("data") if isinstance(item, dict) else None
        if not data:
            raise ConferenceSyncError(f"Zotero item {zotero_key} not found")
        return data
    try:
        hits = zot.items(q=record.title[:120], qmode="titleCreatorYear", limit=25)
    except Exception:
        return None
    exact: list[dict[str, Any]] = []
    forum_re = re.compile(rf"(?im)^openreview\s*:\s*{re.escape(record.forum)}\s*$")
    for hit in hits:
        data = hit.get("data") or {}
        if data.get("itemType") in ("attachment", "note"):
            continue
        if forum_re.search(data.get("extra") or ""):
            return data
        if _norm_title(str(data.get("title") or "")) == _norm_title(record.title):
            exact.append(data)
    return exact[0] if exact else None


def _pdf_path_of(attachment: Mapping[str, Any]) -> str:
    path = attachment.get("path") or ""
    if isinstance(path, str) and path.startswith("attachments:"):
        return path.split(":", 1)[1]
    return ""


def ensure_pdf_attached(zot, parent_key: str, pdf_path: str | Path,
                        gdrive_dir: str | Path, *, forum: str,
                        replace: bool = False) -> dict[str, Any]:
    """Attach the PDF once; never add a second copy of identical content.

    Existing identical content (any filename) -> unchanged.  Existing other
    PDFs -> left untouched unless they occupy our own slot and ``replace``.
    """
    from hydrolitagent.literature.zotero_sync import _copy_to_gdrive, _create_attachment, _sha256

    pdf = Path(pdf_path)
    incoming_sha = _sha256(pdf)
    gd = Path(gdrive_dir)
    dest_name = f"openreview.{forum}.pdf"
    children = zot.children(parent_key) or []
    attachments = [c for c in children
                   if (c.get("data") or {}).get("itemType") == "attachment"]
    for child in attachments:
        data = child.get("data") or {}
        name = _pdf_path_of(data)
        if not name:
            continue
        candidate = gd / name
        try:
            if candidate.exists() and _sha256(candidate) == incoming_sha:
                return {"action": "unchanged", "attachment_key": child.get("key") or data.get("key", ""),
                        "path": f"attachments:{name}"}
        except OSError:
            continue
    if attachments:
        same_slot = next((c for c in attachments
                          if _pdf_path_of(c.get("data") or {}) == dest_name), None)
        if same_slot is not None and replace:
            _copy_to_gdrive(pdf, gd, dest_name)
            return {"action": "replaced", "attachment_key": same_slot.get("key", ""),
                    "path": f"attachments:{dest_name}"}
        # There is already some other PDF; do not silently add a duplicate.
        return {"action": "kept_existing", "attachment_key": attachments[0].get("key", ""),
                "path": (attachments[0].get("data") or {}).get("path", "")}
    gdrive_path = _copy_to_gdrive(pdf, gd, dest_name)
    attach_key = _create_attachment(zot, parent_key, dest_name)
    return {"action": "attached", "attachment_key": attach_key,
            "path": f"attachments:{dest_name}", "gdrive_path": str(gdrive_path)}


def sync_openreview_record(
    record: ConferenceRecord,
    profile: ConferenceProfile | None = None,
    *,
    pdf_path: str | Path | None = None,
    zotero_key: str | None = None,
    skip_existing: bool = False,
    replace: bool = False,
    dry_run: bool = False,
    zot: Any = None,
    gdrive_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Create/update one Zotero item from an OpenReview record.

    Returns a JSON-serializable report with ``ok``, ``action`` and
    ``zotero_key`` (on success).  Never raises for expected per-paper failures.
    """
    if zot is None:
        try:
            from hydrolitagent.literature.zotero_sync import get_zotero_client
            zot = get_zotero_client()
        except Exception as exc:
            return {"ok": False, "error": f"Zotero client unavailable: {exc}"}

    try:
        old = find_existing_record_item(zot, record, zotero_key=zotero_key)
    except ConferenceSyncError as exc:
        return {"ok": False, "error": str(exc)}

    if old is not None:
        key = str(old.get("key") or zotero_key or "")
        if skip_existing:
            return {"ok": True, "action": "skipped", "zotero_key": key, "title": record.title}
        new = apply_conference_fields(old, record, profile)
        changes = sorted(k for k in set(old) | set(new)
                         if k not in ("version", "dateModified") and old.get(k) != new.get(k))
        if not changes:
            action = "unchanged"
        elif dry_run:
            return {"ok": True, "action": "would_update", "zotero_key": key,
                    "changes": changes, "title": new.get("title", ""), "venue": record.venue}
        else:
            try:
                resp = zot.update_item(new)
            except Exception as exc:
                return {"ok": False, "zotero_key": key, "error": f"Zotero update failed: {exc}"}
            if not _is_success(resp):
                return {"ok": False, "zotero_key": key, "error": f"Zotero update failed: {resp!r}"}
            action = "updated"
        result: dict[str, Any] = {
            "ok": True, "action": action, "zotero_key": key,
            "title": new.get("title", ""), "venue": record.venue,
            "changes": changes,
        }
        if pdf_path is not None and not dry_run:
            if gdrive_dir is None:
                from hydrolitagent.literature.zotero_sync import get_gdrive_papers_path
                gdrive_dir = get_gdrive_papers_path()
            result["pdf"] = ensure_pdf_attached(
                zot, key, pdf_path, gdrive_dir, forum=record.forum, replace=replace)
        return result

    # No existing item.
    if pdf_path is None:
        return {"ok": False,
                "error": "item not found in Zotero; use --openreview to create it or supply a valid zotero_key"}
    if not Path(pdf_path).exists():
        return {"ok": False, "error": f"PDF not found: {pdf_path}"}
    if dry_run:
        return {"ok": True, "action": "would_create", "zotero_key": "",
                "title": record.title, "venue": record.venue, "changes": []}
    if gdrive_dir is None:
        from hydrolitagent.literature.zotero_sync import get_gdrive_papers_path
        gdrive_dir = get_gdrive_papers_path()
    try:
        template = zot.item_template("conferencePaper")
        template.update(build_conference_item_data(record, profile))
        resp = zot.create_items([template])
        created = (resp or {}).get("success", {})
        if not created:
            failed = (resp or {}).get("failed", {})
            raise ConferenceSyncError(f"Zotero rejected the item: {failed or resp}")
        key = str(list(created.values())[0])
        pdf_result = ensure_pdf_attached(
            zot, key, pdf_path, gdrive_dir, forum=record.forum, replace=replace)
    except Exception as exc:
        return {"ok": False, "error": f"Zotero create failed: {exc}"}
    return {"ok": True, "action": "created", "zotero_key": key,
            "title": template.get("title", record.title), "venue": record.venue,
            "changes": ["itemType", "title", "creators", "abstractNote", "date",
                        "proceedingsTitle", "conferenceName", "publisher", "url",
                        "language", "extra"],
            "pdf": pdf_result}


# ---------------------------------------------------------------------------
# CLI-level helpers
# ---------------------------------------------------------------------------


def _profiles_or_default(log: Callable[[str], None]) -> dict[str, ConferenceProfile]:
    try:
        return load_conference_profiles()
    except Exception as exc:
        log(f"Warning: could not load conference profiles: {exc}; using generic OpenReview fields")
        return {}


def ingest_openreview(
    value: str,
    *,
    out_dir: str | Path,
    sync: bool = False,
    resolve_only: bool = False,
    replace: bool = False,
    skip_existing: bool = False,
    fetched: OpenReviewFetchResult | None = None,
    log: Callable[[str], None] = print,
) -> int:
    """CLI implementation for ``download_paper.py --openreview``; returns exit code."""
    try:
        forum = parse_forum_id(value)
    except ValueError as exc:
        log(f"FAILED: {exc}")
        return 1
    if fetched is None:
        try:
            fetched = fetch_openreview([forum], out_dir=None if resolve_only else out_dir, log=log)
        except OpenReviewError as exc:
            log(f"FAILED: {exc}")
            return 1
    record = fetched.records.get(forum)
    if record is None:
        log(f"FAILED: OpenReview record not fetched: {forum}")
        return 1
    profile = find_profile(record.venueid, _profiles_or_default(log))
    if resolve_only:
        print(json.dumps({
            "forum": record.forum, "title": record.title, "authors": list(record.authors),
            "venue": record.venue, "venueid": record.venueid, "year": record.year,
            "booktitle": record.booktitle, "url": record.url,
            "proceedingsTitle": (profile.proceedings_title if profile else record.booktitle or record.venue),
            "conferenceName": (profile.conference_name if profile else record.booktitle or record.venue),
            "publisher": profile.publisher if profile else "",
            "date": profile.date if profile and profile.date else record.year,
        }, ensure_ascii=False, indent=2))
        return 0
    pdf_path = fetched.pdf_paths.get(forum)
    if pdf_path is None or not Path(pdf_path).exists():
        log(f"FAILED: OpenReview PDF was not downloaded for {forum}")
        return 1
    log(f"{record.title[:96]}")
    log(f"  {record.venue} | https://openreview.net/forum?id={record.forum}")
    log(f"SAVED: {pdf_path} ({Path(pdf_path).stat().st_size} bytes)")
    if not sync:
        return 0
    result = sync_openreview_record(
        record, profile, pdf_path=pdf_path, replace=replace, skip_existing=skip_existing)
    if not result.get("ok"):
        log(f"FAILED: Zotero sync failed: {result.get('error', result)}")
        return 3
    action = result.get("action")
    key = result.get("zotero_key", "")
    if action == "skipped":
        log(f"SKIP — item already in library (key {key})")
    elif action == "created":
        pdf = result.get("pdf", {})
        log("OK — Zotero conference paper created")
        log(f"  Key:         {key}")
        log(f"  Title:       {result.get('title', record.title)}")
        log(f"  Venue:       {record.venue}")
        log(f"  Attachment:  {pdf.get('attachment_key', '?')} -> {pdf.get('path', '')}")
    elif action == "updated":
        log(f"OK — Zotero conference paper updated (key {key}; fields: {', '.join(result.get('changes', []))})")
    else:
        log(f"OK — already up to date (key {key})")
    return 0


def read_conference_manifest(path: str | Path) -> list[dict[str, str]]:
    """Read a CSV manifest with ``zotero_key`` + ``openreview_url`` columns.

    Header aliases already used by the repository's generated mapping:
    ``Zotero Key`` -> ``zotero_key``, ``OpenReview`` -> ``openreview_url``.
    """
    raw = Path(path).read_bytes()
    text = None
    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError(f"cannot decode manifest: {path}")
    reader = csv.DictReader(text.splitlines())
    if not reader.fieldnames:
        raise ValueError("manifest has no header row")

    def column(*names: str) -> str | None:
        for field in reader.fieldnames or []:
            if field.strip().lower().replace(" ", "_") in names:
                return field
        return None

    key_col = column("zotero_key", "key")
    url_col = column("openreview_url", "openreview", "openreview_link", "forum_url")
    if not key_col or not url_col:
        raise ValueError(
            "manifest needs zotero_key and openreview_url columns "
            "(aliases: 'Zotero Key', 'OpenReview')")
    rows: list[dict[str, str]] = []
    for line_no, raw_row in enumerate(reader, start=2):
        key = (raw_row.get(key_col) or "").strip()
        url = (raw_row.get(url_col) or "").strip()
        if not key and not url:
            continue
        if not key or not url:
            raise ValueError(f"manifest row {line_no}: both zotero_key and openreview_url are required")
        try:
            forum = parse_forum_id(url)
        except ValueError as exc:
            raise ValueError(f"manifest row {line_no}: {exc}") from exc
        rows.append({"zotero_key": key, "openreview_url": url, "forum": forum})
    if not rows:
        raise ValueError("manifest has no data rows")
    return rows


def sync_conference_manifest(
    manifest_path: str | Path,
    *,
    dry_run: bool = False,
    json_output: bool = False,
    log: Callable[[str], None] = print,
    zot: Any = None,
) -> int:
    """Reconcile conference metadata for existing Zotero keys from a manifest."""
    try:
        rows = read_conference_manifest(manifest_path)
    except ValueError as exc:
        log(f"FAILED: {exc}")
        return 1
    try:
        fetch_log = (lambda msg: print(msg, file=sys.stderr)) if json_output else log
        fetched = fetch_openreview([row["forum"] for row in rows], out_dir=None, log=fetch_log)
    except OpenReviewError as exc:
        log(f"FAILED: {exc}")
        return 1
    profiles = _profiles_or_default(log)
    if zot is None:
        try:
            from hydrolitagent.literature.zotero_sync import get_zotero_client
            zot = get_zotero_client()
        except Exception as exc:
            log(f"FAILED: Zotero client unavailable: {exc}")
            return 1

    results: list[dict[str, Any]] = []
    failed = 0
    for row in rows:
        record = fetched.records.get(row["forum"])
        if record is None:
            result = {"ok": False, "error": "OpenReview record not fetched"}
        else:
            profile = find_profile(record.venueid, profiles)
            result = sync_openreview_record(
                record, profile, pdf_path=None, zotero_key=row["zotero_key"],
                dry_run=dry_run, zot=zot)
        result.setdefault("zotero_key", row["zotero_key"])
        results.append(result)
        if not result.get("ok"):
            failed += 1
        if not json_output:
            action = result.get("action") or "failed"
            if action == "unchanged":
                log(f"  {row['zotero_key']}: unchanged")
            elif action == "would_update":
                log(f"  {row['zotero_key']}: would update {', '.join(result.get('changes', []))}")
            elif action == "updated":
                log(f"  {row['zotero_key']}: updated {', '.join(result.get('changes', []))}")
            elif result.get("ok"):
                log(f"  {row['zotero_key']}: {action}")
            else:
                log(f"  {row['zotero_key']}: FAILED — {result.get('error', '')}")
    if json_output:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        log(f"done: {len(rows) - failed} ok, {failed} failed"
            + (" (dry-run)" if dry_run else ""))
    return 0 if failed == 0 else 1
