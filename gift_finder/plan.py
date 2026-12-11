"""Group bookmarks into sites to crawl."""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from .config import ITEM_HOSTS, KIND_SHOP, MODEL3D_HOSTS, MULTI_TENANT_HOSTS, YOUTUBE_HOSTS, CrawlSettings, NoCrawlRule
from .detect import is_designer_profile, signal_for_bookmark
from .inputs import is_excluded
from .models import Bookmark, Signal, Site, SiteResult
from .owners import has_owner, learn_owners, site_key, site_root
from .urls import (
    canonical,
    github_owner,
    github_repo,
    host_matches,
    host_of,
    is_wikipedia_article,
    is_youtube_video,
    no_crawl_rule,
    path_segments,
    registrable_domain,
    unwrap_archive,
    unwrap_redirect,
    youtube_channel_url,
)

LOG = logging.getLogger(__name__)


@dataclass
class CrawlPlan:
    """What to crawl and what is already known without crawling.

    Attributes:
        sites: Sites to visit, keyed by site key.
        direct: Results for bookmarks that are themselves support pages.
        direct_sites: The bookmarks behind each direct result.
        skipped: Count of bookmarks skipped, by reason.
    """

    sites: OrderedDict[str, Site] = field(default_factory=OrderedDict)
    direct: dict[str, SiteResult] = field(default_factory=dict)
    direct_sites: dict[str, Site] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, reason: str, bookmark: Bookmark | None = None) -> None:
        """Count a skipped bookmark and, when given, list it in the reports.

        Args:
            reason: Why it was skipped.
            bookmark: The bookmark; it gets a ``skipped`` row so nothing
                disappears without an explanation. Leave out for bookmarks
                the user excluded on purpose.
        """
        self.skipped[reason] = self.skipped.get(reason, 0) + 1
        if bookmark is not None:
            key = f"skipped:{bookmark.url}"
            self.direct[key] = SiteResult(key=key, source="bookmark", status="skipped", note=reason)
            self.direct_sites[key] = Site(key=key, start_url=bookmark.url, bookmarks=[bookmark], source="bookmark")


def _add(plan: CrawlPlan, key: str, start_url: str, bookmark: Bookmark, source: str) -> None:
    """Attach a bookmark to a site in the plan, creating the site if new.

    Args:
        plan: Plan being built.
        key: Site key.
        start_url: First page to open if the site is new.
        bookmark: Bookmark to attach.
        source: Site source label.
    """
    site = plan.sites.get(key)
    if site is None:
        site = Site(key=key, start_url=start_url, source=source)
        plan.sites[key] = site
    site.bookmarks.append(bookmark)


def _add_direct(plan: CrawlPlan, bookmark: Bookmark) -> bool:
    """Record a bookmark that is itself a support page.

    Args:
        plan: Plan being built.
        bookmark: Bookmark to test.

    Returns:
        True when the bookmark was recorded.
    """
    signal = signal_for_bookmark(bookmark.url)
    if not signal:
        return False
    key = f"saved:{site_key(bookmark.url)}"
    result = plan.direct.setdefault(key, SiteResult(key=key, source="bookmark"))
    result.signals.append(signal)
    result.pages_visited.append(bookmark.url)
    site = plan.direct_sites.setdefault(key, Site(key=key, start_url=bookmark.url, source="bookmark"))
    site.bookmarks.append(bookmark)
    return True


AMAZON_PRODUCT = re.compile(r"/(?:dp|gp/product|gp/aw/d)/[A-Z0-9]{10}", re.IGNORECASE)
"""The product part of an Amazon address (``/dp/B0...``)."""


