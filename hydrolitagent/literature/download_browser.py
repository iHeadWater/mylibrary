"""Browser-download flows for paywalled publishers (internal, no CLI).

Moved out of ``scripts/download_paper.py`` so the download logic lives in an
importable, testable package module. ``download_pdf.py`` orchestrates and
imports this module lazily; this module offers no console entry point.

The flows here are the battle-tested publisher automations:

- curl-first for open-access sources (Copernicus, science.org) — delegated to
  ``download_pdf``; no browser needed.
- Browser automation for Cloudflare/verification-protected publishers.
  Prefers the MCP browser profile (stable, rich cookies) over the stealth temp
  profile. The stealth launch (real Chrome channel, no automation flags, masked
  navigator.webdriver) is the fallback when MCP profile is unavailable.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from hydrolitagent.literature.download_pdf import (
    copernicus_pdf_urls,
    curl_download,
    curl_with_cookies,
    is_pdf_file,
    pii_to_sciencedirect_url,
    unpaywall_is_oa,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MCP_BASE = Path.home() / "AppData/Local/ms-playwright-mcp"

# Headless Chromium advertises "HeadlessChrome" in its UA; sciengine and CNKI
# answer that with an empty page shell, so override it while staying headless.
_HEADLESS_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _temp_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write-probe-{os.getpid()}"
        probe.write_bytes(b"x")
        probe.unlink()
        return True
    except OSError:
        return False


def ensure_browser_temp() -> Path:
    """Return a temp dir Playwright can actually create its scratch files in.

    Sandboxed runs can hand the process a read-only or non-existent ``TEMP``;
    Playwright then dies with ``EPERM``/``ENOENT`` on ``mkdtemp`` before the
    browser starts. Playwright reads ``TEMP`` directly, so checking
    ``tempfile.gettempdir()`` alone is not enough — the environment has to be
    writable too. Fall back to ``<repo>/.cache/pw-tmp`` (gitignored) and point
    the environment there.
    """
    candidates = [Path(os.environ[key]) for key in ("TEMP", "TMP", "TMPDIR")
                  if os.environ.get(key)]
    candidates.append(Path(tempfile.gettempdir()))
    for candidate in candidates:
        if _temp_dir_writable(candidate):
            for key in ("TEMP", "TMP", "TMPDIR"):
                os.environ[key] = str(candidate)
            tempfile.tempdir = str(candidate)
            return candidate
    fallback = REPO_ROOT / ".cache" / "pw-tmp"
    fallback.mkdir(parents=True, exist_ok=True)
    for key in ("TEMP", "TMP", "TMPDIR"):
        os.environ[key] = str(fallback)
    tempfile.tempdir = str(fallback)
    log(f"  browser temp fallback: {fallback}")
    return fallback

# First attempt runs headless (no window); only a challenge that does not clear
# escalates to a visible window with one instruction for the human.
HEADLESS_FIRST = True

# Publishers whose flow cannot work without a visible, human-verified session.
# ScienceDirect answers a headless navigation with ERR_ABORTED and never shows
# a challenge, so a headless attempt is pure waiting — go straight to headed.
# 10.1175 (AMS) fronts every page with an AWS WAF image grid, so a headless
# attempt is not a real try — it only adds requests that count against the
# WAF's bot scoring before the visible attempt runs.
HEADED_ONLY_PREFIXES = frozenset({"10.1016", "10.3724", "10.1175"})

# AMS (CloudFront + AWS WAF) also remembers a flagged browser profile: once the
# MCP profile trips the WAF, that profile keeps getting the 403 block page even
# after the rate limit cools down, while the clean stealth profile still passes
# the verification and loads the article. Prefer stealth for these prefixes.
STEALTH_FIRST_PREFIXES = frozenset({"10.1175"})

# Prefixes known to render their content client-side. Only these pay the
# toolbar-render wait; every other site must not be slowed down by it.
SPA_PREFIXES = frozenset({"10.3724"})

# Sites whose PDF only appears after clicking their own control (and may take a
# while to answer). Capture the application/pdf response instead of guessing URLs.
PDF_RESPONSE_TIMEOUT_S = 120
# sciengine can take several minutes to produce the PDF on a slow day.
PDF_RESPONSE_TIMEOUT_SPA_S = 300
PDF_RESPONSE_PROGRESS_S = 15
PDF_CONTROL_WAIT_S = 20  # SPA toolbars render a few seconds in
PDF_CONTROL_SETTLE_S = 2  # click handlers bind after the control renders
PDF_SPA_SETTLE_S = 10  # SPA toolbars are interactive well after they render
PDF_RESPONSE_RECLICK_S = 45  # re-click once if nothing came back

# Only explicit preview/download controls. A bare "href contains pdf" anchor
# matches supplementary files and paywalled links on ordinary article pages,
# which would turn capture into a 120 s blocker with side effects.
PDF_CONTROL_SELECTORS = (
    "a:has-text('预览PDF')",
    "a:has-text('预览 PDF')",
    "a:has-text('Preview PDF')",
    "button:has-text('Preview PDF')",
    "button:has-text('Download PDF')",
    "[aria-label*='Preview PDF' i]",
    "[aria-label*='Download PDF' i]",
)

# Prefixes that have their own flow and navigate the page themselves. They must
# NOT be pre-navigated: the entry navigation leaves a redirect chain in flight,
# and the flow's own goto is then aborted (ERR_ABORTED on ScienceDirect).
SCRIPTED_PREFIXES = frozenset(
    {"10.1016", "10.1029", "10.1002", "10.1175", "10.1038", "10.2139"}
)

HEADLESS_CHALLENGE_GRACE_S = 15
HEADED_CHALLENGE_TIMEOUT_S = 300
GENERIC_DOWNLOAD_TIMEOUT_MS = 30_000

# Title markers that mean "an anti-bot interstitial is showing". These read as
# interstitial copy, so they are safe to gate on before any flow runs: a real
# paper title is very unlikely to say "请稍候" or "are you a robot".
# Keep them specific — a bare "verification" also matches ordinary titles such
# as "Verification of a streamflow model".
ENTRY_TITLE_MARKERS = (
    "just a moment",
    "请稍候",
    "人机验证",
    "安全验证",
    "验证码",
    "verify you are human",
    "checking your browser",
    "are you a robot",
)

# Weaker signals that would also match plausible paper titles ("Security check
# of levee systems"). Used once a flow is running, where waiting is bounded and
# the flow can press its own verification button — never for the entry gate.
CHALLENGE_TITLE_MARKERS = ENTRY_TITLE_MARKERS + (
    "security check",
    "human verification",
    # CNKI-family sites answer a too-fast request with a slider interstitial.
    "安全验证",
    "拖动滑块",
    # AWS WAF's image-grid challenge, which AMS serves with a localized title
    # ("我们需要确认您是人类"). Matched on the confirmation phrase rather than a
    # whole title so the other localizations are covered too.
    "确认您是人类",
    "確認您是人類",
    "verify you are human",
)

# Visible challenge DOM nodes. Deliberately Cloudflare-specific: a generic
# [class*="captcha"] also matches benign site-wide widgets such as Google's
# `grecaptcha-badge`, which would make ordinary pages look challenged.
CHALLENGE_DOM_JS = """() => !!Array.from(document.querySelectorAll(
  '#challenge-form, #challenge-stage, #cf-challenge-running, '
  + '.cf-browser-verification, iframe[src*="challenges.cloudflare.com"], '
  + 'iframe[title*="challenge" i]'
)).find(el => el.offsetParent !== null || el.getClientRects().length)"""

# PDF candidates discovered on an article page, in priority order.
PDF_CANDIDATES_JS = """() => {
  const out = [];
  const push = (u) => { try { if (u) out.push(new URL(u, location.href).href); } catch (e) {} };
  const meta = document.querySelector('meta[name="citation_pdf_url"]');
  if (meta) push(meta.content);
  document.querySelectorAll('link[rel="alternate"][type="application/pdf"]')
    .forEach(l => push(l.href));
  const re = /\\.pdf($|\\?)|pdfdirect|pdfft|downloadpdf|epdf|article-pdf/i;
  document.querySelectorAll('a[href]').forEach(a => {
    const text = (a.textContent || '') + ' ' + (a.getAttribute('aria-label') || '');
    if (re.test(a.href) || /download\\s*pdf|下载/i.test(text)) push(a.href);
  });
  return [...new Set(out)].slice(0, 10);
}"""

ANCHOR_JS = """() => {
  const a = document.createElement('a');
  a.href = window.location.href;
  a.download = 'temp_pdf_download.pdf';
  document.body.appendChild(a);
  a.click();
  a.remove();
}"""


def log(msg: str) -> None:
    print(msg, flush=True)


def find_mcp_profile() -> Path | None:
    """Find the most recently used MCP browser profile directory."""
    if not MCP_BASE.exists():
        return None
    profiles = sorted(MCP_BASE.glob("mcp-chrome-*"), key=lambda p: p.stat().st_mtime, reverse=True)
    return profiles[0] if profiles else None


# ---------------------------------------------------------------------------
# Stealth browser (real Chrome, automation flags stripped)
# ---------------------------------------------------------------------------

STEALTH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
]


async def launch_stealth(playwright, downloads_dir: Path, *, headless: bool = True):
    """Launch a persistent context that Cloudflare/AMS verification auto-passes."""
    kwargs = dict(
        user_data_dir=str(ensure_browser_temp() / "pw-download-paper-profile"),
        headless=headless,
        ignore_default_args=["--enable-automation"],
        downloads_path=str(downloads_dir),
        viewport={"width": 1280, "height": 900},
        user_agent=_HEADLESS_UA if headless else None,
        args=STEALTH_ARGS,
    )
    try:
        ctx = await playwright.chromium.launch_persistent_context(
            channel="chrome", **kwargs
        )
    except Exception:
        ctx = await playwright.chromium.launch_persistent_context(**kwargs)
    await ctx.add_init_script(
        'Object.defineProperty(navigator, "webdriver", {get: () => undefined});'
    )
    return ctx


async def launch_mcp(playwright, downloads_dir: Path, *, headless: bool = True):
    """Launch using the MCP browser profile (stable, rich cookies, no webdriver mask needed)."""
    ensure_browser_temp()
    mcp_profile = find_mcp_profile()
    if not mcp_profile:
        raise FileNotFoundError("MCP profile not found")
    return await playwright.chromium.launch_persistent_context(
        user_data_dir=str(mcp_profile),
        headless=headless,
        user_agent=_HEADLESS_UA if headless else None,
        downloads_path=str(downloads_dir),
        viewport={"width": 1280, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
    )


async def new_page(ctx):
    return ctx.pages[0] if ctx.pages else await ctx.new_page()


async def challenge_pending(page, markers=CHALLENGE_TITLE_MARKERS) -> bool:
    """True when the page is showing an anti-bot challenge."""
    try:
        title = (await page.title() or "").lower()
    except Exception:
        title = ""
    if any(marker in title for marker in markers):
        return True
    try:
        return bool(await page.evaluate(CHALLENGE_DOM_JS))
    except Exception:
        return False


async def wait_challenge_clear(page, timeout_s: int = 90, poll_s: float = 2.0,
                               markers=CHALLENGE_TITLE_MARKERS) -> bool:
    """Poll until the challenge clears.

    Returns True when clear and False on timeout — callers must be able to tell
    the two apart to decide whether to escalate to a visible browser.
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not await challenge_pending(page, markers):
            return True
        await asyncio.sleep(poll_s)
    return False


