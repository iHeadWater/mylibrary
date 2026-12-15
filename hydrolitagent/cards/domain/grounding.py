"""Deterministic grounding of model claims in the prepared Markdown.

The Markdown-first pipeline replaces "the model read the PDF" with checkable
evidence: every fact must point at a verbatim quote, the quote must exist in
``paper.md``, and it must fall inside the character range of the page the model
claims. This module implements those rules as pure functions over text.

Deliberate limits:

* matching is exact after NFKC, case folding, whitespace folding and
  Markdown-marker removal; it is not fuzzy, so a paraphrase fails instead of
  sliding through;
* two layout artifacts are forgiven, because neither changes a word: a word
  hyphenated across a line break (``Typ-`` / ``ically``), and a sentence cut by
  a page break (the page marker and the next page's running header sit inside
  it). Both are repaired symmetrically on both sides of a match, and a quote
  may straddle at most one page break, so neither tolerance can turn a
  paraphrase into a match;
* a quote that only matches a heading, a running header or a HTML comment is
  treated as too weak, because such text is easy to guess without reading;
* canaries are found in the Markdown itself, not in a model-supplied list.

Passing these checks proves the output is *grounded in the prepared text*. It
does not prove the model understood the figures, the equations or the science.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hydrolitagent.cards.domain.paper import PageAnchor
from hydrolitagent.cards.domain.reading import (
    AnchorConflict,
    GroundingError,
    QuoteVerdict,
    ReadingCoverage,
    ReadingReceipt,
    SourceLocation,
    VerifiedReading,
)
from hydrolitagent.cards.domain.sentence_index import annotate, citable_pages as _citable_pages
from hydrolitagent.cards.domain.sentence_index import expand
from hydrolitagent.cards.domain.violations import Violation, violation_dicts

# A quote must be long enough that it cannot be a lucky heading match. A CJK
# character carries much more information than a Latin letter, so the two
# thresholds differ.
MIN_CJK_CHARACTERS = 12
MIN_TOTAL_CHARACTERS = 24
DEFAULT_MIN_COVERAGE = 0.8
# A page has to carry this much prose before it counts towards coverage. A
# full-page figure, a nearly empty page or a reference list cannot be quoted,
# so demanding a citation there would only push the model to invent one (#65).
CONTENT_PAGE_MIN_CHARS = 400

_WHITESPACE = re.compile(r"\s+")
_MARKDOWN_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MARKDOWN_MARKERS = re.compile(r"[*_`~]")
# ``⟨P3-S004⟩`` marks a sentence identifier in the numbered paper. It is an
# address, not content: a quote that carries one still has to match the prose.
_SENTENCE_MARKER = re.compile(r"⟨\s*P\d+-[ST]\d{3}\s*⟩")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_CANARY = re.compile(r"<!--\s*reading-canary:\s*(c-[0-9a-f]{8})\s*-->")
_PAGE_MARKER = re.compile(r"<!--\s*page:\s*(\d+)\s*-->")
_HEADING = re.compile(r"^ {0,3}#{1,6}\s+\S")
_ANCHOR_PAGE = re.compile(r"^(?:[Pp](?:age)?|页)?[\s:#_-]*(\d+)$")
# How a reader-facing text points at a page. Only these forms count: a bare
# number in prose ("2021") must never be mistaken for a page.
_CITED_PAGE_ZH = re.compile(r"第\s*(\d{1,3})\s*(?:[–—\-~～至]\s*(\d{1,3})\s*)?页")
_CITED_PAGE_EN = re.compile(
    r"(?:\bpp?\.|\bpages?)\s*(\d{1,3})(?:\s*[–—\-]\s*(\d{1,3}))?", re.IGNORECASE
)
# A hyphen that ends a line: the PDF keeps the hyphen and the line break becomes
# whitespace downstream. Rejoining it is symmetric for both sides of a match.
_SOFT_HYPHEN = re.compile(r"(?<=[^\W\d_])-\s+(?=[^\W\d_])")
# Some publishers spell the same break with U+00AD SOFT HYPHEN, and the space
# after it may be a line break, a space or nothing at all. This stays a separate
# rule on purpose: widening the ASCII one to "\s*" would also merge real hyphens
# ("well-known" into "wellknown"), which is a looser match than this bug.
_SOFT_HYPHEN_ARTIFACT = re.compile(r"(?<=[^\W\d_])\u00ad\s*(?=[^\W\d_])")


def _is_cjk(character: str) -> bool:
    code = ord(character)
    return (
        0x2E80 <= code <= 0x9FFF
        or 0x3040 <= code <= 0x30FF
        or 0x3400 <= code <= 0x4DBF
        or 0xAC00 <= code <= 0xD7AF
        or 0xF900 <= code <= 0xFAFF
    )


def count_cjk(text: str) -> int:
    return sum(1 for character in text if _is_cjk(character))


def normalize_quote(text: str) -> str:
    """Normalise text for literal comparison with the Markdown.

    NFKC folds full-width and compatibility forms; Markdown emphasis, inline
    code fences, backslash escapes and link targets are removed because they are
    rendering markers, not paper content; whitespace is folded so a quote that
    crosses a line break still matches.
    """

    if not isinstance(text, str):
        return ""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = _MARKDOWN_LINK.sub(r"\1", normalized)
    normalized = _MARKDOWN_MARKERS.sub("", normalized)
    normalized = _SENTENCE_MARKER.sub(" ", normalized)
    normalized = normalized.replace("\\", "")
    return _WHITESPACE.sub(" ", normalized).strip()


def search_form(text: str) -> str:
    """Normalise text and repair a word hyphenated across a line break.

    Two spellings of the same artifact are repaired: the ASCII hyphen the PDF
    keeps before a line break, and the U+00AD some publishers emit instead.

    The U+00AD left over after the join is dropped on both sides rather than
    kept, because a quote may end on the artifact itself: the model copies the
    Markdown verbatim, and a trailing U+00AD must not become a mismatch.
    Dropping it can leave whitespace where the artifact stood, so whitespace is
    folded once more at the end: callers repair text that is already repaired
    (page text is joined and repaired again, adjacent pages are concatenated and
    repaired again), so this has to be a fixed point.
    """

    repaired = _SOFT_HYPHEN.sub("", normalize_quote(text))
    repaired = _SOFT_HYPHEN_ARTIFACT.sub("", repaired)
    return _WHITESPACE.sub(" ", repaired.replace("\u00ad", "")).strip()


def _quote_pattern(normalized: str) -> re.Pattern[str]:
    """Matcher for one normalised quote.

    A hyphen in the quote may stand for no hyphen at all, because a genuine
    compound broken across a line (``rainfall-`` / ``runoff``) is rejoined to
    ``rainfallrunoff`` in the page text. Every other character stays literal, so
    a paraphrase still cannot pass. Case is ignored: a model that lifts a
    fragment out of the middle of a sentence capitalises its first letter, and
    that is not a content difference.
    """

    parts: list[str] = []
    for character in normalized:
        if character == "-":
            parts.append("-?")
        elif character == " ":
            parts.append(" ")
        else:
            parts.append(re.escape(character))
    return re.compile("".join(parts), re.IGNORECASE)


def is_quote_too_short(normalized: str) -> bool:
    """True when a quote is too short to prove that the page was read."""

    if count_cjk(normalized) >= MIN_CJK_CHARACTERS:
        return False
    return len(normalized) < MIN_TOTAL_CHARACTERS


def markdown_sha256(markdown: str) -> str:
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def expected_canaries(markdown: str) -> tuple[str, ...]:
    """Every canary the converter embedded in this Markdown, in document order."""

    return tuple(dict.fromkeys(_CANARY.findall(markdown)))


def page_markers(markdown: str) -> tuple[int, ...]:
    """Page numbers named by inline page markers; useful for diagnostics."""

    return tuple(int(value) for value in _PAGE_MARKER.findall(markdown))


def cited_pages(text: str) -> tuple[int, ...]:
    """Page numbers a human-facing text points at, in first-seen order.

    The card body carries no machine identifiers: it says where a statement
    comes from in the words a reader understands ("第 3 页", "pp. 3–4"). This
    reads those mentions back so the caller can check each one against the pages
    the program actually verified.
    """

    found: list[int] = []
    for pattern in (_CITED_PAGE_ZH, _CITED_PAGE_EN):
        for match in pattern.finditer(text or ""):
            first, second = match.group(1), match.group(2)
            candidates = [first, second] if second else [first]
            for value in candidates:
                if value is not None:
                    found.append(int(value))
    return tuple(dict.fromkeys(found))


@dataclass(frozen=True)
class _PageText:
    page: int
    # Normalised prose: comments and empty lines removed, remaining lines joined
    # by a space so a quote spanning a line break still matches.
    joined: str
    # Heading lines dropped. A running header ("Article") sits at the top of
    # every page, so only this text can be joined with the next page's.
    prose: str
    # The same prose before any repair, so two adjacent pages can be joined and
    # repaired once: a page that ends on a hyphenation artifact would otherwise
    # lose the marker during its own page-level repair.
    raw_prose: str
    # Non-space characters in ``raw_prose``: how much text the page really holds.
    prose_chars: int
    # (normalised line, is_heading) for single-line hits.
    lines: tuple[tuple[str, bool], ...]


class PageIndex:
    """Precomputed searchable text for each page anchor.

    Building this once per document keeps verification linear in the number of
    quotes instead of re-normalising every page for every quote.
    """

    def __init__(self, markdown: str, anchors: Sequence[PageAnchor]) -> None:
        self.pages: tuple[_PageText, ...] = tuple(
            self._page_text(markdown, anchor) for anchor in anchors
        )
        # Parallel to ``pages``: what the converter decided this page is.
        self.roles: tuple[str, ...] = tuple(anchor.role for anchor in anchors)
        # Parallel to ``pages``: where the characters came from. A quote found on
        # a recognised page proves the recogniser read those characters, not that
        # the printed page carries them (#72).
        self.sources: tuple[str, ...] = tuple(anchor.source for anchor in anchors)
        # A sentence that crosses a page break is split by the page marker and
        # by the running header of the next page, so it matches no single page.
        # Joining each adjacent pair of prose texts restores exactly one such
        # boundary; a quote that needs more than one page is still rejected.
        # The join uses the unrepaired prose and repairs once afterwards, so an
        # artifact sitting on the last line of the left page still rejoins.
        # ``boundary`` is where the left page's prose ends, in the joined text:
        # repairing a hyphen across the break shifts the right side by a few
        # characters, which ``match.start() < boundary <= match.end()`` still
        # brackets correctly.
        self._spans: tuple[tuple[int, int, str, int], ...] = tuple(
            (
                left.page,
                right.page,
                search_form(f"{left.raw_prose} {right.raw_prose}"),
                len(left.prose),
            )
            for left, right in zip(self.pages, self.pages[1:])
            if left.prose and right.prose
        )
        # Whole-document text for the "exists but not on this page" check.
        # Heading lines are dropped: a running header repeats at the top of
        # every page and would otherwise sit inside a sentence that crosses a
        # page break, making a present quote look invented.
        self._normalized_all = search_form(
            " ".join(
                line
                for line in _COMMENT.sub(" ", markdown).splitlines()
                if not _HEADING.match(line)
            )
        )

    def page_source(self, page: int | None) -> str:
        """Provenance of one page, ``native`` when the page is unknown."""

        if page is None or not 1 <= page <= len(self.sources):
            return "native"
        return self.sources[page - 1]

    def content_pages(
        self, min_chars: int = CONTENT_PAGE_MIN_CHARS, citable: frozenset[int] | None = None
    ) -> tuple[int, ...]:
        """Pages that hold enough prose to be quoted, excluding back matter.

        Coverage is measured against these pages only. A reference list or a
        full-page figure carries nothing a card could quote, and counting it
        would make the threshold unmeetable except by inventing a citation.
        """

        pages = [
            page.page
            for page, role in zip(self.pages, self.roles)
            if role in ("body", "front_matter")
            and page.prose_chars >= min_chars
            and (citable is None or page.page in citable)
        ]
        return tuple(sorted(set(pages)))

    @staticmethod
    def _page_text(markdown: str, anchor: PageAnchor) -> _PageText:
        raw = markdown[anchor.char_start:anchor.char_end]
        prose_lines: list[tuple[str, bool]] = []
        cleaned_lines: list[tuple[str, bool]] = []
        for line in raw.splitlines():
            if not line.strip() or not _COMMENT.sub("", line).strip():
                continue
            cleaned = _COMMENT.sub(" ", line)
            normalized = search_form(cleaned)
            if not normalized:
                continue
            is_heading = bool(_HEADING.match(line))
            prose_lines.append((normalized, is_heading))
            cleaned_lines.append((cleaned, is_heading))
        raw_prose = " ".join(
            text for text, is_heading in cleaned_lines if not is_heading
        )
        return _PageText(
            page=anchor.page,
            # Join first, then repair: the hyphenation artifact spans two lines,
            # so joining already-normalised lines would delete the marker before
            # the join could use it and leave "be tween" behind.
            joined=search_form(" ".join(text for text, _ in cleaned_lines)),
            prose=search_form(raw_prose),
            raw_prose=raw_prose,
            prose_chars=len("".join(raw_prose.split())),
            lines=tuple(prose_lines),
        )

    def locations(self, normalized_quote: str) -> tuple[tuple[int, bool], ...]:
        """(page, matched_in_prose) for every page containing the quote."""

        if not normalized_quote:
            return ()
        pattern = _quote_pattern(normalized_quote)
        found: list[tuple[int, bool]] = []
        for page in self.pages:
            if not page.joined or not pattern.search(page.joined):
                continue
            single_line_hits = [
                is_heading for line, is_heading in page.lines if pattern.search(line)
            ]
            # A quote that only matches heading lines is guessable from a table
            # of contents; a multi-line quote has no single-line hit at all and
            # is therefore treated as prose.
            heading_only = bool(single_line_hits) and all(single_line_hits)
            found.append((page.page, not heading_only))
        return tuple(found)

    def span_pages(self, normalized_quote: str) -> tuple[tuple[int, int], ...]:
        """(left, right) for each adjacent pair the quote genuinely straddles.

        A match lying wholly inside one side proves nothing about the page
        break: it would be a page-local quote interrupted by a heading, which
        ``locations`` already refused. Only a match that starts on the left page
        and ends on the right one crosses the boundary.
        """

        if not normalized_quote:
            return ()
        pattern = _quote_pattern(normalized_quote)
        found: list[tuple[int, int]] = []
        for left, right, text, boundary in self._spans:
            if any(
                match.start() < boundary <= match.end()
                for match in pattern.finditer(text)
            ):
                found.append((left, right))
        return tuple(found)

    def contains_anywhere(self, normalized_quote: str) -> bool:
        if not normalized_quote:
            return False
        return bool(_quote_pattern(normalized_quote).search(self._normalized_all))


def verify_quote(
    quote: Any, markdown: str, anchors: Sequence[PageAnchor]
) -> QuoteVerdict:
    """Check one quote against the Markdown and the page anchors."""

    return _verify_quote(PageIndex(markdown, anchors), quote)


def _verify_quote(index: PageIndex, quote: Any) -> QuoteVerdict:
    if not isinstance(quote, str):
        return QuoteVerdict(False, "QUOTE_TOO_WEAK", None)
    normalized = normalize_quote(quote)
    if not normalized or is_quote_too_short(normalized):
        return QuoteVerdict(False, "QUOTE_TOO_WEAK", None)
    searchable = search_form(quote)
    locations = index.locations(searchable)
    prose_pages = tuple(page for page, in_prose in locations if in_prose)
    if prose_pages:
        return QuoteVerdict(True, None, prose_pages[0], prose_pages)
    if locations:
        return QuoteVerdict(False, "QUOTE_TOO_WEAK", locations[0][0])
    spans = index.span_pages(searchable)
    if spans:
        # The quote is verbatim but crosses one page break. Both pages carry
        # part of it, so a claim of either page is satisfied.
        left, right = spans[0]
        return QuoteVerdict(True, None, left, (left, right))
    if index.contains_anywhere(searchable):
        # Present in the document but outside every page range: the reading
        # order or the anchor map is wrong, not the model's quote.
        return QuoteVerdict(False, "ANCHOR_MISMATCH", None)
    return QuoteVerdict(False, "QUOTE_NOT_FOUND", None)


def declared_page(location: SourceLocation) -> int | None:
    """Page number the model attached to a quote, if it named one."""

    if location.pdf_page is not None:
        return location.pdf_page
    if not location.anchor:
        return None
    match = _ANCHOR_PAGE.match(location.anchor.strip())
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class ReadingAudit:
    """Every grounding problem in one answer, plus the coverage it reached.

    ``reading`` is ``None`` whenever ``violations`` is non-empty: a receipt with
    a bad quote is not evidence, and a caller must not be able to read it as one
    by accident.
    """

    reading: VerifiedReading | None
    violations: tuple[Violation, ...] = ()
    coverage: ReadingCoverage | None = None
    # Legacy fields of the first violation, so the strict entry point keeps the
    # detail its callers already read (``location_index``, ``missing_canaries``).
    detail: dict[str, Any] = field(default_factory=dict)
    # Quotes excluded under a bounded tolerance. They are not evidence, but they
    # no longer block a reading whose remaining quotes and coverage hold up.
    excluded: tuple[Violation, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.violations


def audit_reading(
    receipt: Any,
    markdown: str,
    anchors: Sequence[PageAnchor],
    *,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
    quotes_verified: bool = True,
    max_failed_quotes: int | None = 0,
) -> ReadingAudit:
    """Collect every grounding problem instead of raising on the first one.

    A receipt that cannot be parsed, a digest mismatch or missing canaries stop
    the audit immediately: without them the quotes are checked against the wrong
    text, so every later result would be noise. Everything else -- each quote
    and the coverage the answer reaches -- is reported in full, because a repair
    step has to see all of it in one round.
    """

    if not 0.0 <= min_coverage <= 1.0:
        raise ValueError("min_coverage 必须在 0 到 1 之间")
    parsed = (
        ReadingReceipt.from_mapping(receipt)
        if isinstance(receipt, Mapping)
        else receipt if isinstance(receipt, ReadingReceipt) else None
    )
    if parsed is None:
        return _preflight(
            "INCOMPLETE_MARKDOWN_READ",
            "reading_receipt",
            "模型没有返回可解析的阅读回执（reading_receipt）",
        )
    if not anchors:
        return _preflight(
            "INCOMPLETE_MARKDOWN_READ", "paper.md", "转换结果没有页锚点，无法核对阅读范围"
        )
    actual_digest = markdown_sha256(markdown)
    if parsed.markdown_sha256 != actual_digest:
        return _preflight(
            "MARKDOWN_SHA_MISMATCH",
            "reading_receipt.markdown_sha256",
            "模型回显的 paper.md 摘要与本次转换结果不一致",
            actual_digest,
            parsed.markdown_sha256 or "未提供",
            {"declared": parsed.markdown_sha256, "actual": actual_digest},
        )
    expected = expected_canaries(markdown)
    if not expected:
        return _preflight(
            "INCOMPLETE_MARKDOWN_READ",
            "paper.md",
            "转换结果没有完整性 canary，无法证明模型读到了文档首尾",
        )
    seen = set(parsed.canaries_seen)
    missing = [token for token in expected if token not in seen]
    if missing:
        return _preflight(
            "INCOMPLETE_MARKDOWN_READ",
            "reading_receipt.canaries_seen",
            "模型没有回显全部完整性 canary，不能证明读到了全文",
            f"回显全部 {len(expected)} 个",
            "缺 " + "、".join(missing),
            {"missing_canaries": missing},
        )
    if not parsed.source_locations:
        return _preflight(
            "QUOTE_NOT_FOUND", "source_locations", "模型没有给出任何可核对的原文引文"
        )

    index = PageIndex(markdown, anchors)
    verified_pages: set[int] = set()
    conflicts: list[AnchorConflict] = []
    violations: list[Violation] = []
    first_detail: dict[str, Any] = {}
    verified_quotes = 0
    weak_pages: set[int] = set()
    weak_quotes = 0
    body_pages = {anchor.page for anchor in anchors}

    def record(page: int) -> None:
        """Count one quote as evidence, noting when its page was recognised.

        A recognised page is still evidence of what the card read -- otherwise a
        scanned paper could never be carded at all -- but its quotes are counted
        separately so the card can say which pages a human must double-check
        against the scan (#72).
        """

        nonlocal weak_quotes
        verified_pages.add(page)
        if index.page_source(page) != "native":
            weak_pages.add(page)
            weak_quotes += 1
    for position, location in enumerate(parsed.source_locations):
        if not quotes_verified:
            # The text came from a sentence identifier the program resolved, so
            # it is the paper's own text by construction (#65). What still has to
            # hold: a non-empty quote and a page that exists in this document.
            page = declared_page(location)
            if not normalize_quote(location.quote):
                violations.append(Violation(
                    "QUOTE_NOT_FOUND", f"source_locations[{position}]",
                    "第 " + str(position + 1) + " 条证据没有正文", "非空句子", "空"))
                continue
            if page is None or page not in body_pages:
                violations.append(Violation(
                    "QUOTE_NOT_FOUND", f"source_locations[{position}]",
                    "第 " + str(position + 1) + " 条证据的页码不在本文范围内",
                    "1–" + str(max(body_pages) if body_pages else 0), str(page)))
                continue
            record(page)
            verified_quotes += 1
            continue
        # A location without a quote is rejected by ``_verify_quote`` as too
        # weak. Statements with no location simply omit the entry instead.
        verdict = _verify_quote(index, location.quote)
        if not verdict.ok or verdict.page is None:
            if not first_detail:
                first_detail = {
                    "location_index": position,
                    "quote_length": len(normalize_quote(location.quote)),
                    "declared_page": declared_page(location),
                    "found_page": verdict.page,
                }
            expected_text, actual_text = _quote_expectation(verdict, location)
            violations.append(
                Violation(
                    verdict.reason or "QUOTE_NOT_FOUND",
                    f"source_locations[{position}]",
                    _quote_message(verdict.reason, position),
                    expected_text,
                    actual_text,
                )
            )
            continue
        claimed = declared_page(location)
        if claimed is not None and claimed not in verdict.pages:
            # The quote is real but the page label is wrong. It is excluded from
            # the evidence -- it proves nothing about the claimed page -- and
            # recorded as a conflict instead of discarding the whole run.
            conflicts.append(
                AnchorConflict(
                    location_index=position,
                    declared_page=claimed,
                    found_page=verdict.page,
                )
            )
            continue
        record(claimed if claimed is not None else verdict.page)
        verified_quotes += 1

    coverage = _coverage(
        anchors,
        verified_pages,
        min_coverage=min_coverage,
        total_quotes=len(parsed.source_locations),
        verified_quotes=verified_quotes,
        failed_quotes=len(violations),
        content_pages=index.content_pages(citable=_citable_pages(markdown)),
    )
    allowed = max_failed_quotes
    if allowed is None:
        # Bounded tolerance for layout artifacts: a two-column PDF can interleave
        # a figure beside the body, so a correctly read sentence is not verbatim
        # in the converted text. The excluded quote is never used as evidence.
        allowed = max(1, len(parsed.source_locations) // 10)
    if len(violations) > allowed:
        return ReadingAudit(None, tuple(violations), coverage, first_detail)
    # Excluded quotes do not count against coverage: they are kept in
    # ``audit.excluded`` for the report, not silently turned into page evidence.
    # A passing reading whose evidence includes recognised pages is still
    # accepted, but it never claims to be VERIFIED (#72).
    if coverage.quote_coverage >= min_coverage:
        status = "OCR_ASSISTED" if weak_quotes else "VERIFIED"
    else:
        status = "PARTIAL"
    return ReadingAudit(
        VerifiedReading(
            status=status,
            read_mode=parsed.read_mode,
            model_claimed_status=parsed.model_claimed_status,
            verified_pages=tuple(sorted(verified_pages)),
            verified_quotes=verified_quotes,
            quote_coverage=coverage.quote_coverage,
            canaries_ok=True,
            min_coverage=min_coverage,
            anchor_conflicts=tuple(conflicts),
            self_report=parsed.self_report,
            content_pages=tuple(
                sorted(set(coverage.covered_pages) | set(coverage.missing_pages))
            ),
            weak_quotes=weak_quotes,
            weak_pages=tuple(sorted(weak_pages)),
        ),
        (),
        coverage,
        {},
        tuple(violations),
    )


def verify_reading(
    receipt: Any,
    markdown: str,
    anchors: Sequence[PageAnchor],
    *,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
    max_failed_quotes: int | None = 0,
) -> VerifiedReading:
    """Accept or reject a runner's reading receipt.

    Raises ``GroundingError`` on a hard failure (digest, canaries, any quote) and
    carries the full violation list in ``detail["violations"]``. Returns a
    ``VerifiedReading`` whose ``status`` is ``PARTIAL`` when fewer than
    ``min_coverage`` of the body pages are backed by a verified quote.
    """

    audit = audit_reading(
        receipt, markdown, anchors,
        min_coverage=min_coverage, max_failed_quotes=max_failed_quotes,
    )
    if audit.violations:
        raise _grounding_error(audit)
    assert audit.reading is not None  # no violations means the audit built one
    return audit.reading


def audit_reading_output(
    output: Any,
    markdown: str,
    anchors: Sequence[PageAnchor],
    *,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
    max_failed_quotes: int | None = 0,
) -> ReadingAudit:
    """Audit one reading answer, resolving sentence identifiers first.

    Both executors call this -- the one-shot runner and the file-based session --
    so an answer means the same thing whichever wrote ``response.json``. When
    every location cites an identifier, the quoted text is the document's own by
    construction and the program skips re-searching for it; an identifier that
    does not exist becomes a violation instead of a guessed quote.

    Nothing about a repairable answer is raised here: the caller decides whether
    to ask again. Only text that does not look like an answer at all fails inside
    ``audit_reading`` as a preflight violation.
    """

    locations = output.get("source_locations") if isinstance(output, Mapping) else None
    expanded = output
    used_identifiers = False
    problems: list[dict[str, Any]] = []
    if isinstance(locations, list) and locations and all(
        isinstance(location, Mapping) and location.get("sentence_ids")
        for location in locations
    ):
        _, index = annotate(markdown)
        expanded, problems = expand(locations, index)
        used_identifiers = True
    if problems:
        return ReadingAudit(None, tuple(_as_violation(item) for item in problems), None)
    if used_identifiers:
        expanded = {**output, "source_locations": expanded}
    return audit_reading(
        ReadingReceipt.from_output(expanded), markdown, anchors,
        min_coverage=min_coverage, quotes_verified=not used_identifiers,
        max_failed_quotes=max_failed_quotes,
    )


def _as_violation(problem: Mapping[str, Any]) -> Violation:
    return Violation(
        code=str(problem.get("code")),
        path=str(problem.get("path") or ""),
        message=str(problem.get("message") or ""),
        expected=problem.get("expected"),
        actual=problem.get("actual"),
    )


def _preflight(
    code: str,
    path: str,
    message: str,
    expected: str | None = None,
    actual: str | None = None,
    detail: dict[str, Any] | None = None,
) -> ReadingAudit:
    """A failure that makes the quote checks meaningless, so they are not run."""

    return ReadingAudit(
        None, (Violation(code, path, message, expected, actual),), None, detail or {}
    )


def _coverage(
    anchors: Sequence[PageAnchor],
    verified_pages: set[int],
    *,
    min_coverage: float,
    total_quotes: int,
    verified_quotes: int,
    failed_quotes: int,
    content_pages: Sequence[int] | None = None,
) -> ReadingCoverage:
    body_pages = [anchor.page for anchor in anchors if anchor.role == "body"]
    all_pages = [anchor.page for anchor in anchors]
    # Prefer the pages that actually carry prose; fall back to every body page
    # when the document is too scan-like for that filter to say anything.
    denominator = list(content_pages or []) or body_pages or all_pages
    covered = tuple(page for page in denominator if page in verified_pages)
    # ``required_pages`` is the smallest count that clears the threshold under
    # the same rounding the status uses, so the number a repair step is told to
    # reach is exactly the number that flips the status.
    required = (
        next(
            (
                count
                for count in range(1, len(denominator) + 1)
                if round(count / len(denominator), 4) >= min_coverage
            ),
            len(denominator),
        )
        if denominator
        else 0
    )
    return ReadingCoverage(
        min_coverage=min_coverage,
        required_pages=required,
        quote_coverage=round(len(covered) / len(denominator), 4) if denominator else 0.0,
        covered_pages=covered,
        missing_pages=tuple(page for page in denominator if page not in verified_pages),
        total_quotes=total_quotes,
        verified_quotes=verified_quotes,
        failed_quotes=failed_quotes,
    )


def _quote_expectation(
    verdict: QuoteVerdict, location: SourceLocation
) -> tuple[str, str]:
    """The comparison a repair step needs to fix one rejected quote.

    The rejected text is quoted back: a model told only "第 32 条找不到" cannot
    tell which of its forty quotes that is, and a real run showed it answering
    with the same invented sentence three attempts in a row.
    """

    quote = normalize_quote(location.quote)
    snippet = quote[:60] + ("…" if len(quote) > 60 else "")
    if verdict.reason == "QUOTE_TOO_WEAK":
        return (
            f"至少 {MIN_TOTAL_CHARACTERS} 字的正文原文（中文至少 {MIN_CJK_CHARACTERS} 字）",
            f"{len(quote)} 字，或只命中标题/页眉：{snippet}",
        )
    if verdict.reason == "ANCHOR_MISMATCH":
        return (
            "引文落在所声称页面的正文范围内",
            f"文档里有这句但不在任何页锚点内（{len(quote)} 字）：{snippet}",
        )
    claimed = declared_page(location)
    where = f"声明第 {claimed} 页" if claimed else "未声明页"
    return ("原文中逐字存在的句子", f"未找到（{where}，{len(quote)} 字）：{snippet}")


def _grounding_error(audit: ReadingAudit) -> GroundingError:
    first = audit.violations[0]
    return GroundingError(
        first.code,
        first.message,
        detail={**audit.detail, "violations": violation_dicts(audit.violations)},
    )


_MESSAGES = {
    "QUOTE_NOT_FOUND": "引文在 paper.md 中找不到；不得引用转换结果之外的内容",
    "ANCHOR_MISMATCH": "引文所在页与页锚点不一致，无法确认它来自所声称的页面",
    "QUOTE_TOO_WEAK": "引文过短或只命中标题/页眉，不能证明该页已被阅读",
}


def _quote_message(reason: str | None, position: int) -> str:
    base = _MESSAGES.get(reason or "", "引文未被接受")
    return f"第 {position + 1} 条引文未通过接地校验：{base}"


__all__ = [
    "CONTENT_PAGE_MIN_CHARS",
    "DEFAULT_MIN_COVERAGE",
    "ReadingAudit",
    "audit_reading",
    "MIN_CJK_CHARACTERS",
    "MIN_TOTAL_CHARACTERS",
    "PageIndex",
    "cited_pages",
    "count_cjk",
    "declared_page",
    "expected_canaries",
    "is_quote_too_short",
    "markdown_sha256",
    "normalize_quote",
    "page_markers",
    "search_form",
    "verify_quote",
    "verify_reading",
]
