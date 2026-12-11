"""Playwright wrapper: one browser, recyclable contexts, safe page loads."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Any

from . import __version__, netguard
from .config import BOT_WALL_PATTERN, CrawlSettings
from .models import PageResult

if TYPE_CHECKING:
    from playwright.async_api import APIRequestContext, Browser, BrowserContext, CDPSession, Page, Playwright

LOG = logging.getLogger(__name__)

BLOCKED_RESOURCES = frozenset({"image", "media", "font"})
"""Resource types never downloaded: pictures, video and fonts say nothing about gifts."""

LINKS_JS = (
    "() => { const out = []; const anchors = document.querySelectorAll('a[href]');"
    " for (let i = 0; i < anchors.length; i++) { const a = anchors[i];"
    " out.push([String(a.href), String(a.innerText || a.getAttribute('aria-label') || a.title || '').trim()]); }"
    " return out; }"
)
"""Script that lists a page's links as (address, text) pairs. Plain loops only: some sites replace
Array.from, Map or Set with broken versions."""
TEXT_JS = "() => document.body ? document.body.innerText : ''"
"""Script that returns a page's visible text."""


class BrowserSession:
    """Own the Playwright browser and hand out a working context.

    The context is recreated after ``recycle_every`` sites, and the whole
    browser is relaunched if it crashes.
    """

    def __init__(self, playwright: Playwright, settings: CrawlSettings) -> None:
        """Prepare a session; call :meth:`start` before use.

        Args:
            playwright: Started ``async_playwright()`` object.
            settings: Crawl settings.
        """
        self._pw = playwright
        self._settings = settings
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._sites_on_context = 0
        self._active: dict = {}
        self._retired: set = set()
        self._lock = asyncio.Lock()
        self.user_agent = ""

    async def start(self) -> None:
        """Launch the browser and the first context."""
        self._browser = await self._pw.chromium.launch(headless=not self._settings.headful)
        self.user_agent = self._settings.user_agent or await self._normal_user_agent()
        self._active.clear()
        self._retired.clear()
        self._context = None
        await self._new_context()

    async def _normal_user_agent(self) -> str:
        """Return the browser's user agent, identified as gift-finder.

        The "Headless" marker is removed because many sites refuse it
        outright; " gift-finder/<version>" is appended so site owners can
        see who is visiting.

        Returns:
            A user-agent string.
        """
        page = await self._live_browser().new_page()
        try:
            agent = await page.evaluate("() => navigator.userAgent")
        finally:
            await page.close()
        return f"{agent.replace('HeadlessChrome', 'Chrome')} gift-finder/{__version__}"

    async def _new_context(self) -> None:
        """Make a fresh context current; retire the old one until it is idle."""
        old = self._context
        context = await self._live_browser().new_context(
            user_agent=self.user_agent,
            locale="en-US",
            viewport={"width": 1280, "height": 900},
            accept_downloads=False,
            java_script_enabled=True,
            ignore_https_errors=True,
        )
        self._context = context
        self._active[id(context)] = 0
        self._sites_on_context = 0
        if old is not None:
            self._retired.add(id(old))
            await self._close_if_idle(old)

    async def _close_if_idle(self, context: BrowserContext) -> None:
        """Close a retired context once no site is using it.

        Args:
            context: A Playwright browser context.
        """
        key = id(context)
        if key in self._retired and self._active.get(key, 0) == 0:
            self._retired.discard(key)
            self._active.pop(key, None)
            with contextlib.suppress(Exception):
                await context.close()

    async def acquire(self) -> BrowserContext:
        """Return a usable context for one site, recycling or relaunching as needed.

        Pair every call with :meth:`release`.

        Returns:
            A Playwright ``BrowserContext``.
        """
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                LOG.warning("Browser disconnected; relaunching")
                await self.start()
            elif self._sites_on_context >= self._settings.recycle_every:
                await self._new_context()
            context = self._current()
            self._sites_on_context += 1
            self._active[id(context)] = self._active.get(id(context), 0) + 1
            return context

    async def release(self, context: BrowserContext) -> None:
        """Mark a site as finished with its context.

        Args:
            context: The context returned by :meth:`acquire`.
        """
        async with self._lock:
            key = id(context)
            if key in self._active:
                self._active[key] = max(0, self._active[key] - 1)
            await self._close_if_idle(context)

    @property
    def request(self) -> APIRequestContext:
        """Return the current context's HTTP client for non-rendered requests.

        Returns:
            A Playwright ``APIRequestContext``.
        """
        return self._current().request

    def _live_browser(self) -> Browser:
        """Return the launched browser.

        Returns:
            The browser.

        Raises:
            RuntimeError: Before :meth:`start`.
        """
        if self._browser is None:
            raise RuntimeError("BrowserSession.start() was not called")
        return self._browser

    def _current(self) -> BrowserContext:
        """Return the context new sites use.

        Returns:
            The context.

        Raises:
            RuntimeError: Before :meth:`start`.
        """
        if self._context is None:
            raise RuntimeError("BrowserSession.start() was not called")
        return self._context

    async def close(self) -> None:
        """Close the browser, ignoring errors during shutdown."""
        try:
            if self._browser is not None:
                await self._browser.close()
        except Exception:
            pass