async def goto_download(page, url: str, dest: Path, timeout_ms: int = 150_000) -> bool:
    """Navigate and let the navigation become the download.

    Playwright reports a download-instead-of-navigation as an error from
    ``goto`` ("Download is starting"), which is the expected case here.
    """
    try:
        async with page.expect_download(timeout=timeout_ms) as dl_info:
            try:
                await page.goto(url, timeout=60_000, wait_until="commit")
            except Exception:
                pass
        await (await dl_info.value).save_as(str(dest))
        return True
    except Exception as e:
        log(f"  goto_download: {type(e).__name__} {str(e)[:80]}")
        return False


async def _find_pdf_control(page):
    """The page's own PDF/preview control, if it exposes one."""
    for selector in PDF_CONTROL_SELECTORS:
        try:
            loc = page.locator(selector).first
            if await loc.count() and await loc.is_visible():
                return loc
        except Exception:
            continue
    return None


async def capture_pdf_response(ctx, page, dest: Path, *,
                               timeout_s: float = PDF_RESPONSE_TIMEOUT_S,
                               control_wait_s: float = 0,
                               settle_s: float | None = None) -> bool:
    """Click the page's PDF control and capture the resulting PDF response.

    For single-page-app publishers the PDF is not reachable at a guessable URL:
    the page itself requests it (often via a redirect chain, sometimes into a new
    tab) and the browser renders it inline. Watching the context for an
    `application/pdf` response captures it regardless of the internal routing.
    """
    # SPAs render their toolbar a few seconds in; poll briefly before giving up.
    deadline = time.time() + control_wait_s
    control = await _find_pdf_control(page)
    while control is None and time.time() < deadline:
        await asyncio.sleep(1)
        control = await _find_pdf_control(page)
    if control is None:
        return False

    done = asyncio.Event()
    found: dict[str, object] = {}

    def _content_type(resp) -> str:
        try:
            return str((resp.headers or {}).get("content-type", "")).lower()
        except Exception:
            return ""

    def on_response(resp):
        # Record only the URL. Playwright cannot reliably hand back the body of
        # a response that renders an inline PDF navigation, so fetch it below
        # through the context (which carries the session cookies).
        try:
            if "application/pdf" not in _content_type(resp):
                return
            if getattr(resp, "status", 200) != 200:
                return  # 206 = range request, a fragment rather than the file
            if not found:
                found["url"] = resp.url
                found["resp"] = resp
                done.set()
        except Exception:
            pass

    ctx.on("response", on_response)
    started = time.time()
    next_log = started + PDF_RESPONSE_PROGRESS_S
    try:
        settle = PDF_CONTROL_SETTLE_S if settle_s is None else settle_s
        if settle:
            await asyncio.sleep(settle)
        log("  clicking the page's own PDF control")
        await control.click(timeout=10_000)
        last_click = time.time()
        while not done.is_set():
            remaining = started + timeout_s - time.time()
            if remaining <= 0:
                log(f"  等待 PDF 响应超时({int(timeout_s)}s)")
                return False
            try:
                await asyncio.wait_for(done.wait(), timeout=min(1.0, remaining))
            except asyncio.TimeoutError:
                pass
            if not done.is_set() and time.time() >= next_log:
                log(f"  等待 PDF 响应… (已等 {int(time.time() - started)}s)")
                next_log += PDF_RESPONSE_PROGRESS_S
            if not done.is_set() and time.time() - last_click >= PDF_RESPONSE_RECLICK_S:
                # The first click may have landed before the handler was bound.
                log("  no response yet; clicking again")
                try:
                    await control.click(timeout=10_000)
                except Exception:
                    pass
                last_click = time.time()

        url = str(found.get("url") or "")
        if not url:
            return False
        log(f"  PDF response seen: {url[:100]}")
        if await fetch_pdf_bytes(ctx, url, dest, referer=page.url,
                                 timeout_ms=PDF_FETCH_TIMEOUT_MS):
            return True
        # Some sites sign/consume the URL; the response body may still be readable.
        resp = found.get("resp")
        if resp is not None:
            try:
                body = await resp.body()
                if body.startswith(b"%PDF") and b"%%EOF" in body[-8192:]:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(body)
                    log("  used the captured response body instead of re-fetching")
                    return True
            except Exception:
                pass
        log("  could not re-fetch the PDF URL; giving up on this route")
        return False
    except Exception as e:
        log(f"  capture_pdf_response: {type(e).__name__} {str(e)[:80]}")
        return is_pdf_file(dest)
    finally:
        try:
            ctx.remove_listener("response", on_response)
        except Exception:
            pass


