"""Crawl one site and collect support signals."""

from __future__ import annotations

import asyncio
import heapq
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlparse

from . import detect
from .browser import (
    PERMANENT_ERRORS,
    BrowserSession,
    fetch_raw,
    head_once,
    is_bot_wall,
    is_permanent_error,
    load_with_retries,
    resolve_redirect,
)
from .config import (
    ARTICLE_PATH_PATTERN,
    FOLLOW_PATTERN,
    FOLLOW_WEAK_PATTERN,
    GUIDE_PAGES,
    KIND_COURSE,
    KIND_DIGITAL,
    KIND_DONATION,
    KIND_EVENT,
    KIND_GIFT,
    KIND_MEMBERSHIP,
    KIND_SERVICE,
    KIND_SHOP,
    KIND_STATUS,
    LINK_HUBS,
    PROBE_PATHS,
    SKIP_ANCHOR_PATTERN,
    SKIP_HREF_PATTERN,
    SKIP_PATH_PATTERN,
    CrawlSettings,
)
from .memory import HOME, OTHER, PAGE, SITE, RunMemory
from .models import PageResult, Signal, Site, SiteResult
from .owners import site_key
from .robots import RobotsCache
from .urls import (
    absolute,
    canonical,
    crawl_key,
    github_owner,
    github_repo,
    host_matches,
    host_of,
    is_shortener,
    is_web_url,
    no_crawl_rule,
    origin_of,
    same_owner,
    same_site,
    unwrap_redirect,
)

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext

LOG = logging.getLogger(__name__)

SOCIAL_HOSTS = (
    "twitter.com",
    "x.com",
    "instagram.com",
    "facebook.com",
    "tiktok.com",
    "linkedin.com",
    "threads.net",
    "bsky.app",
    "mastodon.social",
    "discord.gg",
    "discord.com",
    "reddit.com",
    "t.me",
    "spotify.com",
    "apple.com",
    "google.com",
)
"""Social networks: links to them from a channel or link hub are not the person's own site."""
DEAD_ERRORS = (
    "ERR_NAME_NOT_RESOLVED",
    "ERR_CONNECTION_REFUSED",
    "ERR_ADDRESS_UNREACHABLE",
    "ERR_CERT",
    "ERR_SSL",
    "ERR_CONNECTION_CLOSED",
)
"""Browser errors that mean the site is gone, not just slow."""
SITEMAP_LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.IGNORECASE)
"""A page address in a sitemap."""
MAX_SHORT_LINKS = 6
"""Most short links resolved per row."""

WORD_KINDS: tuple[tuple[str, str], ...] = (
    (r"gift", KIND_GIFT),
    (r"ticket|register|registration|rsvp|event", KIND_EVENT),
    (r"member|subscri|join", KIND_MEMBERSHIP),
    (r"course|class|workshop|lesson", KIND_COURSE),
    (r"coach|session|consult|book a call", KIND_SERVICE),
    (r"donat|give", KIND_DONATION),
    (r"shop|store|merch|order|buy", KIND_SHOP),
)
"""Words in a link's text or address that say what an unknown target sells."""


# ---------------------------------------------------------------------------
# Frontier of pages to visit on one site
# ---------------------------------------------------------------------------


@dataclass
class Frontier:
    """Priority queue of pages to visit, with de-duplication.

    Lower priority numbers are visited first.

    Attributes:
        limit: Maximum pages that may be taken from the frontier.
    """

    limit: int
    _heap: list[tuple[int, int, str]] = field(default_factory=list)
    _seen: set[str] = field(default_factory=set)
    _counter: int = 0
    taken: int = 0

    def add(self, url: str, priority: int) -> bool:
        """Queue a page unless it was queued before.

        Args:
            url: Absolute URL.
            priority: Lower runs earlier.

        Returns:
            True when the page was newly queued.
        """
        key = crawl_key(url)
        if key in self._seen:
            return False
        self._seen.add(key)
        self._counter += 1
        heapq.heappush(self._heap, (priority, self._counter, url))
        return True

    def has(self, url: str) -> bool:
        """Check whether an address was already queued or visited.

        Args:
            url: Absolute URL.

        Returns:
            True when it was.
        """
        return crawl_key(url) in self._seen

    def refund(self) -> None:
        """Give back one page of budget (for a page reused from the cache)."""
        self.taken = max(0, self.taken - 1)

    def mark_seen(self, url: str) -> None:
        """Record an address (such as a redirect target) as already visited.

        Args:
            url: Absolute URL.
        """
        self._seen.add(crawl_key(url))

    def next(self) -> str | None:
        """Take the next page, respecting the page limit.

        Returns:
            A URL, or None when the limit is reached or nothing is queued.
        """
        if self.taken >= self.limit or not self._heap:
            return None
        self.taken += 1
        return heapq.heappop(self._heap)[2]

    @property
    def remaining_budget(self) -> int:
        """Pages that may still be taken.

        Returns:
            A non-negative number.
        """
        return max(0, self.limit - self.taken)

    def queued(self) -> int:
        """Number of pages waiting.

        Returns:
            Queue length.
        """
        return len(self._heap)


def _short_link_signals(page_url: str, short: str, target: str, anchor: str, own_host: str) -> list[Signal]:
    """Turn a resolved short link to another site into signals.

    A target on a known platform becomes a platform signal; any other target
    becomes a signal when the link's words say what it offers ("Tickets").

    Args:
        page_url: Page the link is on.
        short: The short link.
        target: Where it leads.
        anchor: Link text.
        own_host: Host of the site being crawled.

    Returns:
        Signals, marked as found through a short link.
    """
    found = detect.signals_from_links(page_url, [(target, anchor)], own_host)
    kind = None if found else guess_kind(f"{anchor} {target}")
    if kind:
        found = [
            Signal(kind=kind, label=f"Link: {anchor.strip()[:60] or host_of(target)}", page_url=page_url, link=target)
        ]
    for signal in found:
        signal.method = "short-link"
        signal.snippet = signal.snippet or f"{short} -> {target}"
    return found