async def _intercept(context: BrowserContext, page: Page) -> None:
    """Pause every request the page makes, redirects included, to refuse heavy files and local addresses.

    The Chrome DevTools Protocol is used because Playwright's routes never
    see a redirect, and a redirect to ``http://192.168.1.1/`` must be
    refused too (see ``netguard``). Requests still go through Chrome's own
    network stack.

    Args:
        context: The page's browser context.
        page: A new page, before anything is loaded in it.
    """
    session = await context.new_cdp_session(page)
    tasks: set[asyncio.Task[None]] = set()  # held by the listener, so running decisions are not collected

    def paused(event: dict[str, Any]) -> None:
        """Decide on a paused request without holding up the next event.

        Args:
            event: The ``Fetch.requestPaused`` event.
        """
        task = asyncio.ensure_future(_decide(session, event))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    session.on("Fetch.requestPaused", paused)
    await session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]})


async def _decide(session: CDPSession, event: dict[str, Any]) -> None:
    """Let one paused request go on, or fail it.

    Args:
        session: The page's DevTools session.
        event: The ``Fetch.requestPaused`` event.
    """
    url, kind = event["request"]["url"], str(event.get("resourceType", "")).lower()
    try:
        if kind in BLOCKED_RESOURCES:
            refuse = True
        elif kind == "document":  # a page or frame: also look its name up
            refuse = await netguard.is_blocked(url)
        else:
            refuse = netguard.is_local_quick(url)
        if refuse:
            await session.send("Fetch.failRequest", {"requestId": event["requestId"], "errorReason": "BlockedByClient"})
        else:
            await session.send("Fetch.continueRequest", {"requestId": event["requestId"]})
    except Exception:  # the page was closed meanwhile
        LOG.debug("Request decision for %s not sent", url)


async def load_page(context: BrowserContext, url: str, timeout_s: int) -> PageResult:
    """Open one page and read its text, links and HTML.

    Args:
        context: Playwright browser context.
        url: Address to open.
        timeout_s: Seconds allowed for navigation.

    Returns:
        The page result; ``error`` is set on failure.
    """
    result = PageResult(requested_url=url)
    page = await context.new_page()
    try:
        await _intercept(context, page)
        response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
        result.status = response.status if response else 0
        content_type = (response.headers.get("content-type", "") if response else "").lower()
        if response and content_type and "html" not in content_type:
            result.error = f"Not a web page ({content_type.split(';')[0]})"
            return result
        await _settle(page)
        result.final_url = page.url
        result.html = await page.content()
        result.title = await _safe_evaluate(page, "() => document.title", "")
        result.text = await _safe_evaluate(page, TEXT_JS, None)
        result.links = await _safe_evaluate(page, LINKS_JS, None)
        if result.text is None or result.links is None:
            # The page broke JavaScript built-ins (seen: "Map is not a
            # constructor"); read the HTML instead.
            from .detect import links_from_html, visible_text

            result.text = visible_text(result.html) if result.text is None else result.text
            result.links = links_from_html(result.html) if result.links is None else result.links
    except Exception as exc:  # Playwright raises many error types
        result.error = _short_error(exc)
    finally:
        await _close_quietly(page)
    return result


async def _safe_evaluate(page: Page, script: str, default: Any) -> Any:
    """Run a script in the page, returning ``default`` if the page breaks it.

    Args:
        page: Playwright page.
        script: JavaScript function source.
        default: Value on failure.

    Returns:
        The script's result or ``default``.
    """
    try:
        value = await page.evaluate(script)
        return default if value is None else value
    except Exception as exc:
        LOG.debug("evaluate failed on %s: %s", page.url, _short_error(exc))
        return default


async def _settle(page: Page) -> None:
    """Give client-side rendering a short chance to finish.

    Args:
        page: Playwright page.
    """
    with contextlib.suppress(Exception):
        await page.wait_for_load_state("networkidle", timeout=3000)


async def _close_quietly(page: Page) -> None:
    """Close a page without raising.

    Args:
        page: Playwright page.
    """
    with contextlib.suppress(Exception):
        await page.close()


def _short_error(exc: BaseException) -> str:
    """Reduce an exception to one readable line.

    Args:
        exc: Any exception.

    Returns:
        First line of the message, at most 160 characters.
    """
    text = str(exc).strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:160]


def is_bot_wall(page: PageResult) -> bool:
    """Check whether a page is a bot check rather than real content.

    Args:
        page: Loaded page.

    Returns:
        True for Cloudflare-style interstitials and CAPTCHAs.
    """
    short_page = len(page.text) < 1500
    return short_page and bool(BOT_WALL_PATTERN.search(f"{page.title} {page.text[:800]}"))