PDF_FETCH_TIMEOUT_MS = 180_000  # large files over a slow link take minutes


#: Bodies a WAF/CDN serves when it has decided this client is a bot. CloudFront's
#: "Request blocked" is what AMS returns once its rules have tripped; Cloudflare
#: equivalents carry the challenge markers handled by ``challenge_pending``.
WAF_BLOCK_MARKERS = (
    "request could not be satisfied",
    "generated by cloudfront",
    "request blocked",
    "error 403",
)


def waf_blocked(status: int, body: bytes) -> bool:
    """True when the response is a CDN/WAF block rather than a real answer.

    Retrying after a block makes it last longer: the block is rate/fingerprint
    based, so every extra probe (and every extra candidate URL) feeds it. Callers
    must stop the attempt instead of walking the remaining candidates.
    """
    if body[:5] == b"%PDF-":
        return False
    head = body[:4000].decode("utf-8", "replace").lower()
    if any(marker in head for marker in WAF_BLOCK_MARKERS):
        return True
    # A bare 403 without a block page is usually just "wrong URL" — the caller
    # should still try the navigation fallback. 429 is a hard rate limit though.
    return status == 429


async def fetch_pdf_bytes_ex(ctx, url: str, dest: Path, referer: str = "",
                             timeout_ms: int = 60_000) -> tuple[bool, bool]:
    """Fetch through the browser context; returns ``(ok, blocked)``.

    ``blocked`` is True when a CDN/WAF refused the request — the caller should
    abandon the attempt rather than try more URLs.
    """
    try:
        headers = {"Referer": referer} if referer else None
        resp = await ctx.request.get(url, headers=headers, timeout=timeout_ms)
        body = await resp.body()
        if body.startswith(b"%PDF") and b"%%EOF" in body[-8192:]:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body)
            return True, False
        if waf_blocked(resp.status, body):
            snippet = " ".join(body[:150].decode("utf-8", "replace").split())
            log(f"  ⛔ WAF/CDN 拦截（HTTP {resp.status}）：{snippet[:80]!r}")
            return False, True
        # Say what came back instead: a 200 with an HTML body is a landing or
        # entitlement page, which needs a different fix than a 404.
        snippet = " ".join(body[:180].decode("utf-8", "replace").split())
        log(f"  fetch_pdf_bytes: not a complete PDF ({resp.status}, {len(body)} bytes, "
            f"{resp.headers.get('content-type', '?')}; {snippet[:90]!r})")
    except Exception as e:
        log(f"  fetch_pdf_bytes: {type(e).__name__} {str(e)[:60]}")
    return False, False


async def fetch_pdf_bytes(ctx, url: str, dest: Path, referer: str = "",
                          timeout_ms: int = 60_000) -> bool:
    """Fetch the PDF through the browser context (shares cookies).

    Needed when the PDF is served inline: navigating to it opens the viewer
    instead of firing a download event.
    """
    ok, _blocked = await fetch_pdf_bytes_ex(ctx, url, dest, referer=referer,
                                            timeout_ms=timeout_ms)
    return ok


async def anchor_download(page, dest: Path, timeout_ms: int = 60_000) -> bool:
    """Trigger a download from the current page with a synthetic same-origin anchor."""
    try:
        async with page.expect_download(timeout=timeout_ms) as dl_info:
            await page.evaluate(ANCHOR_JS)
        await (await dl_info.value).save_as(str(dest))
        return True
    except Exception as e:
        log(f"  anchor_download: {type(e).__name__} {str(e)[:80]}")
        return False


# ---------------------------------------------------------------------------
# Publisher flows (stealth browser)
# ---------------------------------------------------------------------------


def _is_signed_pdf_url(url: str) -> bool:
    """True only for the real signed PDF viewer URL.

    Must exclude three impostors that all contain the substring 'main.pdf':
    - the security-verification page (query has 'p=...main.pdf', path is /craft/capi/cfts/init)
    - the pdfft redirect URL (query has 'pid=...-main.pdf')
    """
    return (
        url.startswith("https://pdf.sciencedirectassets.com/")
        and "/main.pdf?" in url
    )


async def _click_view_pdf(page) -> bool:
    """Click the article's own 'View PDF' control, if it is usable.

    Preferred over navigating to ``pdfft`` directly: the button carries the
    site's own session/redirect handling. Best-effort — the caller falls back.
    """
    try:
        loc = page.locator("a:has-text('View PDF'), button:has-text('View PDF')").first
        if await loc.count() == 0 or not await loc.is_visible():
            return False
        await loc.click(timeout=10_000)
        return True
    except Exception as e:
        log(f"  View PDF click failed: {type(e).__name__} {str(e)[:60]}")
        return False