# ---------------------------------------------------------------------------
# Candidate pages
# ---------------------------------------------------------------------------


def follow_priority(url: str, anchor: str) -> int | None:
    """Score how promising a same-site link is (lower is better).

    Only the link text and the path count: the site's own name never does
    (``book.micro.blog`` is not a page about books).

    Args:
        url: Link address.
        anchor: Link text.

    Returns:
        0 for gift words, 1 for pay/support words in the text, 2 for them in
        the path or for buy/attend words in the text, 3 for buy/attend words
        in the path or for gift guides, or None when the link is not worth
        following. Files, feeds, logins and articles are not followed unless
        the link text itself names a way to pay or support; an article
        titled with "gift" or "giving" is not ("Gift giving revisited").
    """
    path = urlparse(url).path or "/"
    if SKIP_PATH_PATTERN.search(path) or SKIP_HREF_PATTERN.search(url) or SKIP_ANCHOR_PATTERN.search(anchor or ""):
        return None
    path_words = re.sub(r"[-_/.]", " ", unquote(path))
    anchor = anchor or ""
    if ARTICLE_PATH_PATTERN.search(path):
        return 1 if OFFER_ANCHOR.search(anchor) or FOLLOW_PATTERN.search(GIFT_WORDS.sub(" ", anchor)) else None
    if GUIDE_PAGES.search(path):
        return 3  # other people's products: read last
    if re.search(r"\bgift", f"{anchor} {path_words}", re.IGNORECASE):
        return 0
    if FOLLOW_PATTERN.search(anchor):
        return 1
    return _weaker_priority(anchor, path_words)


GIFT_WORDS = re.compile(r"\bgift\w*|\bgiv(e|es|ing)\b", re.IGNORECASE)
"""Gift and giving words, which in an article's title are its topic, not an offer."""
OFFER_ANCHOR = re.compile(
    r"\bgift[ -]?(cards?|certificates?|vouchers?|memberships?|subscriptions?|shop)\b|\bways to give\b", re.IGNORECASE
)
"""Gift words that name an offer even in an article's link."""


def _weaker_priority(anchor: str, path_words: str) -> int | None:
    """Score a link without gift words or pay words in its text.

    Args:
        anchor: Link text.
        path_words: The link's path with separators turned into spaces.

    Returns:
        2 for pay words in the path or buy/attend words in the text, 3 for
        buy/attend words in the path, otherwise None.
    """
    if FOLLOW_PATTERN.search(path_words) or FOLLOW_WEAK_PATTERN.search(anchor):
        return 2
    if FOLLOW_WEAK_PATTERN.search(path_words):
        return 3
    return None


def same_site_candidates(page: PageResult, own_host: str) -> list[tuple[str, int]]:
    """List same-site links worth visiting, with priorities.

    Subdomains of the same owner count as the same site, so a link from
    ``hgcny.wildones.org`` to ``join.wildones.org`` is followed, and so do
    hosts named after the site (``remnote.com`` to ``remnote.myspreadshop.com``,
    ``fluidkitchen.carrd.co`` to ``fluidkitchen-shop.carrd.co``).

    Args:
        page: Loaded page.
        own_host: Host of the site being crawled.

    Returns:
        ``(url, priority)`` pairs.
    """
    out = []
    for href, anchor in page.links:
        url = absolute(page.final_url or page.requested_url, str(href))
        if not url or not same_owner(host_of(url), own_host):
            continue
        priority = follow_priority(url, str(anchor))
        if priority is not None:
            out.append((url, priority))
    return out


def external_links(page: PageResult, own_host: str) -> list[str]:
    """List distinct off-site links on a page.

    Args:
        page: Loaded page.
        own_host: Host of the site being crawled.

    Returns:
        Absolute URLs on other hosts, redirect wrappers removed.
    """
    seen, out = set(), []
    for href, _ in page.links:
        url = absolute(page.final_url or page.requested_url, unwrap_redirect(str(href)))
        if url and not same_site(host_of(url), own_host) and url not in seen:
            seen.add(url)
            out.append(url)
    return out


def short_links(page: PageResult) -> list[tuple[str, str]]:
    """List link-shortener links on a page with their link text.

    Args:
        page: Loaded page.

    Returns:
        Distinct ``(url, anchor)`` pairs on shortener hosts.
    """
    seen, out = set(), []
    for href, anchor in page.links:
        url = absolute(page.final_url or page.requested_url, str(href))
        if url and is_shortener(url) and url not in seen:
            seen.add(url)
            out.append((url, str(anchor)))
    return out


def guess_kind(text: str) -> str | None:
    """Guess what an unrecognized link offers from its words.

    Args:
        text: Link text and address together.

    Returns:
        A ``KIND_*`` constant, or None when no word fits.
    """
    for pattern, kind in WORD_KINDS:
        if re.search(pattern, text or "", re.IGNORECASE):
            return kind
    return None


def link_hub_targets(urls: Iterable[str]) -> list[str]:
    """Pick link-in-bio pages from a list of links.

    Args:
        urls: Absolute URLs.

    Returns:
        URLs on link-hub hosts.
    """
    return [u for u in urls if host_matches(host_of(u), LINK_HUBS)]


