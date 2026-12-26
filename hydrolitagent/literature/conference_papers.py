#!/usr/bin/env python3
"""OpenReview conference-paper ingestion and Zotero conference metadata sync.

Two reusable entry points live here:

- :func:`ingest_openreview` — fetch one paper's official OpenReview note/PDF
  and create (or update) its profile-driven ``conferencePaper`` or
  ``journalArticle`` item.
- :func:`sync_conference_manifest` — walk a CSV manifest of existing Zotero
  keys and reconcile their metadata from OpenReview (idempotent; ``dry_run``
  available).  Attachments are untouched unless ``refresh_pdf`` is requested.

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
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from dataclasses import dataclass, field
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

#: Fields valid on both Zotero conferencePaper and journalArticle.
_SHARED_ITEM_FIELDS = frozenset({
    "itemType", "title", "creators", "abstractNote", "DOI", "ISSN", "accessDate",
    "archive", "archiveLocation", "callNumber", "citationKey", "date", "extra",
    "issue", "language", "libraryCatalog", "pages", "place", "publisher",
    "rights", "series", "shortTitle", "url", "volume", "tags", "collections",
    "relations",
})
_CONFERENCE_ONLY_FIELDS = frozenset({
    "ISBN", "conferenceName", "eventPlace", "numberOfVolumes",
    "proceedingsTitle", "seriesNumber",
})
_JOURNAL_ONLY_FIELDS = frozenset({
    "PMCID", "PMID", "journalAbbreviation", "partNumber", "partTitle",
    "publicationTitle", "section", "seriesText", "seriesTitle",
})

# Kept for callers that imported the old constant.  Type changes must use the
# target-type whitelist so Zotero never receives fields invalid for the item.
CONFERENCE_ITEM_FIELDS = _SHARED_ITEM_FIELDS | _CONFERENCE_ONLY_FIELDS
JOURNAL_ARTICLE_ITEM_FIELDS = _SHARED_ITEM_FIELDS | _JOURNAL_ONLY_FIELDS
ITEM_FIELDS_BY_TYPE = {
    "conferencePaper": CONFERENCE_ITEM_FIELDS,
    "journalArticle": JOURNAL_ARTICLE_ITEM_FIELDS,
}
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
    item_type: str = "conferencePaper"
    publication_title: str = ""
    issn: str = ""
    event_place: str = ""
    library_catalog: str = ""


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
    errors: dict[str, str] = field(default_factory=dict)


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


_OFFICIAL_FORUM_LINK_RE = re.compile(
    r"(?<![A-Za-z0-9.-])(?:(?:https?:)?//openreview\.net)?/(?:forum|pdf)"
    r"\?[^\s\"'<>]*?\bid="
    r"([A-Za-z0-9_-]+)", re.IGNORECASE)


def forums_from_official_html(text: str) -> tuple[str, ...]:
    """Extract deduplicated OpenReview forum ids exposed by an official page."""
    decoded = html.unescape(text or "")
    found: list[str] = []
    for match in _OFFICIAL_FORUM_LINK_RE.finditer(decoded):
        forum = match.group(1)
        if forum not in found:
            found.append(forum)
    return tuple(found)


def resolve_forums_from_official_url(url: str, *, timeout_s: float = 30.0
                                     ) -> tuple[str, ...]:
    """Fetch a public conference page only to locate its OpenReview links."""
    import urllib.request

    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (mylibrary conference resolver)"})
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, "replace")
    except Exception as exc:
        raise OpenReviewError(
            f"could not read official conference page {url}: {exc}") from exc
    forums = forums_from_official_html(text)
    if not forums:
        raise OpenReviewError(
            f"no OpenReview forum link found on official page {url}")
    return forums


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
    authors = tuple(
        cleaned for name in raw_authors
        if (cleaned := html.unescape(str(name)).strip())
    )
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
            item_type=str(values.get("item_type") or "conferencePaper"),
            publication_title=str(values.get("publication_title") or ""),
            issn=str(values.get("issn") or ""),
            event_place=str(values.get("event_place") or ""),
            library_catalog=str(values.get("library_catalog") or ""),
        )
        if profiles[str(key)].item_type not in ITEM_FIELDS_BY_TYPE:
            raise ValueError(
                f"conference profile {key!r} has unsupported item_type "
                f"{profiles[str(key)].item_type!r}")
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
    short = short.replace("{year}", record.year)
    venue = record.venue.strip()
    suffix = ""
    if short and venue.lower().startswith("accepted by "):
        return short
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
                 profile: ConferenceProfile | None,
                 presentation: str = "") -> str:
    old_extra = (old or {}).get("extra") or ""
    existing = [line.strip() for line in old_extra.splitlines() if line.strip()]
    # Managed lines are rewritten.  ``Published at ...`` is the repo's existing
    # convention; an older venue line is superseded, not duplicated.
    label = " ".join(presentation.split())
    others: list[str] = []
    for line in existing:
        if line.startswith("Published at "):
            continue
        if re.match(r"^openreview\s*:", line, re.IGNORECASE):
            continue
        if label and (re.match(r"^presented\s*:", line, re.IGNORECASE)
                      or line.strip() == label):
            # Normalize our own line and the legacy bare label once, instead
            # of accumulating both forms on repeated sync.
            continue
        others.append(line)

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

    managed_presentation = f"presented: {label}" if label else ""
    return "\n".join([
        published_line(record, profile), *others,
        *( [managed_presentation] if managed_presentation else [] ),
        f"openreview: {record.forum}",
    ])


def _scalar_fields(record: ConferenceRecord,
                   profile: ConferenceProfile | None) -> dict[str, str]:
    item_type = profile.item_type if profile else "conferencePaper"
    date = ((profile.date.replace("{year}", record.year)
             if profile and profile.date else record.year) or "")
    fields: dict[str, str] = {
        "itemType": item_type,
        "title": record.title,
        "abstractNote": record.abstract,
        "date": date,
        "url": record.url,
        "language": "en",
    }
    if item_type == "journalArticle":
        journal = (profile.publication_title if profile and profile.publication_title
                   else record.booktitle or record.venue)
        if journal:
            fields["publicationTitle"] = journal
        if profile and profile.issn:
            fields["ISSN"] = profile.issn
    else:
        proceedings = (profile.proceedings_title if profile and profile.proceedings_title
                       else record.booktitle or record.venue)
        conference = (profile.conference_name if profile and profile.conference_name
                      else record.booktitle or record.venue)
        if proceedings:
            fields["proceedingsTitle"] = proceedings
        if conference:
            fields["conferenceName"] = conference
    if profile and profile.publisher:
        fields["publisher"] = profile.publisher
    if profile and profile.event_place and item_type == "conferencePaper":
        fields["eventPlace"] = profile.event_place
    if profile and profile.library_catalog:
        fields["libraryCatalog"] = profile.library_catalog
    return fields


def _creators_from_record(record: ConferenceRecord) -> list[dict[str, str]]:
    # One-field names: never guess how to split a display name (Chinese names,
    # compound surnames, consortium authors).
    return [{"creatorType": "author", "name": name} for name in record.authors]


def build_conference_item_data(record: ConferenceRecord,
                               profile: ConferenceProfile | None = None,
                               *, presentation: str = "") -> dict[str, Any]:
    """Zotero data for a new conferencePaper or journalArticle (no key/version)."""
    data: dict[str, Any] = dict(_scalar_fields(record, profile))
    if record.authors:
        data["creators"] = _creators_from_record(record)
    data["extra"] = _merge_extra(None, record, profile, presentation)
    return data


def _norm_title(text: str) -> str:
    return re.sub(r"[\W_]+", " ", (text or "").lower(), flags=re.UNICODE).strip()


def apply_conference_fields(old: Mapping[str, Any], record: ConferenceRecord,
                            profile: ConferenceProfile | None = None,
                            *, presentation: str = "") -> dict[str, Any]:
    """Return ``old`` upgraded to the profile's item type with official fields.

    Non-empty official title, author list and abstract replace old values.
    Local DOI/tags/collections/relations and other fields not supplied by the
    OpenReview record are preserved.  When the type changes, fields invalid on
    the target Zotero item type are dropped.
    """
    item_type = profile.item_type if profile else "conferencePaper"
    allowed = ITEM_FIELDS_BY_TYPE[item_type]
    new: dict[str, Any] = {
        key: value for key, value in old.items()
        if key in allowed or key in SYSTEM_ITEM_FIELDS
    }
    scalar = _scalar_fields(record, profile)
    new["itemType"] = item_type
    if record.title:
        new["title"] = record.title
    for key in ("date", "proceedingsTitle", "conferenceName", "publicationTitle",
                "publisher", "url", "language", "eventPlace", "libraryCatalog",
                "ISSN"):
        value = scalar.get(key)
        if value:
            new[key] = value
    if record.authors:
        new["creators"] = _creators_from_record(record)
    if record.abstract:
        new["abstractNote"] = record.abstract
    new["extra"] = _merge_extra(old, record, profile, presentation)
    return new


# ---------------------------------------------------------------------------
# OpenReview fetch (Playwright, one context per call)
# ---------------------------------------------------------------------------


def _is_pdf_bytes(body: bytes) -> bool:
    return body[:5] == b"%PDF-" and b"%%EOF" in body[-8192:]


def _cached_pdf_path(dest: Path, *, refresh_pdfs: bool) -> Path | None:
    if refresh_pdfs or not dest.exists():
        return None
    try:
        cached = dest.read_bytes()
    except OSError:
        return None
    return dest if _is_pdf_bytes(cached[:8192] + cached[-8192:]) else None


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
    refresh_pdfs: bool = False,
    continue_on_error: bool = False,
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
            records: dict[str, ConferenceRecord] = {}
            errors: dict[str, str] = {}
            for index, forum in enumerate(forum_ids, 1):
                try:
                    records[forum] = record_from_note(
                        await _get_note(ctx, forum, log=log))
                except Exception as exc:
                    if not continue_on_error:
                        raise
                    errors[forum] = str(exc)
                    log(f"  OpenReview skipped {forum}: {exc}")
                if index % 10 == 0:
                    log(f"  OpenReview metadata {index}/{len(forum_ids)}")
                await asyncio.sleep(0.25)

            pdf_paths: dict[str, Path] = {}
            if pdf_dests:
                # A PDF is fetched once.  An already-downloaded valid copy is
                # reused (metadata is still refreshed above).
                for index, forum in enumerate(forum_ids, 1):
                    if forum not in records:
                        continue
                    try:
                        dest = Path(pdf_dests[forum])
                        cached = _cached_pdf_path(dest, refresh_pdfs=refresh_pdfs)
                        if cached is not None:
                            pdf_paths[forum] = cached
                            continue
                        body = await _get_pdf(ctx, records[forum].pdf_url, forum, log=log)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        tmp = dest.with_name(dest.name + ".tmp")
                        tmp.write_bytes(body)
                        tmp.replace(dest)
                        pdf_paths[forum] = dest
                    except Exception as exc:
                        if not continue_on_error:
                            raise
                        errors[forum] = str(exc)
                        log(f"  OpenReview PDF skipped {forum}: {exc}")
                        continue
                    if index < len(forum_ids):
                        await asyncio.sleep(OPENREVIEW_PDF_DELAY_S)
            return OpenReviewFetchResult(
                records=records, pdf_paths=pdf_paths, errors=errors)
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
    refresh_pdfs: bool = False,
    continue_on_error: bool = False,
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
            ids, pdf_dests, log=log, headless=False,
            timeout_s=OPENREVIEW_BROWSER_TIMEOUT_S, refresh_pdfs=refresh_pdfs,
            continue_on_error=continue_on_error))
    except OpenReviewError:
        raise
    except Exception as exc:
        raise OpenReviewError(f"OpenReview browser fetch failed: {type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------------------
# Zotero sync
# ---------------------------------------------------------------------------


class ConferenceSyncError(RuntimeError):
    pass


def _forums_in_extra(extra: str) -> tuple[str, ...]:
    return tuple(m.group(1) for m in re.finditer(
        r"(?mi)^openreview\s*:\s*([A-Za-z0-9_-]+)\s*$", extra or ""))


class ConferenceLibraryIndex:
    """A one-run snapshot of Zotero parent items used for idempotent matching.

    Zotero's search index can lag behind writes.  All matching therefore uses
    a direct top-level listing captured before a batch starts, never ``/items/q``.
    """

    def __init__(self) -> None:
        self.by_key: dict[str, dict[str, Any]] = {}
        self.by_title: dict[str, list[str]] = {}
        self.by_forum: dict[str, list[str]] = {}

    @classmethod
    def from_items(cls, items: Sequence[Mapping[str, Any]]) -> "ConferenceLibraryIndex":
        index = cls()
        for item in items:
            data = item.get("data")
            if not isinstance(data, Mapping):
                continue
            key = str(item.get("key") or data.get("key") or "")
            if not key or data.get("deleted"):
                continue
            if data.get("itemType") in ("attachment", "note", "annotation"):
                continue
            row = dict(data)
            row["key"] = key
            index.add(row)
        return index

    @classmethod
    def from_zotero(cls, zot: Any) -> "ConferenceLibraryIndex":
        try:
            items = list(zot.everything(zot.top(limit=100)))
        except Exception as exc:
            raise ConferenceSyncError(
                f"cannot build Zotero library snapshot: {type(exc).__name__}: {exc}") from exc
        return cls.from_items(items)

    def _signatures(self, data: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
        return _norm_title(str(data.get("title") or "")), _forums_in_extra(
            str(data.get("extra") or ""))

    def _unindex(self, key: str) -> None:
        old = self.by_key.pop(key, None)
        if old is None:
            return
        title_key, forums = self._signatures(old)
        for mapping, values in ((self.by_title, [title_key]),
                                (self.by_forum, list(forums))):
            for value in values:
                if not value:
                    continue
                bucket = [candidate for candidate in mapping.get(value, []) if candidate != key]
                if bucket:
                    mapping[value] = bucket
                else:
                    mapping.pop(value, None)

    def add(self, data: Mapping[str, Any]) -> None:
        key = str(data.get("key") or "")
        if not key:
            raise ConferenceSyncError("cannot index a Zotero item without a key")
        self._unindex(key)
        row = dict(data)
        row["key"] = key
        self.by_key[key] = row
        title_key, forums = self._signatures(row)
        if title_key:
            self.by_title.setdefault(title_key, []).append(key)
        for forum in forums:
            self.by_forum.setdefault(forum, []).append(key)

    def find(self, record: ConferenceRecord,
             zotero_key: str | None = None) -> dict[str, Any] | None:
        if zotero_key:
            data = self.by_key.get(zotero_key)
            if data is None:
                raise ConferenceSyncError(
                    f"Zotero item {zotero_key} not found in library snapshot")
            return data

        forum_keys = sorted(set(self.by_forum.get(record.forum, [])))
        if len(forum_keys) > 1:
            raise ConferenceSyncError(
                f"ambiguous Zotero match for OpenReview forum {record.forum}: "
                f"candidate keys {', '.join(forum_keys)}")
        if forum_keys:
            return self.by_key[forum_keys[0]]

        title_keys = sorted(set(self.by_title.get(_norm_title(record.title), [])))
        compatible: list[str] = []
        conflicts: list[str] = []
        for key in title_keys:
            forums = _forums_in_extra(str(self.by_key[key].get("extra") or ""))
            if forums and record.forum not in forums:
                conflicts.append(key)
            else:
                compatible.append(key)
        if len(compatible) > 1:
            raise ConferenceSyncError(
                f"ambiguous Zotero title match for {record.title!r}: "
                f"candidate keys {', '.join(compatible)}")
        if compatible:
            return self.by_key[compatible[0]]
        if conflicts:
            conflict_desc = ", ".join(
                f"{key} ({', '.join(_forums_in_extra(str(self.by_key[key].get('extra') or '')))})"
                for key in conflicts)
            raise ConferenceSyncError(
                f"Zotero title match for {record.title!r} has a different "
                f"OpenReview forum ({conflict_desc}); refusing to "
                f"overwrite its identity")
        return None

    def duplicates(self, record: ConferenceRecord, exclude_key: str = "") -> list[str]:
        keys = set(self.by_forum.get(record.forum, []))
        keys.update(self.by_title.get(_norm_title(record.title), []))
        keys.discard(exclude_key)
        return sorted(keys)


def _is_success(resp: Any) -> bool:
    if resp is False:
        return False
    status = getattr(resp, "status_code", None)
    if isinstance(status, int) and status >= 400:
        return False
    return True


def find_existing_record_item(zot, record: ConferenceRecord,
                              zotero_key: str | None = None,
                              *, library: ConferenceLibraryIndex | None = None
                              ) -> dict[str, Any] | None:
    """Find a target via a snapshot: explicit key, forum, then exact title."""
    index = library or ConferenceLibraryIndex.from_zotero(zot)
    return index.find(record, zotero_key=zotero_key)


def _pdf_path_of(attachment: Mapping[str, Any]) -> str:
    path = attachment.get("path") or ""
    if isinstance(path, str) and path.startswith("attachments:"):
        return path.split(":", 1)[1]
    return ""


def _is_pdf_attachment(child: Mapping[str, Any]) -> bool:
    data = child.get("data") or {}
    if data.get("itemType") != "attachment":
        return False
    return (data.get("contentType") == "application/pdf"
            or _pdf_path_of(data).lower().endswith(".pdf"))


def _inspect_pdf_attachments(
    attachments: Sequence[Mapping[str, Any]], gdrive_dir: Path,
    incoming_sha: str,
) -> dict[str, Any]:
    """Classify linked PDFs by SHA, without changing files or Zotero."""
    from hydrolitagent.literature.zotero_sync import _sha256

    pdfs = [child for child in attachments if _is_pdf_attachment(child)]
    if not pdfs:
        return {"status": "missing", "attachment_key": "", "path": "",
                "attached_sha256": ""}
    inspected: list[dict[str, Any]] = []
    unreadable: list[dict[str, Any]] = []
    for child in pdfs:
        data = child.get("data") or {}
        name = _pdf_path_of(data)
        key = str(child.get("key") or data.get("key") or "")
        if not name:
            unreadable.append({"attachment_key": key, "path": data.get("path", "")})
            continue
        candidate = gdrive_dir / name
        try:
            sha = _sha256(candidate) if candidate.is_file() else ""
        except OSError:
            sha = ""
        if not sha:
            unreadable.append({"attachment_key": key, "path": f"attachments:{name}"})
            continue
        inspected.append({"attachment_key": key, "path": f"attachments:{name}",
                          "name": name, "attached_sha256": sha})
    for row in inspected:
        if row["attached_sha256"] == incoming_sha:
            return {"status": "current", "attachment_key": row["attachment_key"],
                    "path": row["path"], "attached_sha256": row["attached_sha256"]}
    if len(inspected) == 1 and not unreadable:
        row = inspected[0]
        return {"status": "stale", "attachment_key": row["attachment_key"],
                "path": row["path"], "attached_sha256": row["attached_sha256"]}
    if not inspected:
        return {"status": "unreadable",
                "attachment_key": unreadable[0]["attachment_key"] if unreadable else "",
                "path": unreadable[0]["path"] if unreadable else "",
                "attached_sha256": ""}
    return {"status": "ambiguous", "attachment_key": "",
            "path": "", "attached_sha256": "",
            "attachment_keys": [row["attachment_key"] for row in inspected + unreadable]}


def _atomic_copy(pdf: Path, destination: Path) -> None:
    tmp = destination.with_name(destination.name + ".tmp")
    try:
        shutil.copy2(pdf, tmp)
        os.replace(tmp, destination)
    finally:
        if tmp.exists():
            tmp.unlink()


def ensure_pdf_attached(zot, parent_key: str, pdf_path: str | Path,
                        gdrive_dir: str | Path, *, forum: str,
                        replace: bool = False) -> dict[str, Any]:
    """Classify then attach/replace one linked PDF and report its SHA state."""
    from hydrolitagent.literature.zotero_sync import _copy_to_gdrive, _create_attachment, _sha256

    pdf = Path(pdf_path)
    incoming_sha = _sha256(pdf)
    gd = Path(gdrive_dir)
    dest_name = f"openreview.{forum}.pdf"
    children = zot.children(parent_key) or []
    attachments = [c for c in children
                   if (c.get("data") or {}).get("itemType") == "attachment"]
    state = _inspect_pdf_attachments(attachments, gd, incoming_sha)
    state.update(official_sha256=incoming_sha)
    if state["status"] == "current":
        return {**state, "action": "unchanged"}
    if state["status"] == "stale":
        if not replace:
            return {**state, "action": "kept_existing"}
        target = gd / state["path"].split(":", 1)[-1]
        old_sha = state["attached_sha256"]
        try:
            _atomic_copy(pdf, target)
        except OSError as exc:
            return {**state, "action": "kept_existing", "error": str(exc)}
        return {**state, "status": "current", "action": "replaced",
                "old_sha256": old_sha, "attached_sha256": incoming_sha}
    if state["status"] in ("ambiguous", "unreadable"):
        message = ("multiple nonmatching PDF attachments; refusing to choose"
                   if state["status"] == "ambiguous"
                   else "existing PDF attachment cannot be located or read")
        return {**state, "action": "kept_existing", "error": message}
    gdrive_path = _copy_to_gdrive(pdf, gd, dest_name)
    attach_key = _create_attachment(zot, parent_key, dest_name)
    return {**state, "status": "current", "action": "attached",
            "attachment_key": attach_key, "path": f"attachments:{dest_name}",
            "attached_sha256": incoming_sha, "gdrive_path": str(gdrive_path)}


def _refresh_index_item(library: ConferenceLibraryIndex, zot: Any, key: str,
                        fallback: Mapping[str, Any]) -> str:
    """Re-read a written item so the shared index carries its new version."""
    try:
        raw = zot.item(key)
        if isinstance(raw, Mapping) and isinstance(raw.get("data"), Mapping):
            data = dict(raw["data"])
            if raw.get("version") is not None and "version" not in data:
                data["version"] = raw["version"]
        elif isinstance(raw, Mapping) and raw.get("itemType"):
            data = dict(raw)
        else:
            raise ValueError("Zotero returned no item data")
        data.setdefault("key", key)
        library.add(data)
        return ""
    except Exception as exc:
        row = dict(fallback)
        row["key"] = key
        library.add(row)
        return f"{type(exc).__name__}: {exc}"


def sync_openreview_record(
    record: ConferenceRecord,
    profile: ConferenceProfile | None = None,
    *,
    pdf_path: str | Path | None = None,
    zotero_key: str | None = None,
    skip_existing: bool = False,
    replace: bool = False,
    presentation: str = "",
    dry_run: bool = False,
    zot: Any = None,
    gdrive_dir: str | Path | None = None,
    library: ConferenceLibraryIndex | None = None,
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
        if library is None:
            library = ConferenceLibraryIndex.from_zotero(zot)
        old = find_existing_record_item(
            zot, record, zotero_key=zotero_key, library=library)
    except ConferenceSyncError as exc:
        return {"ok": False, "error": str(exc)}

    if old is not None:
        key = str(old.get("key") or zotero_key or "")
        if skip_existing:
            return {"ok": True, "action": "skipped", "zotero_key": key, "title": record.title}
        new = apply_conference_fields(old, record, profile, presentation=presentation)
        changes = sorted(k for k in set(old) | set(new)
                         if k not in ("version", "dateModified") and old.get(k) != new.get(k))
        duplicate_keys = library.duplicates(record, exclude_key=key)
        if not changes:
            action = "unchanged"
        elif dry_run:
            return {"ok": True, "action": "would_update", "zotero_key": key,
                    "changes": changes, "title": new.get("title", ""),
                    "venue": record.venue, "duplicate_keys": duplicate_keys}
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
        if duplicate_keys:
            result["duplicate_keys"] = duplicate_keys
        if action == "updated":
            warning = _refresh_index_item(library, zot, key, new)
            if warning:
                result["index_warning"] = warning
        if pdf_path is not None and not dry_run:
            if gdrive_dir is None:
                from hydrolitagent.literature.zotero_sync import get_gdrive_papers_path
                gdrive_dir = get_gdrive_papers_path()
            try:
                pdf_result = ensure_pdf_attached(
                    zot, key, pdf_path, gdrive_dir, forum=record.forum, replace=replace)
            except Exception as exc:
                return {"ok": False, "action": action, "zotero_key": key,
                        "changes": changes,
                        "error": f"Zotero PDF check failed: {exc}"}
            result["pdf"] = pdf_result
            if pdf_result.get("error"):
                result["ok"] = False
                result["error"] = f"PDF verification/refresh failed: {pdf_result['error']}"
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
        item_type = profile.item_type if profile else "conferencePaper"
        template = zot.item_template(item_type)
        data = build_conference_item_data(record, profile, presentation=presentation)
        template.update(data)
        resp = zot.create_items([template])
        created = (resp or {}).get("success", {})
        if not created:
            failed = (resp or {}).get("failed", {})
            raise ConferenceSyncError(f"Zotero rejected the item: {failed or resp}")
        key = str(list(created.values())[0])
    except Exception as exc:
        return {"ok": False, "error": f"Zotero create failed: {exc}"}
    template["key"] = key
    index_warning = _refresh_index_item(library, zot, key, template)
    try:
        pdf_result = ensure_pdf_attached(
            zot, key, pdf_path, gdrive_dir, forum=record.forum, replace=replace)
    except Exception as exc:
        return {"ok": False, "zotero_key": key,
                "title": template.get("title", record.title),
                "error": f"Zotero PDF attach failed after item creation: {exc}"}
    result = {"ok": True, "action": "created", "zotero_key": key,
              "title": template.get("title", record.title), "venue": record.venue,
              "changes": sorted(data), "pdf": pdf_result,
              "duplicate_keys": library.duplicates(record, exclude_key=key)}
    if pdf_result.get("error"):
        result["ok"] = False
        result["error"] = f"PDF verification/refresh failed: {pdf_result['error']}"
    if index_warning:
        result["index_warning"] = index_warning
    return result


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
    presentation: str = "",
    refresh_pdf: bool = False,
    library: ConferenceLibraryIndex | None = None,
    fetched: OpenReviewFetchResult | None = None,
    log: Callable[[str], None] = print,
) -> int:
    """CLI implementation for ``download_paper.py --openreview``; returns exit code."""
    try:
        forum = parse_forum_id(value)
    except (OSError, ValueError) as exc:
        log(f"FAILED: {exc}")
        return 1
    if fetched is None:
        try:
            fetched = fetch_openreview(
                [forum], out_dir=None if resolve_only else out_dir,
                refresh_pdfs=refresh_pdf, log=log)
        except OpenReviewError as exc:
            log(f"FAILED: {exc}")
            return 1
    record = fetched.records.get(forum)
    if record is None:
        log(f"FAILED: OpenReview record not fetched: {forum}")
        return 1
    profile = find_profile(record.venueid, _profiles_or_default(log))
    if resolve_only:
        data = build_conference_item_data(
            record, profile, presentation=presentation)
        resolved = {
            "forum": record.forum, "title": record.title, "authors": list(record.authors),
            "venue": record.venue, "venueid": record.venueid, "year": record.year,
            "booktitle": record.booktitle, "url": record.url,
            "itemType": data.get("itemType", ""),
            "proceedingsTitle": data.get("proceedingsTitle", ""),
            "publicationTitle": data.get("publicationTitle", ""),
            "conferenceName": data.get("conferenceName", ""),
            "publisher": data.get("publisher", ""),
            "date": data.get("date", ""),
            "eventPlace": data.get("eventPlace", ""),
            "libraryCatalog": data.get("libraryCatalog", ""),
            "ISSN": data.get("ISSN", ""),
        }
        print(json.dumps(resolved, ensure_ascii=False, indent=2))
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
        record, profile, pdf_path=pdf_path, replace=replace or refresh_pdf,
        skip_existing=skip_existing, presentation=presentation, library=library)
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
    if result.get("duplicate_keys"):
        log("WARNING: other Zotero items share this title or OpenReview forum: "
            + ", ".join(result["duplicate_keys"]))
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
    url_col = column("openreview_url", "openreview", "openreview_link",
                     "forum_url", "openreview_forum")
    official_col = column("official_url", "official_page", "venue_url")
    title_col = column("title", "zotero_title", "zotero标题", "expected_title")
    authors_col = column("authors_count", "authors", "author_count")
    presentation_col = column("presentation", "presentation_label", "presented")
    if not key_col or not (url_col or official_col):
        raise ValueError(
            "manifest needs zotero_key and openreview_url or official_url columns "
            "(aliases: 'Zotero Key', 'OpenReview')")
    rows: list[dict[str, str]] = []
    for line_no, raw_row in enumerate(reader, start=2):
        key = (raw_row.get(key_col) or "").strip()
        url = (raw_row.get(url_col) or "").strip() if url_col else ""
        official_url = ((raw_row.get(official_col) or "").strip()
                        if official_col else "")
        if not key and not url and not official_url:
            continue
        if not key:
            raise ValueError(f"manifest row {line_no}: zotero_key is required")
        if not url and not official_url:
            raise ValueError(
                f"manifest row {line_no}: openreview_url or official_url is required")
        forum = ""
        input_errors: list[str] = []
        url_error = ""
        if url:
            try:
                forum = parse_forum_id(url)
            except ValueError as exc:
                url_error = str(exc)
        row = {"zotero_key": key, "openreview_url": url, "forum": forum}
        title = ((raw_row.get(title_col) or "").strip() if title_col else "")
        if title:
            row["title"] = title
        authors_raw = ((raw_row.get(authors_col) or "").strip()
                       if authors_col else "")
        if authors_raw:
            try:
                authors_count = int(authors_raw)
            except ValueError as exc:
                input_errors.append("authors_count must be an integer")
            else:
                if authors_count < 0:
                    input_errors.append("authors_count must be nonnegative")
                else:
                    row["authors_count"] = str(authors_count)
        if official_url:
            row["official_url"] = official_url
        if url_error:
            row["url_error"] = url_error
        presentation = ((raw_row.get(presentation_col) or "").strip()
                        if presentation_col else "")
        if presentation:
            row["presentation"] = " ".join(presentation.split())
        if input_errors:
            row["input_error"] = "; ".join(input_errors)
        rows.append(row)
    if not rows:
        raise ValueError("manifest has no data rows")
    return rows


def manifest_record_problem(row: Mapping[str, str], record: ConferenceRecord) -> str:
    """Return a human-readable identity mismatch, or '' when the row matches."""
    problems: list[str] = []
    expected_title = str(row.get("title") or "")
    if expected_title and _norm_title(expected_title) != _norm_title(record.title):
        problems.append(f"title mismatch: expected {expected_title!r}, "
                        f"OpenReview has {record.title!r}")
    expected_authors = str(row.get("authors_count") or "")
    if expected_authors and int(expected_authors) != len(record.authors):
        problems.append(f"author count mismatch: expected {expected_authors}, "
                        f"OpenReview has {len(record.authors)}")
    return "; ".join(problems)


def _resolve_manifest_record(
    row: Mapping[str, str], fetched: OpenReviewFetchResult,
    fetch_log: Callable[[str], None],
) -> tuple[ConferenceRecord | None, str]:
    """Use the supplied link; fall back only to an official page's link."""
    forum = str(row.get("forum") or "")
    record = fetched.records.get(forum) if forum else None
    original_problem = ""
    if record is not None:
        original_problem = manifest_record_problem(row, record)
        if not original_problem:
            return record, ""

    official_url = str(row.get("official_url") or "")
    if not official_url:
        if record is not None:
            return None, original_problem
        return None, (row.get("url_error")
                      or fetched.errors.get(forum, "OpenReview record was not fetched"))
    try:
        candidates = resolve_forums_from_official_url(official_url)
    except Exception as exc:
        return None, original_problem or str(exc)
    try:
        fallback = fetch_openreview(
            list(candidates), out_dir=None, log=fetch_log,
            continue_on_error=True)
    except Exception as exc:
        return None, original_problem or f"official-page fallback failed: {exc}"

    valid: list[ConferenceRecord] = []
    candidate_problems: list[str] = []
    for candidate in candidates:
        candidate_record = fallback.records.get(candidate) or fetched.records.get(candidate)
        if candidate_record is None:
            candidate_problems.append(
                f"{candidate}: {fallback.errors.get(candidate, 'not fetched')}")
            continue
        problem = manifest_record_problem(row, candidate_record)
        if problem:
            candidate_problems.append(f"{candidate}: {problem}")
        else:
            valid.append(candidate_record)
    if len(valid) == 1:
        return valid[0], ""
    if len(valid) > 1:
        return None, (
            "official page gave multiple matching OpenReview candidates: "
            + ", ".join(r.forum for r in valid))
    return None, original_problem or (
        "official page produced no matching OpenReview record: "
        + "; ".join(candidate_problems))