async def sd_flow(ctx, pii: str, dest: Path) -> bool:
    """ScienceDirect: article page -> pdfft -> signed main.pdf viewer -> anchor download.

    Gotchas encoded here (each cost a failed attempt to discover):
    - pdfft does NOT fire a download event; it lands on a security-verification
      page that auto-redirects (~30s) to a signed main.pdf viewer URL.
    - The viewer URL is hit by SECONDARY redirects right after it appears —
      injecting the anchor immediately throws "Execution context destroyed".
      Wait until the URL is stable across two polls first.
    - Wrap every anchor injection in expect_download and retry: transient
      context-destroyed errors are normal.
    """
    page = await new_page(ctx)
    art = pii_to_sciencedirect_url(pii)
    pdfft = art + f"/pdfft?pid=1-s2.0-{pii}-main.pdf"
    await page.goto(art, timeout=60000, wait_until="domcontentloaded")
    await wait_challenge_clear(page)
    # Let the article toolbar hydrate before touching it; clicking too early
    # finds a disabled button (seen on a slow link).
    await asyncio.sleep(2)

    if not await _click_view_pdf(page):
        try:
            await page.goto(pdfft, timeout=60000, wait_until="commit")
        except Exception:
            pass  # navigation may be replaced by the redirect chain

    def _signed():
        for p in ctx.pages:
            if _is_signed_pdf_url(p.url):
                return p
        return None

    deadline = time.time() + 120
    while time.time() < deadline and _signed() is None:
        await asyncio.sleep(4)
    signed_page = _signed()
    if signed_page is not None:
        page = signed_page  # the viewer may have opened in a new tab
    if not _is_signed_pdf_url(page.url):
        log(f"  never reached main.pdf (url={page.url[:70]})")
        return False
    for _ in range(6):  # URL stabilization across secondary redirects
        u1 = page.url
        await asyncio.sleep(5)
        if page.url == u1 and _is_signed_pdf_url(page.url):
            break
    for attempt in range(4):
        if not _is_signed_pdf_url(page.url):
            await asyncio.sleep(5)
            continue
        if await anchor_download(page, dest) and is_pdf_file(dest):
            return True
        log(f"  anchor attempt {attempt + 1} failed or captured HTML, retrying")
        await asyncio.sleep(6)
    return False


async def wiley_flow(ctx, doi: str, dest: Path) -> bool:
    """AGU/Wiley pdfdirect: navigation becomes the download (ERR_ABORTED is expected)."""
    host = "agupubs.onlinelibrary.wiley.com" if doi.startswith("10.1029") else "onlinelibrary.wiley.com"
    page = await new_page(ctx)
    url = f"https://{host}/doi/pdfdirect/{doi}?download=true"
    return await goto_download(page, url, dest)


AMS_HOST = "https://journals.ametsoc.org"


def ams_aop_article_urls(journal: str, suffix: str) -> list[str]:
    """Article-page candidates for an AMS ahead-of-print (aop) record.

    The canonical aop path carries the suffix once (``/aop/jhm-d-25-0219.1.xml``);
    older links in the wild repeat it, so both forms are offered.
    """
    return [
        f"{AMS_HOST}/view/journals/{journal}/aop/{suffix}.xml",
        f"{AMS_HOST}/view/journals/{journal}/aop/{suffix}/{suffix}.xml",
    ]


def ams_is_preview_url(url: str) -> bool:
    """True for AMS's 2-page sample, which is NOT the full article PDF."""
    return "/previewpdf/" in (url or "").lower()


def ams_pdf_urls(journal: str, suffix: str,
                 vol: str | None = None, issue: str | None = None) -> list[str]:
    """PDF URLs to try for an AMS article, published first then aop.

    A paper that is still ahead-of-print has no volume/issue, so the published
    path cannot be built — before this the flow simply gave up on those. The aop
    path substitutes ``aop`` for the volume/issue segment.

    AMS paths are case-sensitive while DOIs are not, so both the DOI's original
    casing and the lowercased article id are offered (the article page itself
    uses the uppercase form, e.g. ``JHM-D-25-0219.1``).
    """
    ids = list(dict.fromkeys([suffix, suffix.upper(), suffix.lower()]))
    urls: list[str] = []
    for article_id in ids:
        if vol and issue:
            urls.append(
                f"{AMS_HOST}/downloadpdf/view/journals/{journal}/{vol}/{issue}/{article_id}.pdf")
    for article_id in ids:
        urls.extend([
            f"{AMS_HOST}/downloadpdf/view/journals/{journal}/aop/{article_id}.pdf",
            f"{AMS_HOST}/downloadpdf/view/journals/{journal}/aop/{article_id}/{article_id}.pdf",
        ])
    return urls


async def page_blocked(page) -> bool:
    """True when the loaded page itself is a CDN/WAF block page.

    CloudFront answers with a plain "403 ERROR / Request blocked" document whose
    title is the only structural hint; without this the flow sits on it until a
    timeout, which is exactly the extra traffic that keeps the block alive.
    """
    try:
        title = (await page.title() or "").lower()
    except Exception:
        title = ""
    if "403 error" in title or "request blocked" in title:
        return True
    try:
        text = (await page.inner_text("body"))[:1500].lower()
    except Exception:
        return False
    return any(marker in text for marker in WAF_BLOCK_MARKERS)


async def _ams_wait_article(page, timeout_s: int = 45) -> str:
    """Wait until the AMS page has settled on a real article URL.

    ``/doi/<doi>`` first serves the bot challenge, then redirects client-side to
    ``/view/journals/<journal>/<vol>/<issue>/<id>.xml``. Reading ``page.url`` in
    between gives the redirect shell, where neither the volume/issue parse nor
    the PDF-link harvest can work.
    """
    deadline = time.time() + timeout_s
    url = getattr(page, "url", "") or ""
    while time.time() < deadline:
        url = getattr(page, "url", "") or ""
        if "/view/journals/" in url:
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=10_000)
            except Exception:
                pass
            return url
        await asyncio.sleep(1)
    return url