def reusable_links(url: str, links: Iterable[tuple]) -> list[tuple]:
    """Keep the links a row reusing a page can act on, for saving between runs.

    A reused page's links are only followed when they are worth visiting
    (``same_site_candidates``), lead to a link-in-bio page, or are short
    links. Every other link is dropped, which keeps ``pages.jsonl`` small.

    Args:
        url: The page's address.
        links: Its ``(href, anchor)`` pairs.

    Returns:
        The pairs worth keeping, in their original order.
    """
    page = PageResult(requested_url=url, final_url=url, status=200, links=list(links))
    hubs = set(link_hub_targets(external_links(page, host_of(url))))
    shorts = {short for short, _ in short_links(page)}
    kept = []
    for href, anchor in page.links:
        target = absolute(url, str(href))
        if not target:
            continue
        unwrapped = absolute(url, unwrap_redirect(str(href)))
        if follow_priority(target, str(anchor)) is not None or target in shorts or unwrapped in hubs:
            kept.append((href, anchor))
    return kept


def creator_websites(urls: Iterable[str], limit: int = 2) -> list[str]:
    """Pick likely personal or organization sites from a creator's links.

    Args:
        urls: Absolute URLs found on a channel or link hub.
        limit: Maximum sites returned.

    Returns:
        Up to ``limit`` origins that are not social networks or known platforms.
    """
    out: list[str] = []
    for url in urls:
        host = host_of(url)
        if (
            host_matches(host, SOCIAL_HOSTS)
            or host_matches(host, LINK_HUBS)
            or detect.match_platform(url)
            or "youtube" in host
        ):
            continue
        origin = origin_of(url) + "/"
        if origin not in out:
            out.append(origin)
        if len(out) >= limit:
            break
    return out


def parse_sitemap(body: str) -> list[str]:
    """Extract ``<loc>`` addresses from a sitemap or sitemap index.

    Args:
        body: Sitemap XML.

    Returns:
        Addresses in document order.
    """
    return SITEMAP_LOC_RE.findall(body or "")


HOME_MISSING = "home-missing"
"""Status of a site whose home page failed while other pages may still work."""


def home_page_only_failure(page: PageResult) -> bool:
    """Tell whether a failed home page says nothing about the rest of the site.

    A 404 or a non-HTML home page is common on GitHub Pages project sites,
    file hosts and feeds while the saved pages themselves work.

    Args:
        page: The failed home page.

    Returns:
        True for 404/410 and "Not a web page" answers.
    """
    return page.status in (404, 410) or (page.error or "").startswith("Not a web page")


def is_site_wide_failure(result: SiteResult) -> bool:
    """Tell whether a site-wide row's failure means every page will fail.

    Only an unknown domain or a bot check is assumed to affect every page;
    a missing home page or a 403 on it is not.

    Args:
        result: A site-wide row's result.

    Returns:
        True when other rows of the site should not be tried.
    """
    if result.status == "dead":
        return any(code in (result.note or "") for code in PERMANENT_ERRORS)
    return result.status == "blocked" and result.note == "Bot check page"


def classify_failure(page: PageResult) -> str:
    """Name the reason a site's first page failed.

    Args:
        page: Failed page.

    Returns:
        ``dead``, ``blocked`` or ``error``.
    """
    if page.status in (404, 410) or any(code in page.error for code in DEAD_ERRORS):
        return "dead"
    if page.status in (401, 403, 429):
        return "blocked"
    return "error"


# ---------------------------------------------------------------------------
# Site crawler
# ---------------------------------------------------------------------------


@dataclass
class CrawlShared:
    """What every row of a run shares.

    Attributes:
        robots: Shared robots.txt cache.
        settings: Crawl settings.
        seen: Keys already crawled in this run, shared by every site:
            ``channel:<url>``, ``designer:<url>`` and ``site:<site key>``.
        memory: What this run already did (pages read, short links, Shopify
            checks, dead or blocked sites).
    """

    robots: RobotsCache
    settings: CrawlSettings
    seen: set[str] = field(default_factory=set)
    memory: RunMemory = field(default_factory=RunMemory)


