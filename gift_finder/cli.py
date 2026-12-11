"""Command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any

from . import __version__, netguard
from .browsers import BROWSER_NAMES
from .config import DEFAULT_EXCLUDED_FOLDERS, DEFAULT_SKIP_HOSTS, ROBOTS_AGENT, CrawlSettings, load_rules_file
from .memory import RunMemory
from .models import Bookmark, Site, SiteResult
from .owners import site_key
from .plan import CrawlPlan, build_plan, order_sites
from .rates import load_rates
from .report import write_reports
from .sources import collect
from .storage import RETRYABLE_STATUSES, PageStore, ResultStore
from .urls import host_of, registrable_domain, unwrap_archive

if TYPE_CHECKING:
    from .browser import BrowserSession

LOG = logging.getLogger("gift_finder")

EPILOG = """examples:
  gift-finder https://example.org https://another.example
  gift-finder bookmarks.txt                 one URL per line
  gift-finder Raindrop-export.csv           Raindrop: Settings > Backups > CSV
  gift-finder bookmarks.html                any browser's HTML export
  gift-finder --browser firefox --browser chrome
  RAINDROP_TOKEN=... gift-finder --raindrop --raindrop-collection Reading
  cat urls.txt | gift-finder -
"""
"""Examples shown at the end of ``gift-finder --help``."""


def _split(values: list[str] | None) -> list[str]:
    """Flatten repeatable, comma-separated option values.

    Args:
        values: Values as given (``["a,b", "c"]``).

    Returns:
        ``["a", "b", "c"]`` without blanks.
    """
    return [v.strip() for value in values or [] for v in value.split(",") if v.strip()]


def build_parser() -> argparse.ArgumentParser:
    """Define the command-line options.

    Returns:
        The parser.
    """
    p = argparse.ArgumentParser(
        prog="gift-finder",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Find gifts and ways to support the people and organizations you bookmark.",
    )
    p.add_argument(
        "inputs",
        nargs="*",
        metavar="INPUT",
        help="URLs, domains, bookmark files (Raindrop CSV, browser HTML/JSON, "
        "places.sqlite, Bookmarks.plist, URL list) or - for standard input",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    _add_source_options(p)
    _add_choice_options(p)
    _add_crawl_options(p)
    _add_output_options(p)
    return p


def _add_source_options(p: argparse.ArgumentParser) -> None:
    """Add options for reading bookmarks from a browser or from Raindrop.

    Args:
        p: The parser.
    """
    src = p.add_argument_group("other sources")
    src.add_argument(
        "--browser",
        action="append",
        choices=(*BROWSER_NAMES, "all"),
        help="read an installed browser's bookmarks (repeatable)",
    )
    src.add_argument(
        "--browser-file",
        type=Path,
        help="a browser bookmark file: Chromium 'Bookmarks', Firefox places.sqlite " "or Safari Bookmarks.plist",
    )
    src.add_argument(
        "--raindrop",
        action="store_true",
        help="read Raindrop.io through its API (token in RAINDROP_TOKEN or --raindrop-token)",
    )
    src.add_argument("--raindrop-token", default="", help="Raindrop API test token")
    src.add_argument(
        "--raindrop-collection", action="append", help="Raindrop collection name, path or id (repeatable; default all)"
    )


def _add_choice_options(p: argparse.ArgumentParser) -> None:
    """Add options for choosing which bookmarks to crawl.

    Args:
        p: The parser.
    """
    pick = p.add_argument_group("choosing bookmarks")
    pick.add_argument(
        "--exclude-folder",
        "--exclude-collection",
        action="append",
        dest="exclude",
        metavar="FOLDER",
        help="leave out a folder or Raindrop collection and everything under it "
        "(repeatable or comma-separated; 'A/B' for a path)",
    )
    pick.add_argument(
        "--only-folder",
        "--only-collection",
        action="append",
        dest="only",
        metavar="FOLDER",
        help="use only bookmarks in these folders or collections",
    )
    pick.add_argument("--skip-domains", action="append", help="hosts to leave out")
    pick.add_argument("--only-domains", action="append", help="crawl only these hosts")
    pick.add_argument("--limit", type=int, default=0, help="crawl at most this many sites")


def _add_crawl_options(p: argparse.ArgumentParser) -> None:
    """Add options for how much and how fast to crawl.

    Args:
        p: The parser.
    """
    crawl = p.add_argument_group("crawling")
    crawl.add_argument("--concurrency", type=int, default=4, help="sites at once (default 4)")
    crawl.add_argument("--per-domain", type=int, default=1, help="sites at once on one domain (default 1)")
    crawl.add_argument(
        "--max-pages", type=int, default=5, help="pages opened per saved link, starting from it (default 5)"
    )
    crawl.add_argument(
        "--quick", action="store_true", help="2 pages per saved link, no sitemaps or path probing (much faster)"
    )
    crawl.add_argument("--per-site", action="store_true", help="one row per website instead of one per saved page")
    crawl.add_argument("--page-timeout", type=int, default=25, help="seconds per page")
    crawl.add_argument("--site-timeout", type=int, default=150, help="seconds per site")
    crawl.add_argument("--delay", type=float, default=1.0, help="seconds between pages on one site")
    crawl.add_argument("--retries", type=int, default=1)
    crawl.add_argument("--user-agent", default="", help="full user-agent string to send")
    crawl.add_argument(
        "--rules",
        type=Path,
        action="append",
        default=[],
        metavar="FILE",
        help="a TOML file of your own rules, in the format of gift_finder/rules/*.toml (repeatable)",
    )
    for flag, text in (
        ("--no-github", "skip GitHub sponsor checks"),
        ("--no-youtube-videos", "do not resolve single videos to their channel"),
        ("--no-3d", "skip saved 3D models and designers"),
        ("--no-wikipedia", "do not follow Wikipedia articles to the official site"),
        ("--no-short-links", "do not resolve bit.ly-style links"),
        ("--no-sitemap", "do not read sitemaps"),
        ("--no-probe", "do not try /shop, /donate and similar paths"),
        ("--no-link-hubs", "do not open link-in-bio pages"),
        ("--no-shopify", "do not read Shopify product lists"),
        ("--headful", "show the browser"),
    ):
        crawl.add_argument(flag, action="store_true", help=text)


def _add_output_options(p: argparse.ArgumentParser) -> None:
    """Add options for where results go and how to open them.

    Args:
        p: The parser.
    """
    out = p.add_argument_group("output")
    out.add_argument("--out", type=Path, default=Path("gift_finds"), help="output folder")
    out.add_argument("--retry-failed", action="store_true", help="crawl error/timeout/blocked sites again")
    out.add_argument("--report-only", action="store_true", help="rebuild the database from saved results")
    out.add_argument(
        "--currency",
        default="USD",
        type=str.upper,
        help="show prices in this currency, converted at European Central Bank rates (default USD; "
        "report.html can switch)",
    )
    out.add_argument(
        "--offline-rates",
        action="store_true",
        help="use the exchange rates bundled with gift-finder instead of downloading today's",
    )
    out.add_argument(
        "--browse", action="store_true", help="open the results in Datasette when done (pip install datasette)"
    )
    out.add_argument("--verbose", action="store_true")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line options.

    Args:
        argv: Arguments; defaults to ``sys.argv[1:]``.

    Returns:
        Parsed options, with list options flattened.
    """
    args = build_parser().parse_args(argv)
    args.exclude = _split(args.exclude) if args.exclude is not None else list(DEFAULT_EXCLUDED_FOLDERS)
    args.only = _split(args.only)
    args.skip_domains = [d.lower() for d in _split(args.skip_domains)]
    args.only_domains = [d.lower() for d in _split(args.only_domains)]
    args.raindrop_collection = _split(args.raindrop_collection)
    args.raindrop_token = args.raindrop_token or (os.environ.get("RAINDROP_TOKEN", "") if args.raindrop else "")
    return args