async def ams_flow(ctx, doi: str, dest: Path) -> bool:
    """AMS journals: visit article page → find downloadpdf link → context.request bytes.

    Handles both aop (advance online) and published articles:
    - aop URL may redirect to published URL (e.g., aies/5/4/AIES-D-25-0069.1.xml)
    - Extract vol/issue from final URL to construct downloadpdf path
    - Use context.request.get (shares cookies, avoids TargetClosedError from save_as);
      AMS's WAF answers a bare request with 405, so a navigation-triggered
      download is the fallback for every candidate
    """
    suffix = doi.split("/", 1)[1].lower()  # e.g. aies-d-25-0113.1
    journal = suffix.split("-")[0]
    page = await new_page(ctx)
    # Resolve the article page through the DOI: the journal code in the URL path
    # is NOT the DOI suffix prefix ("jhm" in the DOI is "hydr" in the path), so
    # constructed /view/journals/<code>/aop/... URLs 404. Letting AMS redirect
    # yields both the real path (with volume/issue once published) and the page's
    # own citation_pdf_url.
    loaded = False
    for article_url in ([f"{AMS_HOST}/doi/{doi}"]
                        + ams_aop_article_urls(journal, suffix)):
        try:
            await page.goto(article_url, timeout=60_000, wait_until="domcontentloaded")
            loaded = True
            break
        except Exception as e:
            log(f"  AMS: article page unavailable ({type(e).__name__}: {str(e)[:60]})")
    if not loaded:
        log("  AMS: no article page could be opened")
        return False
    # AMS fronts aop pages with an AWS WAF image grid, which a human has to
    # solve; give it the same budget as the other headed flows and say so,
    # rather than silently proceeding to scrape the challenge page.
    if not await wait_challenge_clear(
            page, timeout_s=HEADED_CHALLENGE_TIMEOUT_S):
        log("  AMS: 人机验证未通过（在弹出窗口里点选图片后会自动继续）")
        return False
    if await page_blocked(page):
        log("  ⛔ AMS: 打开的就是 CloudFront 拦截页（403 Request blocked）。"
            "这不是权限问题，是站点把本会话当机器人了；等几分钟再试")
        return False
    # ``/doi/<doi>`` answers the challenge before its client-side redirect to the
    # article page finishes, and "no challenge" is therefore not yet "article
    # loaded": wait for the real URL, otherwise the volume/issue parse and the
    # PDF-link harvest both run against the redirect shell.
    final_url = await _ams_wait_article(page)
    log(f"  AMS: landed on {final_url[:110]}")
    # Extract vol/issue from published URL (e.g., /view/journals/aies/5/4/AIES-D-25-0069.1.xml)
    m = re.search(r"/view/journals/(\w+)/(\d+)/(\d+)/", final_url)
    if m:
        pub_journal, vol, issue = m.group(1), m.group(2), m.group(3)
    else:
        pub_journal, vol, issue = journal, None, None
    title = await page.title()
    if "Verification" in title or "验证" in title:
        try:
            await page.get_by_role("button", name="begin").first.click(timeout=8000)
            await wait_challenge_clear(page, timeout_s=180)
        except Exception:
            pass
    # Try to find downloadpdf link on the page first
    href = await page.evaluate(
        """() => {
            const a = Array.from(document.querySelectorAll('a')).find(
                x => (x.getAttribute('href') || '').indexOf('downloadpdf') !== -1);
            return a ? a.getAttribute('href') : null;
        }"""
    )
    candidates: list[str] = []
    preview_urls: list[str] = []
    if href:
        href_abs = href if href.startswith("http") else AMS_HOST + href
        (preview_urls if ams_is_preview_url(href_abs) else candidates).append(href_abs)
    # aop pages do not always label the link "downloadpdf"; harvest whatever PDF
    # links the page actually offers (citation_pdf_url, rel=alternate, *.pdf,
    # "Download PDF") before falling back to guessed paths.
    try:
        for found in await page.evaluate(PDF_CANDIDATES_JS) or []:
            (preview_urls if ams_is_preview_url(found)
             else candidates).append(found)
    except Exception:
        pass
    candidates.extend(ams_pdf_urls(pub_journal, suffix, vol, issue))

    # AMS answers a PDF request without entitlement with HTTP 200 + an HTML
    # purchase/sign-in page. Recognise that once and stop: walking every
    # candidate costs a 90-second download timeout each.
    denied = re.compile(
        r"(get access|purchase|subscribe|sign in to|institutional access|"
        r"access options|add to cart)", re.IGNORECASE)

    for pdf_url in dict.fromkeys(candidates):
        # Cheap first: the request API shares cookies. AMS's WAF replies 405 to
        # it on some paths, hence the navigation retry below.
        try:
            probe = await ctx.request.get(pdf_url, headers={"Referer": final_url},
                                          timeout=60_000)
            probe_body = await probe.body()
            probe_status = probe.status
        except Exception:
            probe_body = b""
            probe_status = 0
        if (probe_body[:5] != b"%PDF-" and probe_body
                and denied.search(probe_body[:20000].decode("utf-8", "replace"))):
            log("  AMS: 无访问权限（返回的是购买/登录页），停止尝试其它候选")
            return False
        if waf_blocked(probe_status, probe_body):
            log("  ⛔ AMS: CloudFront/WAF 已拦截本会话；停止本次尝试。"
                "请等几分钟再试，连续重跑会延长封锁")
            return False
        if probe_status == 404:
            # Wrong URL, not a blocked one: navigating would only spend a
            # download timeout to learn the same thing.
            log(f"  AMS: 404 {pdf_url.split('/journals/')[-1][:60]}")
            continue
        ok, blocked = await fetch_pdf_bytes_ex(ctx, pdf_url, dest, referer=final_url)
        if blocked:
            log("  ⛔ AMS: CloudFront/WAF 已拦截本会话；停止本次尝试。"
                "请等几分钟再试，连续重跑会延长封锁")
            return False
        if ok:
            log("  AMS: saved via context.request")
            return True
        if await goto_download(page, pdf_url, dest, timeout_ms=90_000):
            if is_pdf_file(dest):
                log("  AMS: saved via navigation download")
                return True
            dest.unlink(missing_ok=True)
    if preview_urls:
        # AMS serves a 2-page sample at /previewpdf/ to readers without a
        # subscription. Attaching that as *the paper's PDF* is wrong: it is
        # truncated, not a failed rendering of the full article.
        log("  AMS: 无全文权限（页面只提供 2 页 preview，需购买；不挂预览件）")
        raise _NoAccess("AMS: only a 2-page preview is available; full text needs purchase")
    log("  AMS: no candidate produced a PDF")
    return False


async def nature_flow(ctx, suffix: str, dest: Path) -> bool:
    """Nature: click 'Download PDF' on the article page.

    Aborts early (AccessError) when the institution's entitlement doesn't cover
    the journal — check the message before retrying.
    """
    page = await new_page(ctx)
    art = f"https://www.nature.com/articles/{suffix}"
    await page.goto(art, timeout=90000, wait_until="load")
    await asyncio.sleep(6)
    ent = await page.evaluate(
        """() => {
            const el = document.querySelector('[data-test="entitlement-box-main"]');
            return el ? el.innerText.trim() : '';
        }"""
    )
    if "is not available" in ent:
        raise PermissionError(f"No institutional access: {ent[:120]}")
    await page.evaluate(
        """() => {
            const b = document.querySelector('[data-cc-banner]');
            if (b) {
                const btn = b.querySelector('[data-cc-action="accept"], #onetrust-accept-btn-handler');
                if (btn) btn.click();
            }
        }"""
    )
    await asyncio.sleep(2)
    async with page.expect_download(timeout=90000) as dl_info:
        await page.evaluate(
            """() => {
                const a = document.querySelector('[data-test="download-pdf"]')
                    || Array.from(document.querySelectorAll('a')).find(
                        x => x.textContent.trim() === 'Download PDF');
                if (a) a.click(); else throw new Error('no pdf link');
            }"""
        )
    await (await dl_info.value).save_as(str(dest))
    return True


async def ssrn_flow(ctx, abstract_id: str, dest: Path) -> bool:
    """SSRN: visit abstract page → wait Cloudflare → click download → save_as."""
    page = await new_page(ctx)
    art = f"https://papers.ssrn.com/sol3/papers.cfm?abstract_id={abstract_id}"
    await page.goto(art, timeout=60000, wait_until="domcontentloaded")
    await wait_challenge_clear(page, timeout_s=90)
    title = await page.title()
    if "请稍候" in title or "moment" in title.lower():
        log("  SSRN Cloudflare not passed")
        return False
    try:
        async with page.expect_download(timeout=90000) as dl_info:
            await page.evaluate(
                """() => {
                    const a = Array.from(document.querySelectorAll('a, button')).find(
                        x => (x.textContent||'').toLowerCase().includes('download'));
                    if (a) a.click(); else throw new Error('no download');
                }"""
            )
        await (await dl_info.value).save_as(str(dest))
        return True
    except Exception as e:
        log(f"  SSRN dl: {type(e).__name__} {str(e)[:60]}")
    return False


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


async def _import_playwright():
    try:
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError as e:
        raise SystemExit(
            "playwright is not installed. Run:\n"
            "  uv add playwright  (or: uv pip install playwright)\n"
            "  uv run playwright install chromium"
        ) from e
    from playwright.async_api import async_playwright

    return async_playwright


class _NoAccess(Exception):
    """The publisher says there is no entitlement and no open-access copy."""