def _no_crawl_signal(bookmark: Bookmark) -> Signal | None:
    """Describe a saved link on a site that may not be crawled, from its URL.

    Args:
        bookmark: The saved link.

    Returns:
        A signal for an Amazon product or a known platform page, or None.
    """
    if "amazon" in host_of(bookmark.url) and AMAZON_PRODUCT.search(bookmark.url):
        return Signal(
            kind=KIND_SHOP,
            label=f"Amazon product: {bookmark.title or 'saved item'}"[:120],
            page_url=bookmark.url,
            link=bookmark.url,
            giftable=True,
            method="bookmark",
            snippet="Saved product page; Amazon offers gift options at checkout",
        )
    return signal_for_bookmark(bookmark.url)


def _add_no_crawl(plan: CrawlPlan, bookmark: Bookmark, rule: NoCrawlRule) -> None:
    """Report a saved link whose site's terms forbid automated access.

    The link is listed with whatever its URL reveals; it is never requested.

    Args:
        plan: Plan being built.
        bookmark: The saved link.
        rule: The terms that apply.
    """
    key = f"saved:{site_key(bookmark.url)}"
    result = plan.direct.setdefault(
        key,
        SiteResult(
            key=key,
            source="bookmark",
            status="not-crawled",
            note=f"Not crawled: {rule.owner} terms forbid automated access ({rule.terms_url})",
        ),
    )
    signal = _no_crawl_signal(bookmark)
    if signal:
        result.signals.append(signal)
    site = plan.direct_sites.setdefault(key, Site(key=key, start_url=bookmark.url, source="bookmark"))
    site.bookmarks.append(bookmark)


def _route_youtube(plan: CrawlPlan, bookmark: Bookmark, settings: CrawlSettings) -> None:
    """Place a YouTube bookmark as a channel or a video to resolve.

    Args:
        plan: Plan being built.
        bookmark: A YouTube bookmark.
        settings: Crawl settings.
    """
    channel = youtube_channel_url(bookmark.url)
    if channel:
        _add(plan, f"youtube:{channel.rsplit('/', 1)[-1].lower()}", channel, bookmark, "youtube")
    elif is_youtube_video(bookmark.url) and settings.youtube_videos:
        _add(plan, f"youtube-video:{bookmark.url}", bookmark.url, bookmark, "youtube-video")
    else:
        plan.skip("YouTube page that is not a channel or video", bookmark)


def _route_github(plan: CrawlPlan, bookmark: Bookmark, settings: CrawlSettings) -> None:
    """Place a GitHub bookmark under its owner, or skip it.

    Args:
        plan: Plan being built.
        bookmark: A GitHub bookmark.
        settings: Crawl settings.
    """
    owner = github_owner(bookmark.url)
    if not settings.include_github or not owner:
        plan.skip("GitHub turned off (--no-github)" if owner else "GitHub page without an owner", bookmark)
        return
    start = f"https://github.com/{github_repo(bookmark.url) or owner}"
    _add(plan, f"github:{owner.lower()}", start, bookmark, "github")


def _route_model3d(plan: CrawlPlan, bookmark: Bookmark, settings: CrawlSettings) -> None:
    """Place a saved 3D model or designer profile, or skip it.

    Models are resolved to their designer while crawling, so several models
    by one designer are only checked once.

    Args:
        plan: Plan being built.
        bookmark: A bookmark on a 3D-model site.
        settings: Crawl settings.
    """
    if not path_segments(bookmark.url):
        plan.skip("Home page of a 3D-model site (no designer to check)", bookmark)
        return
    if not settings.models_3d:
        plan.skip("3D model sites turned off (--no-3d)", bookmark)
        return
    source = "designer" if is_designer_profile(bookmark.url) else "model3d"
    _add(plan, f"{source}:{site_key(bookmark.url)}", bookmark.url, bookmark, source)


def _route_wikipedia(plan: CrawlPlan, bookmark: Bookmark, settings: CrawlSettings) -> None:
    """Place a Wikipedia article so its official website gets crawled.

    Args:
        plan: Plan being built.
        bookmark: A Wikipedia article bookmark.
        settings: Crawl settings.
    """
    if not settings.wikipedia:
        plan.skip("Wikipedia turned off (--no-wikipedia)", bookmark)
        return
    title = path_segments(bookmark.url)[1]
    _add(plan, f"wikipedia:{title.lower()}", bookmark.url, bookmark, "wikipedia")


