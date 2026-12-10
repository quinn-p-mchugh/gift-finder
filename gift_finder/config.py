"""Kinds of finds, crawl settings, and the rules loaded from ``gift_finder/rules/``.

Editorial choices (which platforms, phrases and hosts mean what) live in the
TOML files under ``rules/`` so they can be changed without touching code;
CONTRIBUTING.md says which file fixes which symptom. This module loads them
once, at import, into the constants the rest of the package uses.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from re import Pattern
from typing import Any

KIND_GIFT = "Gift option"
"""The page offers buying it for someone else (gift card, gift membership)."""
KIND_MEMBERSHIP = "Membership / subscription"
"""A membership, subscription, or paid plan."""
KIND_DIGITAL = "Digital product"
"""A game, app, download, or other digital item."""
KIND_COURSE = "Course / workshop"
"""A course, class, or workshop."""
KIND_EVENT = "Tickets / event"
"""Tickets, an event, a trip, or a market."""
KIND_SHOP = "Shop / merch (physical)"
"""A physical item or a shop selling them."""
KIND_BOOK = "Book"
"""A book by the person or organization."""
KIND_TIP = "Tip / one-off support"
"""A one-off tip (Ko-fi, Buy Me a Coffee, PayPal.me)."""
KIND_DONATION = "Donation"
"""A donation."""
KIND_SPONSOR = "Sponsorship"
"""A recurring sponsorship (GitHub Sponsors, Open Collective)."""
KIND_CROWDFUND = "Crowdfunding"
"""A crowdfunding campaign."""
KIND_NEWSLETTER = "Newsletter (may be free)"
"""A newsletter platform; often free, sometimes paid."""
KIND_SERVICE = "Coaching / service"
"""Coaching, commissions, appointments, or another bookable service."""
KIND_STATUS = "Status"
"""Not a find: an error, a block, or a page that could not be read."""

KIND_BY_NAME: dict[str, str] = {
    "gift": KIND_GIFT,
    "membership": KIND_MEMBERSHIP,
    "digital": KIND_DIGITAL,
    "course": KIND_COURSE,
    "event": KIND_EVENT,
    "shop": KIND_SHOP,
    "book": KIND_BOOK,
    "tip": KIND_TIP,
    "donation": KIND_DONATION,
    "sponsor": KIND_SPONSOR,
    "crowdfund": KIND_CROWDFUND,
    "newsletter": KIND_NEWSLETTER,
    "service": KIND_SERVICE,
}
"""Short kind names used in the rule files and in user settings files."""

NON_PHYSICAL_KINDS: frozenset[str] = frozenset(
    {
        KIND_GIFT,
        KIND_MEMBERSHIP,
        KIND_DIGITAL,
        KIND_COURSE,
        KIND_EVENT,
        KIND_NEWSLETTER,
        KIND_SERVICE,
        KIND_TIP,
        KIND_SPONSOR,
        KIND_DONATION,
        KIND_CROWDFUND,
    }
)
"""Kinds that are not physical things (the report's "physical: no")."""


@dataclass(frozen=True)
class Platform:
    """A third-party service whose links are themselves a way to support someone.

    Attributes:
        match: Host (``patreon.com``) or host plus path prefix
            (``github.com/sponsors``) that identifies the platform.
        name: Human-readable platform name.
        kind: One of the ``KIND_*`` constants.
        giftable: True when the platform documents a way to buy it for
            someone else.
    """

    match: str
    name: str
    kind: str
    giftable: bool = False


@dataclass(frozen=True)
class NoCrawlRule:
    """A site whose terms of use forbid automated access.

    Saved links to these sites are still reported (from the URL alone) but
    the crawler never requests them.

    Attributes:
        hosts: Hosts covered, including their short-link domains.
        owner: Who sets the terms.
        terms_url: Where the terms can be read.
    """

    hosts: frozenset[str]
    owner: str
    terms_url: str


@dataclass(frozen=True)
class PhraseRule:
    """A text pattern that suggests an opportunity on a page.

    Attributes:
        pattern: Compiled, case-insensitive regular expression.
        kind: One of the ``KIND_*`` constants.
        label: Short description for the report.
        action_only: Match only text people click or scan for (links,
            buttons, headings), not body text. Used for common words such as
            "workshop" or "donate" that appear in articles without offering
            anything.
    """

    pattern: Pattern[str]
    kind: str
    label: str
    action_only: bool = False


@dataclass(frozen=True)
class ProductKindRule:
    """Signs that a product is not a physical item, and the kind it is.

    Attributes:
        kind: One of the ``KIND_*`` constants.
        name: Pattern for the product's name, or None.
        link: Pattern for the link to the product, or None.
        host: Pattern for the store's host, or None.
        unless: Pattern for names the rule must skip, or None.
    """

    kind: str
    name: Pattern[str] | None = None
    link: Pattern[str] | None = None
    host: Pattern[str] | None = None
    unless: Pattern[str] | None = None


# ---------------------------------------------------------------------------
# Loading the rule files
# ---------------------------------------------------------------------------


def load_rules(name: str) -> dict[str, Any]:
    """Read one TOML file from ``gift_finder/rules/``.

    Args:
        name: File name without ``.toml``.

    Returns:
        The parsed file.
    """
    return tomllib.loads(resources.files("gift_finder").joinpath(f"rules/{name}.toml").read_text("utf-8"))


def kind_named(name: str) -> str:
    """Translate a short kind name from a rule or settings file.

    Args:
        name: Short name such as ``membership``.

    Returns:
        The ``KIND_*`` constant.

    Raises:
        ValueError: For an unknown name.
    """
    try:
        return KIND_BY_NAME[name.strip().lower()]
    except KeyError:
        raise ValueError(f"Unknown kind {name!r}; use one of {', '.join(KIND_BY_NAME)}") from None


def compile_rule(pattern: str) -> Pattern[str]:
    """Compile a rule-file regular expression, ignoring case.

    Args:
        pattern: Regular expression source.

    Returns:
        The compiled pattern.
    """
    return re.compile(pattern, re.IGNORECASE)


def platform_from(item: dict[str, Any]) -> Platform:
    """Build a platform from a ``[[platform]]`` table.

    Args:
        item: The table.

    Returns:
        The platform.
    """
    return Platform(
        str(item["match"]).lower(), str(item["name"]), kind_named(item["kind"]), bool(item.get("giftable", False))
    )


def phrase_from(item: dict[str, Any]) -> PhraseRule:
    """Build a phrase rule from a ``[[phrase]]`` table.

    Args:
        item: The table.

    Returns:
        The rule.
    """
    return PhraseRule(
        compile_rule(item["pattern"]), kind_named(item["kind"]), str(item["label"]), bool(item.get("links_only", False))
    )


def no_crawl_from(item: dict[str, Any]) -> NoCrawlRule:
    """Build a no-crawl rule from a ``[[no_crawl]]`` table.

    Args:
        item: The table.

    Returns:
        The rule.
    """
    return NoCrawlRule(frozenset(h.lower() for h in item["hosts"]), str(item["owner"]), str(item.get("terms_url", "")))


_HOSTS = load_rules("hosts")
_CRAWL = load_rules("crawl")

PLATFORMS: list[Platform] = [platform_from(p) for p in load_rules("platforms")["platform"]]
"""Support platforms, first match wins (``rules/platforms.toml``)."""
PHRASE_RULES: list[PhraseRule] = [phrase_from(p) for p in load_rules("phrases")["phrase"]]
"""Phrase rules, tried in order (``rules/phrases.toml``)."""
NO_CRAWL_RULES: list[NoCrawlRule] = [no_crawl_from(r) for r in _HOSTS["no_crawl"]]
"""Sites whose terms forbid bots (``rules/hosts.toml``, ``[[no_crawl]]``)."""

DEFAULT_SKIP_HOSTS: frozenset[str] = frozenset(_HOSTS["skip"])
"""Hosts never crawled unless the user says otherwise."""
MULTI_TENANT_HOSTS: frozenset[str] = frozenset(_HOSTS["multi_tenant"])
"""Hosts shared by many owners; each owner or item gets its own row."""
OWNER_CONTAINER_SEGMENTS: frozenset[str] = frozenset(_HOSTS["owner_containers"])
"""Path segments that name a kind of page rather than an owner."""
SHARED_SUFFIXES: frozenset[str] = frozenset(_HOSTS["shared_suffixes"])
"""Suffixes shared by unrelated tenants (``substack.com``, ``co.uk``)."""
SHORTENER_HOSTS: frozenset[str] = frozenset(_HOSTS["shorteners"])
"""Link shorteners resolved to where they lead."""
LINK_HUBS: frozenset[str] = frozenset(_HOSTS["link_hubs"])
"""Link-in-bio services followed from a creator's site or channel."""
ITEM_HOSTS: frozenset[str] = frozenset(_HOSTS["items"])
"""Hosts where each saved page is one item; only saved pages are read."""
MODEL3D_HOSTS: frozenset[str] = frozenset(_HOSTS["model3d"])
"""3D-model sites, where a saved model leads to its designer."""
YOUTUBE_HOSTS: frozenset[str] = frozenset(_HOSTS["youtube"])
"""YouTube's hosts."""
WIKIPEDIA_SUFFIX = "wikipedia.org"
"""Host suffix of Wikipedia articles, followed to the official site."""

FOLLOW_PATTERN: Pattern[str] = compile_rule(_CRAWL["follow_strong"])
"""Pay or support words: links with them are followed first."""
FOLLOW_WEAK_PATTERN: Pattern[str] = compile_rule(_CRAWL["follow_weak"])
"""Words that may lead to something to buy or attend: followed after those."""
SKIP_PATH_PATTERN: Pattern[str] = compile_rule(_CRAWL["skip_path"])
"""Paths never opened: files, feeds, logins, careers, press."""
SKIP_ANCHOR_PATTERN: Pattern[str] = compile_rule(_CRAWL["skip_link_text"])
"""Link texts never followed, even with "join" or "support" in them."""
SKIP_HREF_PATTERN: Pattern[str] = compile_rule(_CRAWL["skip_href"])
"""Link targets that are accounts, carts or contact links, not offers."""
ARTICLE_PATH_PATTERN: Pattern[str] = compile_rule(_CRAWL["article_path"])
"""Dated archives and news listings, followed only for strong link texts."""
PROBE_PATHS: tuple[str, ...] = tuple(_CRAWL["probe_paths"])
"""Paths tried on a site even when no link points to them."""
DESIGNER_PATH_PATTERNS: tuple[str, ...] = tuple(_CRAWL["designer_paths"])
"""Designer profile paths on 3D-model sites."""
STORE_EVIDENCE: Pattern[str] = compile_rule(_CRAWL["store_evidence"])
"""Signs that a page shows something for sale (add-to-cart, prices)."""
ONE_PER_ROW_LABELS: frozenset[str] = frozenset(_CRAWL["one_per_row_labels"])
"""Labels reported at most once per row (store platforms)."""
MAX_PER_LABEL: int = _CRAWL["max_per_label"]
"""Most findings with one label per row."""
MAX_PER_KIND: int = _CRAWL["max_per_kind"]
"""Most findings of one kind per row."""
PLATFORM_SITE_PAGES: Pattern[str] = compile_rule(_CRAWL["platform_site_pages"])
"""Paths of a platform's own pages (terms, sign-up, home), which support no one."""
DISCOUNT_BEFORE: Pattern[str] = compile_rule(_CRAWL["discount_before"])
"""Words just before a price that make it a discount ("Save up to")."""
DISCOUNT_AFTER: Pattern[str] = compile_rule(_CRAWL["discount_after"])
"""Words just after a price that make it a discount ("off")."""
SHOPIFY_TYPES: tuple[tuple[str, Pattern[str]], ...] = tuple(
    (kind_named(name), compile_rule(pattern)) for name, pattern in _CRAWL["shopify_types"].items()
)
"""Shopify product types and the kind each means, first match wins."""
PRODUCT_KINDS: tuple[ProductKindRule, ...] = tuple(
    ProductKindRule(
        kind_named(rule["kind"]), **{k: compile_rule(rule[k]) for k in ("name", "link", "host", "unless") if k in rule}
    )
    for rule in _CRAWL.get("product_kind", [])
)
"""Products that are not physical items: which kind each is, first match wins."""

# ---------------------------------------------------------------------------
# Patterns that are code, not editorial choices
# ---------------------------------------------------------------------------

_AMOUNT = r"\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{2})?"
_UNIT = (
    r"mo|month|yr|year|annual|week|wk|day|night|hour|hr|session|class|lesson|person"
    r"|seat|ticket|packet|dance|visit|event|course|workshop|user"
)
PRICE_PATTERN: Pattern[str] = re.compile(
    rf"(?:US|CA|C|A)?\$\s?(?:{_AMOUNT})(?:\s?[-\u2013]\s?\$?(?:{_AMOUNT}))?"
    rf"(?:\s?(?:/|per|a|an|each)\s?(?:{_UNIT})s?\b)?"
    rf"|\b(?:{_AMOUNT})\s?(?:USD|EUR|GBP|CAD|AUD)\b"
    rf"|[£€]\s?(?:{_AMOUNT})(?:\s?(?:/|per)\s?(?:{_UNIT})s?\b)?",
    re.IGNORECASE,
)
"""A price such as ``$25``, ``$15 per class``, ``$2-5``, ``25.00 USD`` or ``£8/month``."""
MAX_PRICES = 3
"""Most prices kept from one snippet ("$15; $25; $40")."""

BOT_WALL_PATTERN: Pattern[str] = re.compile(
    r"just a moment|attention required|verify you are human|access denied"
    r"|are you a robot|captcha|checking your browser",
    re.IGNORECASE,
)
"""Titles and text of bot-check pages."""

DEFAULT_EXCLUDED_FOLDERS: list[str] = []
"""Folders left out when the user names none."""

ROBOTS_AGENT = "gift-finder"
"""Name used when reading robots.txt, so site owners can address this tool."""


@dataclass
class CrawlSettings:
    """Tunable crawl behavior, filled from the command line.

    Attributes:
        concurrency: Sites crawled at once.
        max_pages: Pages opened per row: per saved page (starting from that
            page) or, for the site-wide check, starting from the home page.
        page_timeout_s: Seconds allowed for one page to load.
        site_timeout_s: Seconds allowed for one whole site.
        delay_s: Pause between pages on the same site.
        retries: Extra attempts for a page that fails to load.
        probe_paths: Whether to try common shop/support paths.
        use_sitemap: Whether to read sitemap.xml for likely pages.
        follow_link_hubs: Whether to open link-in-bio pages a site links to.
        check_shopify: Whether to read a Shopify store's product list.
        youtube_videos: Whether to open single videos to find their channel.
        include_github: Whether to check GitHub owners for sponsorship.
        recycle_every: Restart the browser context after this many sites.
        headful: Show the browser window.
        models_3d: Whether to follow saved 3D models to their designers.
        wikipedia: Whether to follow Wikipedia articles to the official site.
        resolve_short_links: Whether to resolve bit.ly-style links on pages.
        skip_hosts: Hosts never crawled.
        user_agent: Full user-agent string; empty means the browser's own
            agent with " gift-finder/<version>" appended.
        per_domain: Sites crawled at once on one registrable domain.
        raw_delay_s: Pause after each download that skips the browser.
        per_page: Give every saved page its own row and crawl (True), or
            group a website's saved pages into one row (False).
    """

    concurrency: int = 4
    max_pages: int = 5
    page_timeout_s: int = 25
    site_timeout_s: int = 150
    delay_s: float = 1.0
    retries: int = 1
    probe_paths: bool = True
    use_sitemap: bool = True
    follow_link_hubs: bool = True
    check_shopify: bool = True
    youtube_videos: bool = True
    include_github: bool = True
    recycle_every: int = 200
    headful: bool = False
    models_3d: bool = True
    wikipedia: bool = True
    resolve_short_links: bool = True
    skip_hosts: frozenset[str] = field(default_factory=lambda: DEFAULT_SKIP_HOSTS)
    user_agent: str = ""
    per_domain: int = 1
    raw_delay_s: float = 0.25
    per_page: bool = True