async def _launch_context(pw, downloads_dir: Path, *, headless: bool,
                          prefer_stealth: bool = False):
    """Launch the MCP profile, falling back to the stealth profile, retrying on profile locks."""
    last: Exception | None = None
    order = ((launch_stealth, "stealth profile"), (launch_mcp, "MCP profile"))
    if not prefer_stealth:
        order = tuple(reversed(order))
    for _ in range(3):
        for launcher, label in order:
            try:
                ctx = await launcher(pw, downloads_dir, headless=headless)
                log(f"  browser: {label}{'' if headless else ' (visible)'}")
                return ctx
            except Exception as e:
                last = e
        await asyncio.sleep(1)
    raise SystemExit(
        f"Could not launch browser: {last}\n"
        "If Chromium is missing: uv run playwright install chromium\n"
        "If the profile is locked, close the Playwright MCP browser and retry."
    )


_SCIENGINE_PDF_PATH = re.compile(r"/(\d{4}-\d{3}[\dX])/([A-Za-z0-9]+)\.pdf$")


def sciengine_pdf_urls(urls: list[str]) -> list[str]:
    """Rewrite sciengine page-host PDF paths to the files host that serves them.

    sciengine advertises ``citation_pdf_url`` as ``/<issn>/<id>.pdf`` (or
    ``/cfs/files/pdfs/view/<issn>/<id>.pdf``); both 404 on the page host. The
    bytes live at ``https://files.sciengine.com/pdfs/<issn>/<id>.pdf``.
    """
    fixed: list[str] = []
    for url in urls:
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        host = (parts.hostname or "").lower()
        if not (host == "sciengine.com" or host.endswith(".sciengine.com")):
            continue
        match = _SCIENGINE_PDF_PATH.search(parts.path or "")
        if not match:
            continue
        direct = (f"https://files.sciengine.com/pdfs/{match.group(1)}/"
                  f"{match.group(2)}.pdf")
        if direct not in fixed:
            fixed.append(direct)
    return fixed


def _is_sciengine_page(page) -> bool:
    try:
        host = (urlsplit(getattr(page, "url", "") or "").hostname or "").lower()
    except ValueError:
        return False
    return host == "sciengine.com" or host.endswith(".sciengine.com")


async def _capture_preview_open(ctx, page, dest: Path) -> bool:
    """Click the preview control and fetch whatever URL its handler opens.

    Some sciengine journals serve ``files.sciengine.com/pdfs/<issn>/<hash>-
    <timestamp>.pdf``; the timestamp cannot be derived from the article page,
    so the only reliable source is the URL the page itself opens.
    """
    try:
        await page.evaluate(
            "() => { window.__mylibraryOpened = [];"
            " const original = window.open;"
            " window.open = function (u) {"
            "   window.__mylibraryOpened.push(String(u || ''));"
            "   return null; }; }"
        )
        control = await _find_pdf_control(page)
        if control is None:
            return False
        await control.click(timeout=10_000)
        deadline = time.time() + 10
        opened = ""
        while time.time() < deadline:
            opened = await page.evaluate(
                "() => (window.__mylibraryOpened || []).slice(-1)[0] || ''"
            ) or ""
            if opened:
                break
            await asyncio.sleep(0.5)
        if not opened:
            return False
        if opened.startswith("/"):
            origin = "/".join((getattr(page, "url", "") or "").split("/")[:3])
            opened = origin + opened
        log(f"  preview control opened: {opened[:100]}")
        return await fetch_pdf_bytes(ctx, opened, dest, referer=page.url,
                                     timeout_ms=PDF_FETCH_TIMEOUT_MS)
    except Exception as e:
        log(f"  preview capture: {type(e).__name__} {str(e)[:60]}")
        return False


async def _pdf_url_candidates(page, doi: str, *, wait_s: float = 12.0,
                              extra: list[str] | None = None) -> list[str]:
    """PDF URLs advertised by the article page, plus the common DOI layouts.

    ``extra`` holds URLs known before the page loads (``citation_pdf_url`` read
    from a metadata fetch); they are tried first. ``None`` — the default —
    keeps the historical behaviour for every existing caller.

    Single-page-app publishers (sciengine) inject ``citation_pdf_url`` only after
    their JS renders, so poll briefly instead of guessing from a blank shell.
    """
    deadline = time.time() + wait_s
    while True:
        try:
            raw = await page.evaluate(PDF_CANDIDATES_JS) or []
        except Exception:
            raw = []
        page_urls = [u for u in raw if isinstance(u, str) and u.startswith("http")]
        if page_urls or time.time() >= deadline:
            break
        await asyncio.sleep(1)

    page_urls = page_urls[:2]
    page_url = getattr(page, "url", "") or ""
    origin = "/".join(page_url.split("/")[:3]) if page_url.startswith("http") else "https://doi.org"
    given = [u for u in (extra or []) if isinstance(u, str) and u.startswith("http")]
    # Keep the DOI-layout fallbacks in the budget: a page that advertises many
    # PDF-ish anchors must not crowd out the URLs that actually work.
    advertised = given + page_urls
    urls = advertised + sciengine_pdf_urls(advertised) + [
        f"{origin}/doi/pdf/{doi}?download=true",
        f"{origin}/doi/pdfdirect/{doi}?download=true",
    ]

    seen: list[str] = []
    for u in urls:
        if u not in seen:
            seen.append(u)
    return seen[:4]


CNKI_PDF_SELECTOR = "#pdfDown"
CNKI_DOWNLOAD_TIMEOUT_MS = 120_000
#: How many times to re-read #pdfDown's (short-lived) download token.
CNKI_HREF_ATTEMPTS = 3


def _cnki_shim_target(body: bytes) -> str | None:
    """Extract the URL a CNKI gateway shim page forwards to, if it is one.

    ``bar.cnki.net`` sometimes answers with a tiny HTML page that redirects by
    script or meta refresh instead of streaming the file.
    """
    if not body or b"%PDF-" in body[:64]:
        return None
    text = body[:8192].decode("utf-8", "replace")
    for pattern in (
        r"""location(?:\.href)?\s*=\s*['"]([^'"]+)['"]""",
        r"""location\.replace\(\s*['"]([^'"]+)['"]\s*\)""",
        r"""<meta[^>]+http-equiv=["']refresh["'][^>]+url=([^"'>\s]+)""",
    ):
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            target = match.group(1).strip()
            if target.startswith("//"):
                return "https:" + target
            if target.startswith("/"):
                return "https://bar.cnki.net" + target
            if target.startswith("http"):
                return target
    return None