class SiteCrawler:
    """Visit one site's pages and gather every signal.

    Attributes:
        site: Site being crawled.
        result: Result filled in as the crawl runs (kept on timeout).
    """

    def __init__(self, shared: CrawlShared, context: BrowserContext, site: Site) -> None:
        """Prepare a crawl.

        Args:
            shared: What every row of the run shares.
            context: Browser context acquired for this site.
            site: Site to crawl.
        """
        self._context = context
        self._robots = shared.robots
        self._settings = shared.settings
        self._seen = shared.seen
        self._memory = shared.memory
        self._cache = self._memory.pages
        self.site = site
        self.result = SiteResult(key=site.key, source=site.source)

    # -- helpers ----------------------------------------------------------

    def _add(self, signals: Iterable[Signal]) -> None:
        """Merge signals into the result without duplicates.

        Args:
            signals: New signals.
        """
        self.result.signals = detect.dedupe(list(self.result.signals) + list(signals))

    def _status_signal(self, label: str, page_url: str, note: str = "") -> None:
        """Record a status line (block, robots refusal, dead page).

        Args:
            label: Short description.
            page_url: Page concerned.
            note: Extra detail.
        """
        self._add([Signal(kind=KIND_STATUS, label=label, page_url=page_url, snippet=note[:200], method="status")])

    async def _raw(self, url: str, check_robots: bool = True) -> tuple | None:
        """Download without rendering, using this site's context.

        Args:
            url: Address.
            check_robots: Apply robots.txt; off only for sitemaps, which
                robots.txt itself points to.

        Returns:
            ``(status, body, content_type)``, or None when not allowed or on
            network failure.
        """
        if no_crawl_rule(url) or (check_robots and not await self._robots.allowed(url)):
            return None
        fetched = await fetch_raw(self._context.request, url)
        await asyncio.sleep(self._settings.raw_delay_s)
        return fetched

    async def _html(self, url: str, needle: str) -> PageResult | None:
        """Get a page cheaply: plain download first, the browser only if needed.

        Args:
            url: Address.
            needle: Text the downloaded HTML must contain to be usable
                (such as ``ytInitialData``); otherwise the browser is used.

        Returns:
            A page (text and links taken from the HTML when downloaded), or
            None when robots.txt or the site's terms forbid it.
        """
        fetched = await self._raw(url)
        if fetched and fetched[0] == 200 and needle in fetched[1]:
            self.result.pages_visited.append(url)
            return PageResult(
                requested_url=url,
                final_url=url,
                status=200,
                title="",
                text=detect.visible_text(fetched[1]),
                links=detect.links_from_html(fetched[1]),
                html=fetched[1],
            )
        return await self._open(url)

    async def _open(self, url: str) -> PageResult | None:
        """Open a page if its site's terms and robots.txt allow it; record it as visited.

        Args:
            url: Address.

        Returns:
            The page, or None when the site's terms or robots.txt forbid it.
        """
        rule = no_crawl_rule(url)
        if rule:
            self._status_signal(f"Not opened: {rule.owner} terms forbid automated access", url, rule.terms_url)
            return None
        if not await self._robots.allowed(url):
            self._status_signal("Skipped by robots.txt", url)
            return None
        page = await load_with_retries(self._context, url, self._settings)
        self.result.pages_visited.append(page.final_url or url)
        await asyncio.sleep(self._settings.delay_s)
        return page

    # -- entry point --------------------------------------------------------

    async def run(self) -> SiteResult:
        """Crawl according to the site's source.

        Returns:
            The finished result.
        """
        handlers = {
            "youtube": self._crawl_channel,
            "youtube-video": self._crawl_video,
            "github": self._crawl_github,
            "model3d": self._crawl_model,
            "designer": self._crawl_designer,
            "wikipedia": self._crawl_wikipedia,
            "item": self._crawl_items,
            "page": self._crawl_page,
        }
        await handlers.get(self.site.source, self._crawl_web)()
        return self.result

    # -- ordinary websites -----------------------------------------------

    async def _crawl_web(self, start_url: str | None = None) -> None:
        """Crawl a website: homepage, saved pages, likely shop/support pages.

        Args:
            start_url: Site to crawl instead of the planned start URL (used
                for an official site found on Wikipedia). Saved bookmarks are
                only added when crawling the planned site.
        """
        start = start_url or self.site.start_url
        own_host = host_of(start)
        frontier = self._web_frontier(start, saved=not start_url)
        first = True
        while (url := frontier.next()) is not None:
            page = await self._open(url)
            is_start, first = first, False
            if is_start:
                page, stop = await self._start_page(url, page, frontier)
                if stop:
                    return
            if page is not None and page.ok:
                own_host = await self._read_site_page(page, own_host, frontier, HOME if is_start else SITE)
        if self._settings.probe_paths and frontier.queued() == 0 and frontier.remaining_budget:
            await self._probe_common_paths(frontier, origin_of(start))

    def _web_frontier(self, start: str, saved: bool) -> Frontier:
        """Start a site's frontier with its start page and, optionally, its saved pages.

        Args:
            start: Start page.
            saved: Also queue up to three saved pages on the same site.

        Returns:
            The frontier.
        """
        frontier = Frontier(limit=self._settings.max_pages)
        frontier.add(start, -1)
        own_host = host_of(start)
        for bookmark in self.site.bookmarks[:3] if saved else []:
            if same_site(host_of(bookmark.url), own_host):
                frontier.add(bookmark.url, 3)
        return frontier

    async def _start_page(
        self, url: str, page: PageResult | None, frontier: Frontier
    ) -> tuple[PageResult | None, bool]:
        """Check the first page of a site crawl.

        Args:
            url: Its address.
            page: The loaded page, or None when robots.txt forbids it.
            frontier: The site's frontier.

        Returns:
            ``(page, stop)``: the usable page or None, and whether the whole
            crawl should stop. A missing home page does not stop it: the rest
            of the site may still exist.
        """
        if page is None:
            self.result.status = "robots"
            self.result.note = f"robots.txt asks bots not to open {url}"
            return None, True
        usable = await self._handle_first_page(page, frontier)
        if usable is None:
            return None, self.result.status != HOME_MISSING
        return usable, False

    async def _read_site_page(self, page: PageResult, own_host: str, frontier: Frontier, owner: str) -> str:
        """Find options on one page of a site and queue its promising links.

        Args:
            page: A page that loaded.
            own_host: The site's host so far.
            frontier: The site's frontier.
            owner: ``HOME`` for the start page, ``SITE`` for the others.

        Returns:
            The site's host, updated when the page redirected to another host.
        """
        if self.result.status == HOME_MISSING:
            self.result.status = "ok"  # another page worked; the note keeps the home-page problem
        own_host = host_of(page.final_url) or own_host
        await self._read_page(page, own_host, frontier, owner)
        await self._check_shopify(page)
        return own_host

    async def _read_page(self, page: PageResult, own_host: str, frontier: Frontier, owner: str) -> None:
        """Record a page's options, queue its promising links, and follow hubs and short links.

        Args:
            page: A page that loaded.
            own_host: Host of the site being crawled.
            frontier: The row's frontier.
            owner: Which kind of row read the page (``HOME``, ``SITE`` or ``PAGE``).
        """
        frontier.mark_seen(page.final_url)
        found = detect.analyse_page(page.final_url, page.text, page.links, page.html, own_host)
        self._remember(page, owner, found)
        self._add(found)
        for link, priority in same_site_candidates(page, own_host):
            frontier.add(link, priority)
        await self._follow_hubs(page, own_host)
        await self._resolve_short_links(page, own_host, frontier)

    async def _handle_first_page(self, page: PageResult, frontier: Frontier) -> PageResult | None:
        """Handle the homepage: failures, http fallback, bot walls and sitemaps.

        Args:
            page: The first page loaded.
            frontier: The site's frontier.

        Returns:
            The usable first page (possibly the http:// retry), or None when
            the crawl should stop.
        """
        if (
            not page.ok
            and page.requested_url.startswith("https://")
            and not page.status
            and not is_permanent_error(page)
        ):
            retry = await self._open("http://" + page.requested_url[len("https://") :])
            if retry is not None and retry.ok:
                page = retry
        if not page.ok:
            self.result.note = page.error or f"HTTP {page.status}"
            if home_page_only_failure(page):
                self.result.status = HOME_MISSING
                self.result.note = f"Home page unavailable ({self.result.note})"
                return None
            self.result.status = classify_failure(page)
            self._status_signal(f"Site {self.result.status}", page.requested_url, self.result.note)
            return None
        if is_bot_wall(page):
            self.result.status = "blocked"
            self.result.note = "Bot check page"
            self._status_signal("Blocked by bot check", page.final_url, page.title)
            return None
        if self._settings.use_sitemap:
            await self._queue_from_sitemap(page.final_url, frontier)
        return page

    async def _queue_from_sitemap(self, page_url: str, frontier: Frontier) -> None:
        """Queue likely pages listed in the site's sitemap.

        Args:
            page_url: Any page on the site.
            frontier: The site's frontier.
        """
        own_host = host_of(page_url)
        declared = [absolute(page_url, s) for s in await self._robots.sitemaps(page_url)]
        sitemaps = [s for s in declared if s and is_web_url(s)] or [origin_of(page_url) + "/sitemap.xml"]
        locations: list[str] = []
        for sitemap_url in sitemaps[:2]:
            fetched = await self._raw(sitemap_url, check_robots=False)
            if not fetched or fetched[0] != 200:
                continue
            found = parse_sitemap(fetched[1])
            found = [u for u in found if is_web_url(u)]
            children = [u for u in found if u.endswith(".xml")]
            locations += [u for u in found if not u.endswith(".xml")]
            for child in children[:3]:
                child_fetch = await self._raw(child, check_robots=False)
                if child_fetch and child_fetch[0] == 200:
                    locations += parse_sitemap(child_fetch[1])
        for url in locations[:5000]:
            if same_site(host_of(url), own_host):
                priority = follow_priority(url, "")
                if priority is not None:
                    frontier.add(url, priority + 1)

    async def _probe_common_paths(self, frontier: Frontier, origin: str) -> None:
        """Try well-known shop and support paths when nothing else was found.

        Args:
            frontier: The site's frontier.
            origin: Scheme and host of the site, without a trailing slash.
        """
        if await self._answers_everything(origin):
            return  # every guess would "exist"
        for path in PROBE_PATHS:
            if frontier.remaining_budget == 0:
                return
            url = await self._probe_target(origin + path, frontier)
            if url is None:
                continue
            fetched = await self._raw(url)
            if not (fetched and fetched[0] == 200 and "html" in fetched[2]):
                continue
            frontier.add(url, 2)
            frontier.next()  # the probe uses one page of budget
            frontier.mark_seen(url)
            text = detect.visible_text(fetched[1])
            if detect.needs_browser(fetched[1], text):
                page = await self._open(url)
                if not page or not page.ok:
                    continue
            else:
                self.result.pages_visited.append(url)
                page = PageResult(
                    requested_url=url,
                    final_url=url,
                    status=200,
                    title="",
                    text=text,
                    links=detect.links_from_html(fetched[1]),
                    html=fetched[1],
                )
            found = detect.analyse_page(page.final_url, page.text, page.links, page.html, host_of(page.final_url))
            self._remember(page, SITE, found)
            self._add(found)

    async def _answers_everything(self, origin: str) -> bool:
        """Tell whether a site answers made-up addresses with a normal page.

        Single-page apps and some hosts return 200 for every path, which
        would make every guessed path (``/shop``, ``/donate`` ...) look real
        and waste the page budget on copies of one page.

        Args:
            origin: Scheme and host.

        Returns:
            True when a nonsense path gets a 200 answer.
        """
        checked = await head_once(self._context.request, f"{origin}/gift-finder-check-{abs(hash(origin)) % 10**8}")
        if checked is None or checked[0] in (405, 501):
            return False
        return checked[0] == 200

    async def _probe_target(self, url: str, frontier: Frontier) -> str | None:
        """Check a guessed path cheaply and say whether it is a new page.

        A HEAD request without following redirects is used, so a guess that
        redirects to a page already read (often the home page) costs no
        download.

        Args:
            url: Guessed address such as ``https://a.org/shop``.
            frontier: The site's frontier.

        Returns:
            The address to download, or None when it does not exist or was
            already read.
        """
        if frontier.has(url) or canonical(url) in self._cache:
            return None
        if no_crawl_rule(url) or not await self._robots.allowed(url):
            return None
        checked = await head_once(self._context.request, url)
        await asyncio.sleep(self._settings.raw_delay_s)
        if checked is None:
            return url  # HEAD failed: let the download decide
        status, location = checked
        if status in (301, 302, 303, 307, 308) and location:
            target = absolute(url, location)
            if (
                not target
                or not same_site(host_of(target), host_of(url))
                or frontier.has(target)
                or canonical(target) in self._cache
            ):
                return None
            return target
        return url if status in (200, 405, 501) else None  # 405/501: HEAD unsupported, try GET

    async def _follow_hubs(self, page: PageResult, own_host: str) -> None:
        """Open link-in-bio pages a site links to and analyse them.

        Args:
            page: A loaded page.
            own_host: Host of the site being crawled.
        """
        if not self._settings.follow_link_hubs:
            return
        for hub in link_hub_targets(external_links(page, own_host))[:2]:
            await self._read_once(hub)

    async def _read_once(self, url: str) -> PageResult | None:
        """Read an outside page (link hub, creator site, item) once per run.

        A page already read by any row is not opened again; its findings
        are added to this row.

        Args:
            url: Address.

        Returns:
            The page when it was opened now, else None.
        """
        cached = self._memory.page(url)
        if cached:
            self._add(cached[1])
            return None
        page = await self._open(url)
        if not page or not page.ok or is_bot_wall(page):
            return None
        found = detect.analyse_page(page.final_url, page.text, page.links, page.html, host_of(page.final_url))
        self._remember(page, OTHER, found)
        self._add(found)
        return page

    async def _resolve_short_links(self, page: PageResult, own_host: str, frontier: Frontier) -> None:
        """Resolve bit.ly-style links and treat the targets like normal links.

        A target on the same site is queued; a target on a known platform
        becomes a platform signal; any other target becomes a signal when the
        link's words say what it offers ("Tickets", "Shop").

        Args:
            page: A loaded page.
            own_host: Host of the site being crawled.
            frontier: The site's frontier.
        """
        if not self._settings.resolve_short_links:
            return
        resolved = sum(1 for s in self.result.signals if s.method == "short-link")
        for short, anchor in short_links(page)[: max(0, MAX_SHORT_LINKS - resolved)]:
            target = await self._short_link_target(short)
            if not target:
                continue
            if same_site(host_of(target), own_host):
                frontier.add(target, follow_priority(target, anchor) or 2)
            else:
                self._add(_short_link_signals(page.final_url, short, target, anchor, own_host))

    async def _short_link_target(self, short: str) -> str | None:
        """Resolve a short link once per run, when robots.txt and the site's terms allow.

        Args:
            short: The short link.

        Returns:
            Where it leads, or None when it cannot be resolved or leads nowhere new.
        """
        if no_crawl_rule(short) or not await self._robots.allowed(short):
            return None
        if short not in self._memory.short_links:
            self._memory.short_links[short] = await resolve_redirect(self._context.request, short)
        target = self._memory.short_links[short]
        if not target or canonical(target) == canonical(short):
            return None
        return target

    async def _check_shopify(self, page: PageResult) -> None:
        """List products, gift cards first, when the site is a Shopify store.

        Args:
            page: A loaded page.
        """
        if not self._settings.check_shopify or not detect.is_shopify(page.html):
            return
        origin = origin_of(page.final_url)
        if origin in self._memory.shopify_checked:
            return
        self._memory.shopify_checked.add(origin)
        fetched = await self._raw(origin + "/products.json?limit=250")
        if not fetched or fetched[0] != 200:
            return
        try:
            payload = json.loads(fetched[1])
        except ValueError:
            return
        self._add(detect.signals_from_shopify_products(origin, payload, currency=detect.shopify_currency(page.html)))

    # -- YouTube -------------------------------------------------------------

    async def _crawl_channel(self, channel_url: str | None = None) -> None:
        """Read a channel page for its links and channel memberships.

        Args:
            channel_url: Channel to read; defaults to the site's start URL.
        """
        url = channel_url or self.site.start_url
        self._seen.add(f"channel:{url.lower()}")
        page = await self._html(url, "ytInitialData")
        if page is not None and page.ok:
            aliases = {f"channel:{a}" for a in detect.youtube_channel_aliases(page.html)}
            if (aliases - {f"channel:{url.lower()}"}) & self._seen:
                self.result.status = "duplicate"
                self.result.note = "Same channel as another row (different address)"
                return
            self._seen.update(aliases)
        if page is None:
            self.result.status = "robots"
            return
        if not page.ok:
            self.result.status = classify_failure(page)
            self.result.note = page.error or f"HTTP {page.status}"
            return
        if detect.youtube_has_join(page.html):
            self._add(
                [
                    Signal(
                        kind=KIND_MEMBERSHIP,
                        label="YouTube channel membership (Join)",
                        page_url=page.final_url,
                        link=page.final_url + "/join",
                        giftable=True,
                        method="youtube",
                    )
                ]
            )
        links = detect.youtube_links(page.html)
        self._add(detect.signals_from_links(page.final_url, [(u, "") for u in links], "youtube.com"))
        await self._follow_creator_links(links)

    async def _follow_creator_links(self, links: list[str]) -> None:
        """Open a creator's link hub and own website, one page each.

        Args:
            links: External links found on the channel.
        """
        targets = link_hub_targets(links)[:1] if self._settings.follow_link_hubs else []
        targets += [u for u in creator_websites(links) if f"site:{site_key(u)}" not in self._seen]
        for target in targets:
            await self._read_once(target)
            if not host_matches(host_of(target), LINK_HUBS):
                self._seen.add(f"site:{site_key(target)}")

    async def _crawl_video(self) -> None:
        """Find a video's or playlist's channel, then crawl the channel once per run."""
        page = await self._html(self.site.start_url, "canonicalBaseUrl")
        if page is None or not page.ok:
            self.result.status = "robots" if page is None else classify_failure(page)
            return
        channel = detect.youtube_channel_from_video(page.html)
        if not channel:
            self.result.status = "error"
            self.result.note = "Channel not found on the page"
            return
        self.result.note = f"Channel: {channel}"
        candidates = {channel.lower(), *detect.youtube_channel_aliases(page.html, video=True)}
        if any(f"channel:{c}" in self._seen for c in candidates):
            self.result.status = "duplicate"
            return
        await self._crawl_channel(channel)

    # -- one saved page ----------------------------------------------------

    def _remember(self, page: PageResult, owner: str, signals: list[Signal]) -> None:
        """Cache a page's findings and links so other rows reuse them.

        Both the requested and the final address are recorded, so a link
        that redirects to an already-opened page is recognized.

        Args:
            page: The opened page.
            owner: ``home``, ``site`` or ``page``.
            signals: What the page showed.
        """
        self._memory.remember((page.requested_url, page.final_url), owner, signals, page.links)

    async def _resolve_start(self, url: str) -> tuple[bool, str]:
        """Check whether a saved link is, or redirects to, a home page already read.

        Redirects are followed with a lightweight request first, so a link
        such as ``/start`` that lands on ``/`` never loads the home page a
        second time.

        Args:
            url: The saved link.

        Returns:
            ``(is_home, address_to_open)``: whether the site-wide check
            already read that page, and where the link really leads.
        """

        def is_home(address: str) -> bool:
            """Check the cache for a home page read by the site-wide check.

            Args:
                address: Address to look up.

            Returns:
                True when the site-wide check read it as the home page.
            """
            cached = self._cache.get(canonical(address))
            return cached is not None and cached[0] == HOME

        if is_home(url):
            return True, url
        if canonical(url) in self._cache or no_crawl_rule(url) or not await self._robots.allowed(url):
            return False, url
        target = await resolve_redirect(self._context.request, url, allow_get=False)
        if target and is_home(target):
            return True, url
        if target and same_site(host_of(target), host_of(url)) and canonical(target) != canonical(url):
            return False, target
        return False, url

    async def _reuse(self, url: str, frontier: Frontier, first: bool) -> bool:
        """Use an already-opened page instead of opening it again.

        Its findings are credited to this row (the report keeps them out of
        the site-wide column for this row), and its links are queued, and its
        link-in-bio and short links credited, as if it had been opened; all of
        this comes from memory, without new requests. The site's home page is never re-credited: its
        findings are the site-wide check.

        Args:
            url: Page about to be opened.
            frontier: This row's frontier.
            first: Whether this is the saved page itself.

        Returns:
            True when the page was handled from the cache.
        """
        cached = self._cache.get(canonical(url))
        if not cached:
            return False
        owner, signals, links = cached
        frontier.refund()
        if owner == HOME:
            return True
        self._add(signals)
        if first:
            self.result.pages_visited.append(url)
        page = PageResult(requested_url=url, final_url=url, status=200, title="", text="", links=links, html="")
        for link, priority in same_site_candidates(page, host_of(url)):
            frontier.add(link, priority)
        await self._follow_hubs(page, host_of(url))  # answered from memory
        await self._resolve_short_links(page, host_of(url), frontier)
        return True

    async def _crawl_page(self) -> None:
        """Crawl outward from one saved page, within the per-page budget.

        The saved page is opened first, then its most promising same-site
        links. No page is opened twice in a run: a page another row already
        read is reused from the cache (findings credited, links followed,
        no budget used). When the saved link is the site's home page, or
        redirects to it, the row is marked ``same-as-site`` and nothing is
        repeated: the site-wide check already covers it.
        """
        start = await self._saved_page_start()
        if start is None:
            return
        frontier = Frontier(limit=self._settings.max_pages)
        frontier.add(start, -1)
        first = True
        while (url := frontier.next()) is not None:
            if await self._reuse(url, frontier, first):
                first = False
                continue
            page = await self._open(url)
            if first:
                first = False
                if self._stops_at_saved_page(page, start):
                    return
            if page is not None and page.ok:
                await self._read_page(page, host_of(page.final_url), frontier, PAGE)

    async def _saved_page_start(self) -> str | None:
        """Decide whether a saved page needs its own crawl, and where it starts.

        Returns:
            The address to start from, or None when the site is known to be
            down or blocked, or the saved link is the site's home page.
        """
        known = self._memory.site_status.get(site_key(self.site.start_url))
        if known:
            self.result.status = known[0]
            self.result.note = f"Not checked: the whole site is {known[0]} ({known[1]}); see its site-wide row"
            return None
        is_home, start = await self._resolve_start(self.site.start_url)
        if is_home:
            self.result.status = "same-as-site"
            self.result.note = "This link is the site's home page (after redirects); see the site-wide finds"
            return None
        return start

    def _stops_at_saved_page(self, page: PageResult | None, start: str) -> bool:
        """Check the saved page itself; stop when it cannot be read or is the home page.

        Args:
            page: The loaded saved page, or None when robots.txt forbids it.
            start: The address it was opened at.

        Returns:
            True when the crawl of this row should stop.
        """
        if page is None:
            self.result.status = "robots"
            return True
        if not page.ok or is_bot_wall(page):
            self.result.status = "blocked" if page.ok else classify_failure(page)
            self.result.note = page.error or (f"HTTP {page.status}" if page.status else "Bot check page")
            return True
        landed = self._cache.get(canonical(page.final_url))
        if landed and landed[0] == HOME and canonical(page.final_url) != canonical(start):
            self.result.status = "same-as-site"
            self.result.note = "This link redirects to the site's home page; see the site-wide finds"
            return True
        return False

    # -- single items ----------------------------------------------------

    async def _crawl_items(self) -> None:
        """Read only the saved pages of a site where each page is one item."""
        pages = []
        for bookmark in self.site.bookmarks[:3]:
            cached = self._memory.page(bookmark.url)
            if cached:
                self._add(cached[1])
                pages.append(PageResult(requested_url=bookmark.url, final_url=bookmark.url, status=200))
                continue
            page = await self._open(bookmark.url)
            if page is None:
                continue
            pages.append(page)
            if page.ok and not is_bot_wall(page):
                found = detect.analyse_page(page.final_url, page.text, page.links, page.html, host_of(page.final_url))
                self._remember(page, OTHER, found)
                self._add(found)
        usable = [p for p in pages if p.ok and not is_bot_wall(p)]
        if not pages:
            self.result.status = "robots"
        elif not usable:
            first = pages[0]
            self.result.status = "blocked" if first.ok else classify_failure(first)
            self.result.note = first.error or (f"HTTP {first.status}" if first.status else "Bot check page")

    # -- 3D models ---------------------------------------------------------

    async def _crawl_model(self) -> None:
        """Read a saved 3D model, then its designer's profile once per run."""
        page = await self._html(self.site.start_url, "/@")
        if page is not None and page.ok and not detect.designer_profile(page.final_url, page.links):
            page = await self._open(self.site.start_url)  # profile link is added by JavaScript
        if page is None or not page.ok:
            self.result.status = "robots" if page is None else classify_failure(page)
            self.result.note = "" if page is None else (page.error or f"HTTP {page.status}")
            return
        self._add(detect.analyse_page(page.final_url, page.text, page.links, page.html, host_of(page.final_url)))
        designer = detect.designer_profile(page.final_url, page.links)
        if not designer:
            self.result.note = "Designer profile not found on model page"
            return
        self.result.note = f"Designer: {designer}"
        if f"designer:{site_key(designer)}" in self._seen:
            self.result.status = "duplicate"
            return
        await self._crawl_designer(designer)

    async def _crawl_designer(self, profile_url: str | None = None) -> None:
        """Read a 3D designer's profile for tips, memberships and own sites.

        Args:
            profile_url: Profile to read; defaults to the site's start URL.
        """
        url = profile_url or self.site.start_url
        self._seen.add(f"designer:{site_key(url)}")
        page = await self._open(url)
        if page is None or not page.ok:
            if profile_url is None:
                self.result.status = "robots" if page is None else classify_failure(page)
            return
        host = host_of(page.final_url)
        self._add(
            [
                Signal(
                    kind=KIND_DIGITAL,
                    label="3D designer profile",
                    page_url=page.final_url,
                    link=page.final_url,
                    method="model3d",
                )
            ]
        )
        self._add(detect.analyse_page(page.final_url, page.text, page.links, page.html, host))
        await self._follow_creator_links(external_links(page, host))

    # -- Wikipedia ---------------------------------------------------------

    async def _crawl_wikipedia(self) -> None:
        """Find the official website on a Wikipedia article and crawl it."""
        url = self.site.start_url
        fetched = await self._raw(url)
        self.result.pages_visited.append(url)
        if not fetched or fetched[0] != 200:
            self.result.status = "error"
            self.result.note = "Article could not be read"
            return
        official = detect.wikipedia_official_site(fetched[1])
        if not official:
            self.result.status = "no-site"
            self.result.note = "No official website on the article"
            return
        self.result.note = f"Official site: {official}"
        platform_signals = detect.signals_from_links(url, [(official, "Official website")], "wikipedia.org")
        if platform_signals:
            self._add(platform_signals)
            return
        key = f"site:{site_key(official)}"
        if key in self._seen:
            self.result.status = "duplicate"
            return
        self._seen.add(key)
        await self._crawl_web(official)

    # -- GitHub -------------------------------------------------------------

    async def _crawl_github(self) -> None:
        """Read FUNDING.yml files and the owner's Sponsors page."""
        owner = github_owner(self.site.start_url) or ""
        repos = {repo for b in self.site.bookmarks if (repo := github_repo(b.url))}
        candidates = [f"https://raw.githubusercontent.com/{r}/HEAD/.github/FUNDING.yml" for r in sorted(repos)[:5]]
        candidates.append(f"https://raw.githubusercontent.com/{owner}/.github/HEAD/FUNDING.yml")
        for url in candidates:
            fetched = await self._raw(url)
            if fetched and fetched[0] == 429:
                self.result.status = "rate-limited"
                self.result.note = "GitHub rate limit; run again later with --retry-failed"
                return
            if fetched and fetched[0] == 200:
                funding = detect.parse_funding_yml(fetched[1])
                self._add(detect.signals_from_funding(url, funding))
        sponsors = await self._raw(f"https://github.com/sponsors/{owner}")
        if sponsors and sponsors[0] == 200 and f"/sponsors/{owner}".lower() in sponsors[1].lower():
            self._add(
                detect.signals_from_links(
                    f"https://github.com/{owner}", [(f"https://github.com/sponsors/{owner}", "Sponsor")], "github.com"
                )
            )
        self.result.pages_visited.extend(candidates)