def sync_conference_manifest(
    manifest_path: str | Path,
    *,
    dry_run: bool = False,
    refresh_pdf: bool = False,
    json_output: bool = False,
    log: Callable[[str], None] = print,
    zot: Any = None,
) -> int:
    """Reconcile conference metadata for existing Zotero keys from a manifest."""
    try:
        rows = read_conference_manifest(manifest_path)
    except (OSError, ValueError) as exc:
        log(f"FAILED: {exc}")
        return 1
    pdf_tmp = tempfile.TemporaryDirectory(prefix="mylibrary-conference-sync-") if refresh_pdf else None
    pdf_dir = Path(pdf_tmp.name) if pdf_tmp is not None else None
    try:
        fetch_log = (lambda msg: print(msg, file=sys.stderr)) if json_output else log
        initial_ids = list(dict.fromkeys(
            row["forum"] for row in rows if row.get("forum")))
        fetched = (
            fetch_openreview(initial_ids, out_dir=pdf_dir,
                             download_pdfs=refresh_pdf,
                             refresh_pdfs=refresh_pdf, log=fetch_log,
                             continue_on_error=True)
            if initial_ids else OpenReviewFetchResult(records={}, pdf_paths={}))
    except OpenReviewError as exc:
        log(f"FAILED: {exc}")
        return 1
    profiles = _profiles_or_default(fetch_log)
    if zot is None:
        try:
            from hydrolitagent.literature.zotero_sync import get_zotero_client
            zot = get_zotero_client()
        except Exception as exc:
            log(f"FAILED: Zotero client unavailable: {exc}")
            return 1
    try:
        library = ConferenceLibraryIndex.from_zotero(zot)
    except ConferenceSyncError as exc:
        log(f"FAILED: {exc}")
        return 1

    results: list[dict[str, Any]] = []
    failed = 0
    for row in rows:
        if row.get("input_error"):
            record, problem = None, row["input_error"]
        else:
            record, problem = _resolve_manifest_record(row, fetched, fetch_log)
        if record is None:
            result = {"ok": False, "error": problem}
        else:
            profile = find_profile(record.venueid, profiles)
            refresh_path = None
            if refresh_pdf:
                assert pdf_dir is not None
                refresh_path = fetched.pdf_paths.get(record.forum)
                if refresh_path is None:
                    try:
                        extra = fetch_openreview(
                            [record.forum], out_dir=pdf_dir, download_pdfs=True,
                            refresh_pdfs=True, log=fetch_log,
                            continue_on_error=True)
                        refresh_path = extra.pdf_paths.get(record.forum)
                    except Exception as exc:
                        result = {"ok": False, "zotero_key": row["zotero_key"],
                                  "error": f"official PDF refresh failed: {exc}"}
                        result.setdefault("zotero_key", row["zotero_key"])
                        results.append(result)
                        failed += 1
                        if not json_output:
                            log(f"  {row['zotero_key']}: FAILED — {result['error']}")
                        continue
                if refresh_path is None:
                    result = {"ok": False, "zotero_key": row["zotero_key"],
                              "error": "official PDF was not downloaded for refresh"}
                    result.setdefault("zotero_key", row["zotero_key"])
                    results.append(result)
                    failed += 1
                    if not json_output:
                        log(f"  {row['zotero_key']}: FAILED — {result['error']}")
                    continue
            result = sync_openreview_record(
                record, profile, pdf_path=refresh_path, zotero_key=row["zotero_key"],
                dry_run=dry_run, zot=zot, library=library,
                replace=refresh_pdf,
                presentation=row.get("presentation", ""))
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
            if result.get("duplicate_keys"):
                log("    WARNING: other Zotero items share this title or "
                    "OpenReview forum: " + ", ".join(result["duplicate_keys"]))
    if json_output:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        log(f"done: {len(rows) - failed} ok, {failed} failed"
            + (" (dry-run)" if dry_run else ""))
    if pdf_tmp is not None:
        pdf_tmp.cleanup()
    return 0 if failed == 0 else 1