async def cnki_flow(ctx, doi: str, meta: dict, dest: Path) -> bool:
    """Download a CNKI article PDF through the logged-in browser session.

    CNKI hands the file to two download gateways (``bar.cnki.net`` →
    ``docdown.cnki.net``) that reject non-browser clients, so the request must
    carry the article session's cookies.  ``#pdfDown`` is an ``<a>`` whose href
    already points at the gateway with a one-shot token, so fetching that href
    through ``ctx.request`` (same cookie jar) is both simpler and more reliable
    than clicking and waiting for a download event: CNKI opens the transfer in a
    new window, and then no Playwright download event ever fires.
    """
    landing = meta.get("landing_url") or f"https://link.cnki.net/doi/{doi}"
    page = await new_page(ctx)
    try:
        await page.goto(landing, timeout=60_000, wait_until="domcontentloaded")
    except Exception as e:
        log(f"  cnki: article page unavailable ({type(e).__name__}: {str(e)[:60]})")
        return False

    if not await wait_challenge_clear(page, timeout_s=HEADED_CHALLENGE_TIMEOUT_S):
        log("  cnki: 安全验证未通过（需要在浏览器里人工完成滑块）")
        return False

    control = None
    deadline = time.time() + 45
    while control is None and time.time() < deadline:
        try:
            loc = page.locator(CNKI_PDF_SELECTOR)
            for i in range(await loc.count()):
                candidate = loc.nth(i)
                if await candidate.is_visible():
                    control = candidate
                    break
            if control is not None:
                break
        except Exception:
            pass
        await asyncio.sleep(1)
    if control is None:
        log("  cnki: PDF 下载按钮未出现（页面结构或权限变化）")
        return False

    dest.unlink(missing_ok=True)
    # The download token behind ``#pdfDown`` is minted after the page finishes
    # hydrating (and after the institutional auto-login sets its cookies), so a
    # href read the instant the button appears can be stale. Let the page settle,
    # then retry a few times before falling back to clicking.
    try:
        await page.wait_for_load_state("networkidle", timeout=10_000)
    except Exception:
        pass
    await asyncio.sleep(2)

    for attempt in range(1, CNKI_HREF_ATTEMPTS + 1):
        href = None
        try:
            href = await control.evaluate("e => e.getAttribute('href')")
        except Exception:
            href = None
        if not (href and href.startswith("http")):
            break  # nothing to fetch; the click path below is the only option
        try:
            resp = await ctx.request.get(href, headers={"Referer": page.url},
                                         max_redirects=10, timeout=120_000)
            body = await resp.body()
        except Exception as e:
            log(f"  cnki: 直链抓取失败 [{attempt}] "
                f"({type(e).__name__}: {str(e)[:70]})")
            body = b""
        if body[:5] == b"%PDF-":
            dest.write_bytes(body)
            if b"%%EOF" not in dest.read_bytes()[-8192:]:
                log("  cnki: PDF 不完整（缺少 %%EOF）")
                dest.unlink(missing_ok=True)
                return False
            log(f"  cnki: saved {dest.name} ({dest.stat().st_size} bytes)")
            return True
        # A gateway that answers with HTML is usually an intermediate redirect
        # page or a "not authorised yet" notice; say which so the log is actionable.
        snippet = " ".join(body[:200].decode("utf-8", "replace").split())
        log(f"  cnki: 直链第 {attempt} 次未返回 PDF "
            f"(ctype={resp.headers.get('content-type', '?')}; {snippet[:90]!r})")
        # Follow a JS/meta redirect once — CNKI sometimes hands out a shim page.
        redirect = _cnki_shim_target(body)
        if redirect:
            try:
                resp = await ctx.request.get(redirect,
                                             headers={"Referer": page.url},
                                             max_redirects=10, timeout=120_000)
                body = await resp.body()
                if body[:5] == b"%PDF-":
                    dest.write_bytes(body)
                    log(f"  cnki: saved {dest.name} ({dest.stat().st_size} bytes)")
                    return True
            except Exception as e:
                log(f"  cnki: 跳转页抓取失败 ({type(e).__name__}: {str(e)[:60]})")
        await asyncio.sleep(3)
    log("  cnki: 直链未返回 PDF，改走点击下载")

    try:
        async with page.expect_download(timeout=CNKI_DOWNLOAD_TIMEOUT_MS) as info:
            await control.click(timeout=10_000)
        download = await info.value
        await download.save_as(dest)
    except Exception as e:
        log(f"  cnki: 下载失败 ({type(e).__name__}: {str(e)[:80]})")
        return False

    if not dest.exists() or not is_pdf_file(dest):
        log("  cnki: 下载结果不是 PDF")
        return False
    if b"%%EOF" not in dest.read_bytes()[-8192:]:
        log("  cnki: PDF 不完整（缺少 %%EOF）")
        dest.unlink(missing_ok=True)
        return False
    log(f"  cnki: saved {dest.name}")
    return True


async def generic_flow(ctx, doi: str, meta: dict, dest: Path, *,
                       challenge_timeout_s: int = HEADED_CHALLENGE_TIMEOUT_S) -> bool:
    """Last-resort flow for publishers without a scripted one.

    Composes the same primitives the scripted flows use: navigate to the
    article, harvest a PDF URL, let the navigation download it, and fall back
    to a synthetic anchor on the current page.
    """
    dest.unlink(missing_ok=True)
    page = await new_page(ctx)
    current = getattr(page, "url", "") or ""
    # A resolved landing page (Chinese journals: doi.org redirects to a host
    # whose certificate does not match, so the publisher page must be opened
    # directly). Always visit it unless the entry check already landed there.
    # Otherwise keep the historical doi.org navigation, but skip it when the
    # challenge pre-check already navigated: a second goto on the same page
    # aborts the first redirect chain (ERR_ABORTED).
    landing = meta.get("landing_url") or ""
    if landing:
        if current != landing:
            try:
                await page.goto(landing, timeout=60_000, wait_until="domcontentloaded")
            except Exception as e:
                # A known pdf_url can still be fetched without the page; the
                # candidate loop below tries it.
                log(f"  generic: landing page unavailable ({type(e).__name__})")
    elif not current.startswith("http"):
        try:
            await page.goto(f"https://doi.org/{doi}", timeout=60_000,
                            wait_until="domcontentloaded")
        except Exception as e:
            log(f"  generic: article page unavailable ({type(e).__name__})")

    if not await wait_challenge_clear(page, timeout_s=challenge_timeout_s):
        log("  generic: challenge not cleared")
        return False
    if await page_blocked(page):
        log("  ⛔ generic: 打开的就是 CDN/WAF 拦截页；停止本次尝试，"
            "等几分钟再试，连续重跑会延长封锁")
        return False

    # Sites that only expose a "preview/download PDF" button are authoritative:
    # their URL candidates are unguessable, so trying them first just burns
    # timeouts. Non-SPA sites get no render wait, so this costs them nothing.
    prefix = str(meta.get("prefix") or "")
    is_spa = prefix in SPA_PREFIXES
    capture_wait = PDF_CONTROL_WAIT_S if is_spa else 0
    capture_timeout = PDF_RESPONSE_TIMEOUT_SPA_S if is_spa else PDF_RESPONSE_TIMEOUT_S
    capture_settle = PDF_SPA_SETTLE_S if is_spa else PDF_CONTROL_SETTLE_S
    if await capture_pdf_response(ctx, page, dest, timeout_s=capture_timeout,
                                  control_wait_s=capture_wait, settle_s=capture_settle):
        if is_pdf_file(dest):
            return True
        dest.unlink(missing_ok=True)

    known_pdf = [meta["pdf_url"]] if meta.get("pdf_url") else None
    # The extra argument is only passed when there is something to add, so the
    # two-positional-argument signature that tests monkeypatch stays valid.
    if known_pdf:
        candidates = await _pdf_url_candidates(page, doi, extra=known_pdf)
    else:
        candidates = await _pdf_url_candidates(page, doi)
    for url in candidates:
        # Bytes first: an inline PDF opens the viewer and never fires a download.
        ok, blocked = await fetch_pdf_bytes_ex(ctx, url, dest, referer=page.url)
        if blocked:
            log("  ⛔ generic: CDN/WAF 拦截，停止遍历剩余候选"
                "（继续请求只会延长封锁）")
            return False
        if ok:
            return True
        if await goto_download(page, url, dest, GENERIC_DOWNLOAD_TIMEOUT_MS):
            if is_pdf_file(dest):
                return True
            dest.unlink(missing_ok=True)
        if await challenge_pending(page):
            # A second challenge can appear on the PDF hop. The human may click
            # as many times as the site asks, so wait again rather than giving up.
            log("  generic: verification appeared again, waiting for it to clear")
            if not await wait_challenge_clear(page, timeout_s=challenge_timeout_s):
                log("  generic: challenge not cleared")
                dest.unlink(missing_ok=True)
                return False

    if _is_sciengine_page(page) and await _capture_preview_open(ctx, page, dest):
        if is_pdf_file(dest):
            return True
        dest.unlink(missing_ok=True)

    if await anchor_download(page, dest) and is_pdf_file(dest):
        return True
    dest.unlink(missing_ok=True)
    return False