PERMANENT_ERRORS = (
    "ERR_NAME_NOT_RESOLVED",
    "ERR_NAME_RESOLUTION_FAILED",
    "ERR_ADDRESS_INVALID",
    "ERR_INVALID_URL",
    "ERR_UNSAFE_PORT",
    "ERR_DISALLOWED_URL_SCHEME",
    "ERR_TOO_MANY_REDIRECTS",
    "ENOTFOUND",
    "ERR_BLOCKED_BY_CLIENT",
    netguard.BLOCKED_ERROR,
)
"""Errors another attempt cannot fix: the name does not exist, or the URL is unusable."""


def is_permanent_error(page: PageResult) -> bool:
    """Tell whether a failure will not change on retry (or over plain http).

    Args:
        page: Failed page.

    Returns:
        True for unknown domain names and unusable addresses.
    """
    return any(code in (page.error or "") for code in PERMANENT_ERRORS)


def is_retryable(page: PageResult) -> bool:
    """Decide whether a failed load deserves another attempt.

    Args:
        page: Loaded (or failed) page.

    Returns:
        True for timeouts, temporary network errors and 429/5xx statuses;
        False for unknown domains and other permanent errors.
    """
    if page.error:
        return not page.error.startswith("Not a web page") and not is_permanent_error(page)
    return page.status == 429 or page.status >= 500


async def load_with_retries(context: BrowserContext, url: str, settings: CrawlSettings) -> PageResult:
    """Open a page, retrying transient failures with backoff.

    Args:
        context: Playwright browser context.
        url: Address to open.
        settings: Crawl settings (timeout and retry count).

    Returns:
        The last page result.
    """
    if await netguard.is_blocked(url):
        return PageResult(requested_url=url, error=netguard.BLOCKED_ERROR)
    attempt = 0
    while True:
        try:
            page = await asyncio.wait_for(
                load_page(context, url, settings.page_timeout_s),
                timeout=settings.page_timeout_s + 15,
            )
        except TimeoutError:
            page = PageResult(requested_url=url, error="Page load hung")
        if attempt >= settings.retries or not is_retryable(page):
            return page
        attempt += 1
        await asyncio.sleep(2 * attempt)


async def fetch_raw(
    request: APIRequestContext, url: str, timeout_s: int = 15, max_bytes: int = 2_000_000
) -> tuple | None:
    """Download a URL without rendering it (robots.txt, sitemaps, JSON).

    Args:
        request: Playwright ``APIRequestContext``.
        url: Address to download.
        timeout_s: Seconds allowed.
        max_bytes: Larger bodies are cut to this size.

    Returns:
        ``(status, body_text, content_type)``, or None on network failure.
    """
    try:
        response = await netguard.get_safely(request, "get", url, timeout_s)
        if response is None:
            return None
        body = await response.body()
        text = body[:max_bytes].decode("utf-8", errors="replace")
        return response.status, text, response.headers.get("content-type", "").lower()
    except Exception as exc:
        LOG.debug("fetch_raw failed for %s: %s", url, _short_error(exc))
        return None


async def resolve_redirect(
    request: APIRequestContext, url: str, timeout_s: int = 10, allow_get: bool = True
) -> str | None:
    """Find where a link leads without loading the page in the browser.

    A HEAD request follows the redirects. Some servers refuse HEAD; then a
    GET is tried, unless ``allow_get`` is False (used when the page is about
    to be opened anyway, so it is not downloaded twice).

    Args:
        request: Playwright ``APIRequestContext``.
        url: Link to resolve.
        timeout_s: Seconds allowed per attempt.
        allow_get: Whether to fall back to GET.

    Returns:
        The final address (the same address when there is no redirect), or
        None when it could not be resolved.
    """
    for method in ("head", "get") if allow_get else ("head",):
        try:
            response = await netguard.get_safely(request, method, url, timeout_s)
            if response is None:
                return None
            if response.status < 400:
                return response.url or url
        except Exception as exc:
            LOG.debug("resolve_redirect %s failed for %s: %s", method, url, _short_error(exc))
    return None


async def head_once(request: APIRequestContext, url: str, timeout_s: int = 10) -> tuple[int, str] | None:
    """Ask whether a page exists without downloading it or following redirects.

    Args:
        request: Playwright ``APIRequestContext``.
        url: Address to check.
        timeout_s: Seconds allowed.

    Returns:
        ``(status, location)`` where location is the redirect target (empty
        when not redirected), or None on network failure.
    """
    try:
        if await netguard.is_blocked(url):
            return None
        response = await request.head(url, timeout=timeout_s * 1000, max_redirects=0)
        return response.status, response.headers.get("location", "")
    except Exception as exc:
        LOG.debug("head_once failed for %s: %s", url, _short_error(exc))
        return None