def settings_from_args(args: argparse.Namespace) -> CrawlSettings:
    """Translate options into crawl settings.

    Args:
        args: Parsed options.

    Returns:
        Crawl settings.
    """
    return CrawlSettings(
        concurrency=max(1, args.concurrency),
        max_pages=2 if args.quick else max(1, args.max_pages),
        page_timeout_s=args.page_timeout,
        site_timeout_s=args.site_timeout,
        delay_s=max(0.0, args.delay),
        retries=max(0, args.retries),
        probe_paths=not (args.no_probe or args.quick),
        use_sitemap=not (args.no_sitemap or args.quick),
        follow_link_hubs=not args.no_link_hubs,
        check_shopify=not args.no_shopify,
        youtube_videos=not args.no_youtube_videos,
        include_github=not args.no_github,
        headful=args.headful,
        models_3d=not args.no_3d,
        wikipedia=not args.no_wikipedia,
        resolve_short_links=not args.no_short_links,
        user_agent=args.user_agent,
        per_domain=max(1, args.per_domain),
        per_page=not args.per_site,
        skip_hosts=frozenset(DEFAULT_SKIP_HOSTS | set(args.skip_domains)),
    )


def setup_logging(out_dir: Path, verbose: bool) -> None:
    """Log to the console and to ``run.log`` in the output folder.

    Args:
        out_dir: Output folder.
        verbose: Show debug messages on the console.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(out_dir / "run.log", encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    file_handler.setLevel(logging.DEBUG)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(message)s"))
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.handlers[:] = [file_handler, console]
    logging.getLogger("asyncio").setLevel(logging.WARNING)


def done_keys(store: ResultStore, args: argparse.Namespace) -> set:
    """Return the rows an earlier run finished that this run leaves alone.

    Args:
        store: Saved results.
        args: Parsed options (``--retry-failed`` makes failed rows count as not done).

    Returns:
        Row keys.
    """
    return store.done_keys(RETRYABLE_STATUSES if args.retry_failed else ())


def report_resume(plan: CrawlPlan, store: ResultStore, args: argparse.Namespace) -> None:
    """Say how many rows an earlier run already crawled, and how to redo them.

    Args:
        plan: The crawl plan.
        store: Saved results.
        args: Parsed options.
    """
    done = done_keys(store, args) & plan.sites.keys()
    if not done:
        return
    saved = store.all()
    failed = sum(1 for key in done if saved[key].status in RETRYABLE_STATUSES)
    LOG.info(
        "Skipping %d %s already crawled in an earlier run (saved in %s). "
        "To crawl everything again, use a new --out folder.",
        len(done),
        "row" if len(done) == 1 else "rows",
        store.path,
    )
    if failed:
        LOG.info(
            "%d of them failed (error, timeout, blocked, or rate-limited); add --retry-failed to try them again.",
            failed,
        )


def select_sites(plan: CrawlPlan, store: ResultStore, args: argparse.Namespace) -> list[Site]:
    """Choose which planned sites still need crawling.

    Args:
        plan: The crawl plan.
        store: Saved results.
        args: Parsed options.

    Returns:
        Sites to crawl, in crawl order.
    """
    done = done_keys(store, args)
    todo = [s for s in plan.sites.values() if s.key not in done]
    if args.only_domains:
        todo = [s for s in todo if any(d in s.key for d in args.only_domains)]
    todo = order_sites(todo)
    return todo[: args.limit] if args.limit else todo


SECONDS_PER_SITE = {
    "web": 30.0,
    "page": 25.0,
    "item": 8.0,
    "wikipedia": 3.0,
    "designer": 8.0,
    "github": 4.0,
    "youtube": 3.0,
    "model3d": 6.0,
    "youtube-video": 3.0,
}
"""Rough seconds per row by source at default settings, for the time estimate."""


def estimate_hours(todo: list[Site], settings: CrawlSettings) -> float:
    """Estimate how long a crawl will take.

    The run can be no faster than the busiest domain allows (one site at a
    time per domain by default) and no faster than all work spread over
    every worker.

    Args:
        todo: Sites to crawl.
        settings: Crawl settings.

    Returns:
        Estimated hours.
    """
    scale = settings.max_pages / 5
    per_domain: dict[str, float] = defaultdict(float)
    total = 0.0
    for site in todo:
        cost = SECONDS_PER_SITE.get(site.source, 20.0) * (scale if site.source in ("web", "page") else 1.0)
        per_domain[domain_of(site)] += cost
        total += cost
    busiest = max(per_domain.values(), default=0.0) / settings.per_domain
    return max(total / settings.concurrency, busiest) / 3600


def format_duration(seconds: float) -> str:
    """Write a time span the way people say it: "45 min", "1 hr, 5 min", "2 days, 3 hr, 12 min".

    Units that are zero are left out, so an hour on the dot is "1 hr".

    Args:
        seconds: The time span.

    Returns:
        The span in days, hours, and minutes, rounded to the minute.
    """
    days, minutes = divmod(round(seconds / 60), 24 * 60)
    hours, minutes = divmod(minutes, 60)
    parts = [f"{days} day{'s' * (days != 1)}"] if days else []
    parts += [f"{n} {unit}" for n, unit in ((hours, "hr"), (minutes, "min")) if n]
    return ", ".join(parts) or "0 min"


class Progress:
    """Print one line per finished site with a running estimate."""

    def __init__(self, total: int) -> None:
        """Start the clock.

        Args:
            total: Sites to crawl.
        """
        self.total = total
        self.done = 0
        self.started = time.monotonic()

    def tick(self, result: SiteResult) -> None:
        """Report a finished site.

        Args:
            result: The site's result.
        """
        self.done += 1
        elapsed = time.monotonic() - self.started
        eta = elapsed / self.done * (self.total - self.done)
        finds = sum(1 for s in result.signals if s.method != "status")
        LOG.info(
            "[%d/%d] %-45s %-11s %2d finds  (elapsed %s, ~%s left)",
            self.done,
            self.total,
            result.key[:45],
            result.status,
            finds,
            format_duration(elapsed),
            format_duration(eta),
        )


def initial_seen(plan: CrawlPlan) -> set:
    """Mark every planned website as taken, so it is not crawled twice.

    A Wikipedia article or a YouTube channel pointing at a site that is
    already in the plan then defers to that site's own row.

    Args:
        plan: The crawl plan.

    Returns:
        A set of ``site:<key>`` strings.
    """
    return {f"site:{key}" for key, site in plan.sites.items() if site.source == "web"}


def memory_from_saved(store: ResultStore) -> RunMemory:
    """Restore what an earlier run learned that later rows rely on.

    After a restart, a saved link that is (or redirects to) a home page
    already covered is still recognized, and the other rows of a site found
    dead or blocked are not tried again.

    Args:
        store: Saved results.

    Returns:
        Run memory with those home pages and site states.
    """
    from .crawler import is_site_wide_failure
    from .memory import HOME

    memory = RunMemory()
    for result in store.all().values():
        if result.source != "web":
            continue
        if result.pages_visited:
            memory.remember(result.pages_visited[:1], HOME, [], [])
        if is_site_wide_failure(result):
            memory.site_status[result.key] = (result.status, result.note)
    return memory


PAGES_FILE = "pages.jsonl"
"""Pages read by finished rows, next to results.jsonl, reused when a run continues."""

_SAVED_HANDLERS: dict[str, Callable[[int, FrameType | None], Any] | int | signal.Handlers | None] = {}
"""The Ctrl+C handler in place before the crawl, restored afterwards."""


def install_stop_handler(loop: asyncio.AbstractEventLoop, settings: CrawlSettings) -> asyncio.Event:
    """Make Ctrl+C stop the crawl cleanly instead of killing the browser mid-page.

    The first Ctrl+C lets the sites in progress finish and be saved (at most
    the per-site time limit); a second Ctrl+C cancels them at once. Either
    way the browser is closed properly and the reports are written. Works on
    Windows, macOS and Linux.

    Args:
        loop: The running event loop.
        settings: Crawl settings (for the time limit in the message).

    Returns:
        An event that is set once a stop was asked.
    """
    stopping = asyncio.Event()
    tasks = asyncio.all_tasks(loop)

    def on_sigint(signum: int, frame: FrameType | None) -> None:
        """Handle Ctrl+C from the operating system.

        Args:
            signum: The signal number.
            frame: The interrupted stack frame.
        """
        if not stopping.is_set():
            loop.call_soon_threadsafe(stopping.set)
            print(
                f"\nStopping: finishing the sites in progress (up to {settings.site_timeout_s} s). "
                "Press Ctrl+C again to stop now.",
                flush=True,
            )
        else:
            for task in tasks:
                loop.call_soon_threadsafe(task.cancel)

    loop.set_exception_handler(_quiet_shutdown_errors)
    _SAVED_HANDLERS["sigint"] = signal.signal(signal.SIGINT, on_sigint)
    return stopping


def restore_stop_handler() -> None:
    """Give Ctrl+C its normal behavior back."""
    previous = _SAVED_HANDLERS.pop("sigint", None)
    if previous is not None:
        signal.signal(signal.SIGINT, previous)


def _quiet_shutdown_errors(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    """Hide the browser driver's "connection closed" noise during shutdown.

    Args:
        loop: Event loop.
        context: asyncio error context.
    """
    message = str(context.get("exception") or context.get("message") or "")
    if "Connection closed" in message or "has been closed" in message:
        LOG.debug("Ignored during shutdown: %s", message)
        return
    loop.default_exception_handler(context)


def site_wide_events(todo: list[Site]) -> dict[str, asyncio.Event]:
    """Create one "finished" signal per site-wide row about to be crawled.

    Saved-page rows wait for their site's site-wide row, so the home page
    and shop pages are read once and reused rather than read twice at the
    same time. Rows whose site-wide check is not in this run do not wait.

    Args:
        todo: Rows to crawl, site-wide rows before their pages.

    Returns:
        Events keyed by site key.
    """
    return {site.key: asyncio.Event() for site in todo if site.source == "web"}


def domain_of(site: Site) -> str:
    """Return the domain used to limit crawls running at once.

    Args:
        site: A planned site.

    Returns:
        Its registrable domain.
    """
    return registrable_domain(host_of(site.start_url))


class CrawlRun:
    """What the workers of one crawl share: the queue, limits, caches and progress.

    Attributes:
        store: Where results go.
        pages: Where the pages of finished rows go, for later runs.
        settings: Crawl settings.
        seen: Keys already crawled or planned.
        session: The browser session.
        robots: robots.txt cache.
        memory: Pages, short links and site statuses already known.
        progress: Progress shown on the console.
        queue: Sites still to crawl.
        site_wide_done: One "finished" event per site-wide row in this run.
        domain_limits: Sites allowed at once per registrable domain.
        stopping: Set once Ctrl+C was pressed.
    """

    def __init__(
        self, todo: list[Site], store: ResultStore, settings: CrawlSettings, seen: set, session: BrowserSession
    ) -> None:
        """Prepare the shared state.

        Args:
            todo: Sites to crawl, ideally ordered by ``order_sites``.
            store: Where results go.
            settings: Crawl settings.
            seen: Keys already crawled or planned, shared by all workers.
            session: A started browser session.
        """
        from .browser import fetch_raw
        from .robots import RobotsCache

        self.store, self.settings, self.seen, self.session = store, settings, seen, session
        self.robots = RobotsCache(lambda url: _robots_fetch(session, fetch_raw, url), ROBOTS_AGENT)
        self.pages = PageStore(store.path.with_name(PAGES_FILE))
        self.memory = memory_from_saved(store)
        reused = self.pages.load_into(self.memory, (site.key for site in todo))
        if reused:
            LOG.info("Reusing %d pages read in earlier runs (%s).", reused, PAGES_FILE)
        self.progress = Progress(len(todo))
        self.queue: asyncio.Queue[Site] = asyncio.Queue()
        for site in todo:
            self.queue.put_nowait(site)
        self.site_wide_done = site_wide_events(todo)
        self.domain_limits: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(settings.per_domain))
        self.stopping = asyncio.Event()

    async def worker(self) -> None:
        """Take sites off the queue until it is empty or a stop is asked."""
        while not self.queue.empty() and not self.stopping.is_set():
            await self._crawl_one(self.queue.get_nowait())

    async def _wait_for_site_wide(self, site: Site) -> None:
        """Let a saved page wait for its site's site-wide row, so shared pages are read once.

        Args:
            site: The row about to be crawled.
        """
        key = site_key(site.start_url)
        if site.source != "page" or key not in self.site_wide_done:
            return
        try:
            await asyncio.wait_for(self.site_wide_done[key].wait(), timeout=self.settings.site_timeout_s * 2)
        except TimeoutError:
            LOG.debug("Site-wide row for %s not finished; crawling %s anyway", key, site.key)

    async def _crawl_one(self, site: Site) -> None:
        """Crawl one row and save its result.

        Args:
            site: The row to crawl.
        """
        from .crawler import crawl_site, reusable_links

        await self._wait_for_site_wide(site)
        try:
            async with self.domain_limits[domain_of(site)]:
                result = await crawl_site(self.session, self.robots, self.settings, site, self.seen, self.memory)
        finally:
            if site.source == "web" and site.key in self.site_wide_done:
                self.site_wide_done[site.key].set()
        self.store.save(result)
        self.pages.save_row(result, self.memory, reusable_links)
        self.progress.tick(result)


async def run_crawl(todo: list[Site], store: ResultStore, settings: CrawlSettings, seen: set) -> None:
    """Crawl sites concurrently, saving each result as soon as it is ready.

    At most ``settings.concurrency`` sites run at once, and at most
    ``settings.per_domain`` of them on any one domain.

    Args:
        todo: Sites to crawl, ideally ordered by ``order_sites``.
        store: Where results go.
        settings: Crawl settings.
        seen: Keys already crawled or planned, shared by all workers.

    Raises:
        KeyboardInterrupt: When Ctrl+C stopped the crawl, after results are saved.
    """
    from playwright.async_api import async_playwright

    from .browser import BrowserSession

    async with async_playwright() as playwright:
        session = BrowserSession(playwright, settings)
        await session.start()
        run = CrawlRun(todo, store, settings, seen, session)
        run.stopping = install_stop_handler(asyncio.get_running_loop(), settings)
        try:
            await asyncio.gather(*(run.worker() for _ in range(settings.concurrency)))
        except asyncio.CancelledError:
            LOG.info("Stopped immediately; sites in progress will be redone next time.")
        finally:
            restore_stop_handler()
            await session.close()
        if run.stopping.is_set():
            raise KeyboardInterrupt


async def _robots_fetch(
    session: BrowserSession, fetch_raw: Callable[..., Awaitable[tuple | None]], url: str
) -> tuple | None:
    """Fetch robots.txt through the current browser context.

    Args:
        session: Browser session.
        fetch_raw: The raw-download coroutine.
        url: robots.txt address.

    Returns:
        ``(status, body)`` or None.
    """
    fetched = await fetch_raw(session.request, url, timeout_s=10)
    return (fetched[0], fetched[1]) if fetched else None


def merged_results(plan: CrawlPlan, store: ResultStore) -> dict[str, SiteResult]:
    """Combine crawl results with rows known without crawling.

    Args:
        plan: The crawl plan.
        store: Saved results.

    Returns:
        Results keyed by site key.
    """
    results = dict(plan.direct)
    results.update({k: r for k, r in store.all().items() if k in plan.sites})
    return results


def read_inputs(args: argparse.Namespace) -> list[Bookmark]:
    """Read the user's rules files, then the bookmarks.

    Args:
        args: Parsed options.

    Returns:
        The bookmarks.
    """
    for path in args.rules:
        load_rules_file(path)
    return collect(args.inputs, _split(args.browser), args.browser_file, args.raindrop_token, args.raindrop_collection)


def crawl_planned(
    plan: CrawlPlan, store: ResultStore, settings: CrawlSettings, args: argparse.Namespace, bookmark_count: int
) -> bool:
    """Crawl the rows still to do, telling the user roughly how long it will take.

    Args:
        plan: The crawl plan.
        store: Saved results.
        settings: Crawl settings.
        args: Parsed options.
        bookmark_count: Number of bookmarks read.

    Returns:
        False when Playwright is not installed.
    """
    todo = select_sites(plan, store, args)
    LOG.info(
        "%d bookmarks · %d sites planned · %d to crawl now · %d rows known without crawling",
        bookmark_count,
        len(plan.sites),
        len(todo),
        len(plan.direct),
    )
    report_resume(plan, store, args)
    hours = estimate_hours(todo, settings)
    LOG.info(
        "Rough time needed: %s. Progress is saved, so you can stop with Ctrl+C "
        "and run the same command later to continue.%s",
        format_duration(hours * 3600),
        " To go faster: --quick, --only-folder, --limit or --concurrency." if hours > 2 else "",
    )
    try:
        asyncio.run(run_crawl(todo, store, settings, initial_seen(plan)))
    except KeyboardInterrupt:
        LOG.info("Stopped. Run the same command again to continue.")
    except ImportError:
        LOG.error(
            "Playwright is missing. Run: python3 -m pip install playwright " "&& python3 -m playwright install chromium"
        )
        return False
    return True


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool.

    Args:
        argv: Arguments; defaults to ``sys.argv[1:]``.

    Returns:
        Process exit code.
    """
    args = parse_args(argv)
    setup_logging(args.out, args.verbose)
    if args.raindrop and not args.raindrop_token:
        LOG.error(
            "--raindrop needs a token: set RAINDROP_TOKEN or pass --raindrop-token "
            "(create one at https://app.raindrop.io/settings/integrations)"
        )
        return 2
    try:
        bookmarks = read_inputs(args)
    except (OSError, ValueError, KeyError) as exc:
        LOG.error("%s", exc)
        return 2
    settings = settings_from_args(args)
    netguard.allow_hosts(host_of(unwrap_archive(b.url)) for b in bookmarks)  # an intranet bookmark may be opened
    plan = build_plan(bookmarks, args.exclude, settings, args.only)
    store = ResultStore(args.out / "results.jsonl")
    if not args.report_only and not crawl_planned(plan, store, settings, args, len(bookmarks)):
        return 2
    rates = load_rates(offline=args.offline_rates)
    if args.currency not in rates.per_eur:
        LOG.error("No exchange rate for %s. Choose one of: %s", args.currency, ", ".join(rates.per_eur))
        return 2
    LOG.info("Prices in %s at %s (%s).", args.currency, rates.source, rates.date)
    paths = write_reports(
        args.out, merged_results(plan, store), {**plan.sites, **plan.direct_sites}, rates, args.currency
    )
    command = ["datasette", str(paths["database"]), "--metadata", str(paths["metadata"])]
    LOG.info(
        "Results: open %s in a web browser, or for SQL, facets and CSV export run:  %s",
        paths["report"],
        " ".join(command),
    )
    return open_in_datasette(command) if args.browse else 0


def open_in_datasette(command: list[str]) -> int:
    """Start Datasette on the results and open it in the web browser.

    Args:
        command: The datasette command line, without ``--open``.

    Returns:
        Datasette's exit code, or 2 when it is not installed.
    """
    import shutil
    import subprocess

    if not shutil.which("datasette"):
        LOG.error("Datasette is not installed. Run: python3 -m pip install datasette")
        return 2
    LOG.info("Starting Datasette; press Ctrl+C to stop it.")
    try:
        return subprocess.call([*command, "--open"])
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