async def _any_challenge_pending(ctx) -> bool:
    for page in getattr(ctx, "pages", []):
        if await challenge_pending(page):
            return True
    return False


async def _run_scripted(ctx, prefix: str, doi: str, meta: dict, dest: Path,
                        *, cnki: bool = False) -> bool:
    """Run the publisher-specific flow, if one exists. Never raises SystemExit."""
    if cnki:
        log("  CNKI flow")
        return await cnki_flow(ctx, doi, meta, dest)
    suffix = meta["suffix"]
    if prefix == "10.1016":
        pii = meta.get("pii")
        if not pii:
            log(f"  no PII in the Crossref record for {doi}")
            return False
        log(f"  ScienceDirect flow (PII {pii})")
        return await sd_flow(ctx, pii, dest)
    if prefix in ("10.1029", "10.1002"):
        log(f"  Wiley/AGU pdfdirect flow ({prefix})")
        return await wiley_flow(ctx, doi, dest)
    if prefix == "10.1175":
        log("  AMS flow")
        return await ams_flow(ctx, doi, dest)
    if prefix == "10.1038":
        log("  Nature flow")
        try:
            return await nature_flow(ctx, suffix, dest)
        except PermissionError as e:
            log(f"  {e}")
            oa = unpaywall_is_oa(doi)
            if oa:
                log(f"  Trying Unpaywall OA copy: {oa}")
                return curl_download(oa, dest)
            raise _NoAccess(str(e)) from e
    if prefix == "10.2139":
        log("  SSRN flow")
        return await ssrn_flow(ctx, suffix, dest)
    return False


async def _attempt(*, headless: bool, out_dir: Path, prefix: str, doi: str, meta: dict,
                   dest: Path, cnki: bool = False) -> tuple[bool, bool]:
    """One download attempt. Returns (succeeded, challenge_still_pending)."""
    # Headless has nobody to solve a challenge, so do not stall on it: the
    # pre-check below is the single place a human-visible wait can happen.
    grace = HEADLESS_CHALLENGE_GRACE_S if headless else HEADED_CHALLENGE_TIMEOUT_S
    apw = await _import_playwright()
    async with apw() as pw:
        ctx = await _launch_context(
            pw, out_dir, headless=headless,
            prefer_stealth=prefix in STEALTH_FIRST_PREFIXES)
        try:
            if prefix not in SCRIPTED_PREFIXES and not meta.get("landing_url"):
                # No flow to defer to, so check the challenge here. Scripted
                # prefixes are skipped: they navigate the page themselves and a
                # second navigation on the same page aborts (ERR_ABORTED).
                # A resolved landing page is skipped too: doi.org is not a
                # usable address for those DOIs (certificate mismatch), and
                # generic_flow opens the landing page itself.
                page = await new_page(ctx)
                try:
                    await page.goto(f"https://doi.org/{doi}", timeout=60_000,
                                    wait_until="domcontentloaded")
                except Exception:
                    pass
                # Interstitial-only markers: a paper titled "Security check of
                # ..." must not be mistaken for a challenge.
                if not await wait_challenge_clear(page, timeout_s=grace,
                                                  markers=ENTRY_TITLE_MARKERS):
                    if headless:
                        # Nobody can solve a challenge without a window.
                        log("  verification did not clear (headless)")
                        return False, True
                    # Headed: the flow knows how to handle its own challenge
                    # (AMS needs a button press, others re-wait).
                    log("  verification still showing; letting the flow handle it")

            try:
                ok = await _run_scripted(ctx, prefix, doi, meta, dest, cnki=cnki)
            except _NoAccess:
                raise
            except Exception as e:
                # A crashing flow is a failed attempt, not the end of the road:
                # the generic fallback may still find the PDF.
                log(f"  scripted flow crashed ({type(e).__name__}: {str(e)[:80]})")
                ok = False
            if not (ok and is_pdf_file(dest)) and not cnki:
                ok = await generic_flow(ctx, doi, meta, dest, challenge_timeout_s=grace)
            return bool(ok and is_pdf_file(dest)), await _any_challenge_pending(ctx)
        finally:
            await ctx.close()


async def download_with_browser(doi: str, meta: dict, out_dir: Path, *,
                                cnki: bool = False) -> Path | None:
    prefix, suffix = meta["prefix"], meta["suffix"]
    slug = doi.replace("/", ".")
    dest = out_dir / f"{slug}.pdf"

    # Open access: curl directly, no browser.
    if prefix == "10.5194":
        for url in copernicus_pdf_urls(suffix):
            log(f"  Copernicus curl: {url}")
            if curl_download(url, dest):
                return dest
        return None
    if prefix == "10.1126":
        article_url = f"https://www.science.org/doi/{doi}"
        pdf_url = f"https://www.science.org/doi/pdf/{doi}?download=true"
        log("  science.org curl two-step")
        if curl_with_cookies(article_url, pdf_url, dest):
            return dest
        # science.org sits behind Cloudflare now; fall through to the browser.
        log("  science.org curl failed; trying browser")

    out_dir.mkdir(parents=True, exist_ok=True)
    kwargs = dict(out_dir=out_dir, prefix=prefix, doi=doi, meta=meta, dest=dest,
                  cnki=cnki)

    first_headless = (HEADLESS_FIRST and prefix not in HEADED_ONLY_PREFIXES
                      and not cnki)
    try:
        ok, challenged = await _attempt(headless=first_headless, **kwargs)
        if ok and is_pdf_file(dest):
            return dest

        if first_headless:
            # A headless failure is not proof the paper is unavailable: some
            # publishers (ScienceDirect) return ERR_ABORTED headless without
            # ever showing a challenge. Always give the visible flow one turn.
            if challenged:
                log("⚠ 请在浏览器中完成人机验证(点几次都行)。"
                    "完成后无需回到终端,程序会自动继续。")
            else:
                log("  无头模式未能下载;用可见窗口重试一次")
            ok, _ = await _attempt(headless=False, **kwargs)
    except _NoAccess as e:
        log(f"  no access: {e}")
        dest.unlink(missing_ok=True)
        return None

    if ok and is_pdf_file(dest):
        return dest
    dest.unlink(missing_ok=True)
    return None