def verify_conference_manifest(
    manifest_path: str | Path,
    *,
    check_pdf: bool = False,
    json_output: bool = False,
    log: Callable[[str], None] = print,
    zot: Any = None,
) -> int:
    """Read-only comparison of Zotero items with official OpenReview metadata."""
    def fail(message: str) -> int:
        if json_output:
            print(json.dumps({"ok": False, "error": message},
                             ensure_ascii=False, indent=2))
        else:
            log(f"FAILED: {message}")
        return 1

    try:
        rows = read_conference_manifest(manifest_path)
    except (OSError, ValueError) as exc:
        return fail(str(exc))

    fetch_log = (lambda msg: print(msg, file=sys.stderr)) if json_output else log
    pdf_tmp = tempfile.TemporaryDirectory(prefix="mylibrary-conference-verify-") if check_pdf else None
    pdf_dir = Path(pdf_tmp.name) if pdf_tmp is not None else None
    try:
        initial_ids = list(dict.fromkeys(
            row["forum"] for row in rows if row.get("forum")))
        try:
            fetched = (
                fetch_openreview(
                    initial_ids, out_dir=pdf_dir, download_pdfs=check_pdf,
                    refresh_pdfs=check_pdf, log=fetch_log,
                    continue_on_error=True)
                if initial_ids else OpenReviewFetchResult(records={}, pdf_paths={}))
        except OpenReviewError as exc:
            return fail(str(exc))

        profiles = _profiles_or_default(fetch_log)
        if zot is None:
            try:
                from hydrolitagent.literature.zotero_sync import get_zotero_client
                zot = get_zotero_client()
            except Exception as exc:
                return fail(f"Zotero client unavailable: {exc}")
        try:
            library = ConferenceLibraryIndex.from_zotero(zot)
        except ConferenceSyncError as exc:
            return fail(str(exc))
        gdrive_dir = None
        if check_pdf:
            try:
                from hydrolitagent.literature.zotero_sync import get_gdrive_papers_path
                gdrive_dir = get_gdrive_papers_path()
            except Exception as exc:
                return fail(f"GDrive papers path unavailable: {exc}")

        items: list[dict[str, Any]] = []
        failed = 0
        pdf_current = 0
        pdf_checked = 0
        for row in rows:
            problems: list[str] = []
            warnings: list[str] = []
            record: ConferenceRecord | None = None
            if row.get("input_error"):
                problems.append(row["input_error"])
            else:
                record, problem = _resolve_manifest_record(row, fetched, fetch_log)
                if record is None:
                    problems.append(problem or "OpenReview record not fetched")

            actual: dict[str, Any] | None = None
            item_type = ""
            authors_count = 0
            if record is not None:
                try:
                    actual = library.find(record, zotero_key=row["zotero_key"])
                except ConferenceSyncError as exc:
                    problems.append(str(exc))
                if actual is not None:
                    key = str(actual.get("key") or row["zotero_key"])
                    item_type = str(actual.get("itemType") or "")
                    creators = actual.get("creators") or []
                    authors_count = len(creators) if isinstance(creators, list) else 0
                    expected = apply_conference_fields(
                        actual, record, find_profile(record.venueid, profiles),
                        presentation=row.get("presentation", ""))
                    diffs = sorted(
                        field for field in set(actual) | set(expected)
                        if field not in ("version", "dateModified")
                        and actual.get(field) != expected.get(field))
                    problems.extend(f"metadata differs: {field}" for field in diffs)
                    duplicates = library.duplicates(record, exclude_key=key)
                    if duplicates:
                        warnings.append(
                            "duplicate candidates: " + ", ".join(duplicates))
                    if check_pdf:
                        assert pdf_dir is not None and gdrive_dir is not None
                        official_pdf = fetched.pdf_paths.get(record.forum)
                        if official_pdf is None:
                            try:
                                extra = fetch_openreview(
                                    [record.forum], out_dir=pdf_dir,
                                    download_pdfs=True, refresh_pdfs=True,
                                    log=fetch_log, continue_on_error=True)
                                official_pdf = extra.pdf_paths.get(record.forum)
                            except Exception as exc:
                                warnings.append(f"official PDF unavailable: {exc}")
                        pdf_info: dict[str, Any] = {"status": "unchecked"}
                        if official_pdf is not None:
                            try:
                                from hydrolitagent.literature.zotero_sync import _sha256
                                official_sha = _sha256(official_pdf)
                                children = zot.children(key) or []
                                state = _inspect_pdf_attachments(
                                    [c for c in children
                                     if (c.get("data") or {}).get("itemType") == "attachment"],
                                    Path(gdrive_dir), official_sha)
                            except Exception as exc:
                                warnings.append(f"PDF check failed: {exc}")
                                pdf_info = {"status": "unchecked", "error": str(exc)}
                            else:
                                pdf_info = {"status": state["status"],
                                            "attachment_key": state.get("attachment_key", ""),
                                            "path": state.get("path", ""),
                                            "attached_sha256": state.get("attached_sha256", ""),
                                            "official_sha256": official_sha}
                                pdf_checked += 1
                                if state["status"] == "current":
                                    pdf_current += 1
                                else:
                                    warnings.append(f"PDF {state['status']}")
                        else:
                            warnings.append("official PDF was not checked")
                    else:
                        pdf_info = {"status": "unchecked"}
                else:
                    pdf_info = {"status": "unchecked"}
            else:
                pdf_info = {"status": "unchecked"}

            ok = not problems
            if not ok:
                failed += 1
            item = {
                "zotero_key": row["zotero_key"], "title": record.title if record else row.get("title", ""),
                "item_type": item_type, "authors": authors_count,
                "ok": ok, "problems": problems, "warnings": warnings, "pdf": pdf_info,
            }
            items.append(item)
            if not json_output:
                if ok:
                    log(f"OK   {row['zotero_key']} {item['title'][:80]}")
                else:
                    log(f"FAIL {row['zotero_key']}: {'; '.join(problems)}")
                for warning in warnings:
                    log(f"  WARN {warning}")

        report = {
            "ok": failed == 0,
            "summary": {
                "total": len(rows), "passed": len(rows) - failed, "failed": failed,
                "pdf_checked": pdf_checked, "pdf_current": pdf_current,
            },
            "items": items,
        }
        if json_output:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            log(f"verified: {len(rows) - failed}/{len(rows)} ok")
        return 0 if failed == 0 else 1
    finally:
        if pdf_tmp is not None:
            pdf_tmp.cleanup()