def _route_special(
    plan: CrawlPlan,
    bookmark: Bookmark,
    settings: CrawlSettings,
    excluded_folders: Sequence[str],
    only_folders: Sequence[str],
) -> bool:
    """Handle bookmarks that are excluded, need a detour, or need no crawl.

    Args:
        plan: Plan being built.
        bookmark: The bookmark, with archive wrappers removed.
        settings: Crawl settings.
        excluded_folders: Folders to leave out.
        only_folders: When given, only bookmarks in these folders are used.

    Returns:
        True when the bookmark was handled here.
    """
    host = host_of(bookmark.url)
    rule = no_crawl_rule(bookmark.url)
    if is_excluded(bookmark, excluded_folders, only_folders):
        plan.skip("Excluded folder")
    elif host_matches(host, MODEL3D_HOSTS):
        _route_model3d(plan, bookmark, settings)
    elif is_wikipedia_article(bookmark.url):
        _route_wikipedia(plan, bookmark, settings)
    elif rule:
        _add_no_crawl(plan, bookmark, rule)
    else:
        return _add_direct(plan, bookmark)
    return True


def _route_web(plan: CrawlPlan, bookmark: Bookmark, settings: CrawlSettings) -> None:
    """Plan a bookmark that is crawled: a video, a repository, an item, a page or a site.

    Args:
        plan: Plan being built.
        bookmark: The bookmark.
        settings: Crawl settings.
    """
    host = host_of(bookmark.url)
    if host in YOUTUBE_HOSTS:
        _route_youtube(plan, bookmark, settings)
    elif host == "github.com":
        _route_github(plan, bookmark, settings)
    elif host_matches(host, settings.skip_hosts):
        plan.skip("Skipped host", bookmark)
    elif host in ITEM_HOSTS or (host in MULTI_TENANT_HOSTS and not has_owner(bookmark.url)):
        # A lone link on a shared host is one item: the rest of the host is other people's.
        _add(plan, site_key(bookmark.url), bookmark.url, bookmark, "item")
    elif settings.per_page and not is_home_page(bookmark.url):
        _add_saved_page(plan, bookmark)
    else:
        _add(plan, site_key(bookmark.url), site_root(bookmark.url), bookmark, "web")


def build_plan(
    bookmarks: Sequence[Bookmark],
    excluded_folders: Sequence[str],
    settings: CrawlSettings,
    only_folders: Sequence[str] = (),
) -> CrawlPlan:
    """Group bookmarks into sites and set aside what needs no crawling.

    Args:
        bookmarks: Every bookmark read from the export.
        excluded_folders: Folders (or Raindrop collections) to leave out.
        settings: Crawl settings.
        only_folders: When given, only bookmarks in these folders are used.

    Returns:
        The crawl plan.
    """
    plan = CrawlPlan()
    unwrapped = [replace(saved, url=_unwrapped(saved.url)) for saved in bookmarks]
    learn_owners(b.url for b in unwrapped)
    for bookmark in unwrapped:
        if not _route_special(plan, bookmark, settings, excluded_folders, only_folders):
            _route_web(plan, bookmark, settings)
    LOG.info(
        "Planned %d sites, %d rows known without crawling, skipped %s", len(plan.sites), len(plan.direct), plan.skipped
    )
    return plan


def _unwrapped(url: str) -> str:
    """Undo an archive copy, and on a shared host a redirect or embed wrapper.

    ``vimeo.com/api/oembed.xml?url=https://vimeo.com/1`` is the video
    itself. Only shared hosts are unwrapped, because on other sites
    ``?redirect=`` and ``?to=`` often belong to the page.

    Args:
        url: A saved link.

    Returns:
        The page it stands for.
    """
    url = unwrap_archive(url)
    if host_of(url) in MULTI_TENANT_HOSTS:
        return unwrap_redirect(url)
    return url