async def crawl_site(
    session: BrowserSession,
    robots: RobotsCache,
    settings: CrawlSettings,
    site: Site,
    seen: set[str],
    memory: RunMemory | None = None,
) -> SiteResult:
    """Crawl one site within the site time limit, never raising.

    Args:
        session: Browser session.
        robots: Shared robots.txt cache.
        settings: Crawl settings.
        site: Site to crawl.
        seen: Keys already crawled in this run (see ``SiteCrawler``).
        memory: What this run already did, shared by every row (``RunMemory``).

    Returns:
        The site's result; partial results are kept on timeout or error.
    """
    context = await session.acquire()
    memory = memory if memory is not None else RunMemory()
    crawler = SiteCrawler(CrawlShared(robots, settings, seen, memory), context, site)
    try:
        result = await asyncio.wait_for(crawler.run(), timeout=settings.site_timeout_s)
        if site.source == "web" and is_site_wide_failure(result):
            memory.site_status[site.key] = (result.status, result.note)
        return result
    except TimeoutError:
        crawler.result.status = "timeout"
        crawler.result.note = f"Stopped after {settings.site_timeout_s}s"
        return crawler.result
    except Exception as exc:  # keep the run alive whatever one site does
        LOG.exception("Crash while crawling %s", site.key)
        crawler.result.status = "error"
        crawler.result.note = str(exc)[:200]
        return crawler.result
    finally:
        await session.release(context)