def page_key(url: str) -> str:
    """Return the row key for one saved page.

    Args:
        url: The saved page.

    Returns:
        ``page:`` plus the address without scheme, ``www.`` or tracking parameters.
    """
    return "page:" + canonical(url)


def is_home_page(url: str) -> bool:
    """Check whether a saved link is a site's home page.

    Tracking parameters, fragments, ``www.``, the scheme and index files
    (``/index.html``) are ignored, so all of these are the home page:
    ``https://a.org/``, ``http://www.a.org/index.php``,
    ``https://a.org/?utm_source=x#top``.

    Args:
        url: The saved link.

    Returns:
        True for the home page.
    """
    return "/" not in canonical(url) and "?" not in canonical(url)


def _add_saved_page(plan: CrawlPlan, bookmark: Bookmark) -> None:
    """Give a saved page its own row, plus one shared site-wide row for its site.

    The site-wide row (home page, sitemap, likely pages, shop) is planned
    once per site, without bookmarks unless the home page itself was saved.

    Args:
        plan: Plan being built.
        bookmark: A saved page that is not a home page.
    """
    group = site_key(bookmark.url)
    if group not in plan.sites:
        plan.sites[group] = Site(key=group, start_url=site_root(bookmark.url), source="web")
    _add(plan, page_key(bookmark.url), bookmark.url, bookmark, "page")


def interleave_by_domain(sites: list[Site]) -> list[Site]:
    """Reorder sites so neighbours are on different domains when possible.

    Sites keep their relative order within a domain; domains take turns in
    order of first appearance. With one crawl per domain at a time, this
    keeps every worker busy instead of queueing behind one busy domain.

    Args:
        sites: Sites to reorder.

    Returns:
        A new list.
    """
    groups: OrderedDict[str, list[Site]] = OrderedDict()
    for site in sites:
        groups.setdefault(registrable_domain(host_of(site.start_url)), []).append(site)
    out: list[Site] = []
    while groups:
        for domain in list(groups):
            out.append(groups[domain].pop(0))
            if not groups[domain]:
                del groups[domain]
    return out


def order_sites(sites: list[Site]) -> list[Site]:
    """Put web sites first, newest bookmarks first, mixing domains.

    Web sites are the most likely to sell something directly and recent
    bookmarks are the most relevant, so both come first in case the run is
    stopped early.

    Args:
        sites: Sites to order.

    Returns:
        A new, ordered list.
    """
    rank = {
        "web": 0,
        "page": 0,
        "item": 1,
        "wikipedia": 2,
        "designer": 3,
        "github": 4,
        "youtube": 5,
        "model3d": 6,
        "youtube-video": 7,
    }
    newest = group_newest(sites)
    ordered = sorted(sites, key=lambda s: (newest.get(site_key(s.start_url), ""), s.source == "web"), reverse=True)
    tiers: dict[int, list[Site]] = {}
    for site in ordered:
        tiers.setdefault(rank.get(site.source, 8), []).append(site)
    return [s for tier in sorted(tiers) for s in interleave_by_domain(tiers[tier])]


def group_newest(sites: list[Site]) -> dict[str, str]:
    """Find each site's newest saved date, across all its rows.

    A site-wide row has no bookmarks of its own when only deeper pages were
    saved; it takes the date of its newest saved page so it runs just
    before them and its findings are reused.

    Args:
        sites: Planned rows.

    Returns:
        Newest ISO date per site key.
    """
    out: dict[str, str] = {}
    for site in sites:
        group = site_key(site.start_url)
        out[group] = max(out.get(group, ""), newest_saved(site))
    return out


def newest_saved(site: Site) -> str:
    """Return when the site's most recent bookmark was saved.

    Args:
        site: A planned site.

    Returns:
        An ISO date, or an empty string when unknown (sorts last).
    """
    return max((b.created for b in site.bookmarks), default="")
