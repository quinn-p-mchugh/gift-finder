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
from pathlib import Path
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
"""Short kind names used in the rule files, the built-in ones and a user's."""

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
    """Translate a short kind name from a rule file.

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


class RulePattern:
    """A rule's regular expression that a user's rules file can add alternatives to.

    Other modules import the pattern once, so it is extended in place
    rather than replaced: the alternatives are joined with ``|`` and
    compiled again, ignoring case.

    Attributes:
        pattern: The compiled expression.
    """

    def __init__(self, source: str) -> None:
        """Compile the built-in expression.

        Args:
            source: Regular expression source.
        """
        self._sources = [source]
        self.pattern: Pattern[str] = compile_rule(source)

    def extend(self, source: str) -> None:
        """Add an alternative, so text matching either expression matches.

        Args:
            source: Regular expression source.
        """
        compile_rule(source)  # a bad expression fails here, with its own message
        self._sources.append(source)
        self.pattern = compile_rule("|".join(f"(?:{s})" for s in self._sources))

    def search(self, text: str) -> re.Match[str] | None:
        """Find the first match in a text.

        Args:
            text: Text to search.

        Returns:
            The match, or None.
        """
        return self.pattern.search(text)


def aliases_by_host(items: list[dict[str, Any]]) -> dict[str, list[list[str]]]:
    """Build owner aliases from ``[[owner_alias]]`` tables.

    Args:
        items: Tables with ``host`` and ``strip`` (a path prefix such as ``c`` or ``u/profile``).

    Returns:
        Each host's prefixes, as lower-case segments.

    Raises:
        ValueError: When a value is missing or not text.
    """
    aliases: dict[str, list[list[str]]] = {}
    for item in items:
        host, strip = item.get("host"), item.get("strip")
        if not isinstance(host, str) or not isinstance(strip, str) or not strip.strip("/"):
            raise ValueError(f"[[owner_alias]] needs host and strip as text, got {item!r}")
        aliases.setdefault(host.lower(), []).append([s for s in strip.lower().split("/") if s])
    return aliases


_HOSTS = load_rules("hosts")
_CRAWL = load_rules("crawl")

PLATFORMS: list[Platform] = [platform_from(p) for p in load_rules("platforms")["platform"]]
"""Support platforms, first match wins (``rules/platforms.toml``)."""
PHRASE_RULES: list[PhraseRule] = [phrase_from(p) for p in load_rules("phrases")["phrase"]]
"""Phrase rules, tried in order (``rules/phrases.toml``)."""
NO_CRAWL_RULES: list[NoCrawlRule] = [no_crawl_from(r) for r in _HOSTS["no_crawl"]]
"""Sites whose terms forbid bots (``rules/hosts.toml``, ``[[no_crawl]]``)."""

DEFAULT_SKIP_HOSTS: set[str] = set(_HOSTS["skip"])
"""Hosts never crawled unless the user says otherwise."""
MULTI_TENANT_HOSTS: set[str] = set(_HOSTS["multi_tenant"])
"""Hosts shared by many owners; saved links on them are grouped by owner (``owners.py``)."""
OWNER_ALIASES: dict[str, list[list[str]]] = aliases_by_host(_HOSTS["owner_alias"])
"""Path prefixes that are only another spelling of an owner's page, by host (``[[owner_alias]]``)."""
SHARED_SUFFIXES: set[str] = set(_HOSTS["shared_suffixes"])
"""Suffixes shared by unrelated tenants (``substack.com``, ``co.uk``)."""
SHORTENER_HOSTS: set[str] = set(_HOSTS["shorteners"])
"""Link shorteners resolved to where they lead."""
LINK_HUBS: set[str] = set(_HOSTS["link_hubs"])
"""Link-in-bio services followed from a creator's site or channel."""
ITEM_HOSTS: set[str] = set(_HOSTS["items"])
"""Hosts where each saved page is one item; only saved pages are read."""
MODEL3D_HOSTS: set[str] = set(_HOSTS["model3d"])
"""3D-model sites, where a saved model leads to its designer."""
YOUTUBE_HOSTS: frozenset[str] = frozenset(_HOSTS["youtube"])
"""YouTube's hosts."""
WIKIPEDIA_SUFFIX = "wikipedia.org"
"""Host suffix of Wikipedia articles, followed to the official site."""

FOLLOW_PATTERN = RulePattern(_CRAWL["follow_strong"])
"""Pay or support words: links with them are followed first."""
FOLLOW_WEAK_PATTERN = RulePattern(_CRAWL["follow_weak"])
"""Words that may lead to something to buy or attend: followed after those."""
SKIP_PATH_PATTERN = RulePattern(_CRAWL["skip_path"])
"""Paths never opened: files, feeds, logins, careers, press."""
SKIP_ANCHOR_PATTERN = RulePattern(_CRAWL["skip_link_text"])
"""Link texts never followed, even with "join" or "support" in them."""
SKIP_HREF_PATTERN = RulePattern(_CRAWL["skip_href"])
"""Link targets that are accounts, carts or contact links, not offers."""
ARTICLE_PATH_PATTERN = RulePattern(_CRAWL["article_path"])
"""Dated archives and news listings, followed only for strong link texts."""
PROBE_PATHS: list[str] = list(_CRAWL["probe_paths"])
"""Paths tried on a site even when no link points to them."""
DESIGNER_PATH_PATTERNS: list[str] = list(_CRAWL["designer_paths"])
"""Designer profile paths on 3D-model sites."""
STORE_EVIDENCE = RulePattern(_CRAWL["store_evidence"])
"""Signs that a page shows something for sale (add-to-cart, prices)."""
ONE_PER_ROW_LABELS: set[str] = set(_CRAWL["one_per_row_labels"])
"""Labels reported at most once per row (store platforms)."""
MAX_PER_LABEL: int = _CRAWL["max_per_label"]
"""Most findings with one label per row."""
MAX_PER_KIND: int = _CRAWL["max_per_kind"]
"""Most findings of one kind per row."""
PLATFORM_SITE_PAGES = RulePattern(_CRAWL["platform_site_pages"])
"""Paths of a platform's own pages (terms, sign-up, home), which support no one."""
PLATFORM_SERVICE_HOSTS = RulePattern(_CRAWL["platform_service_hosts"])
"""Subdomains of a platform that hold its own pages (``privacy.patreon.com``)."""
INFO_PAGES = RulePattern(_CRAWL["info_pages"])
"""Help, documentation and legal pages, matched against ``host/path``."""
NOT_LISTING_PAGES = RulePattern(_CRAWL["not_listing_pages"])
"""Donation, pricing and membership pages, whose prices are not items for sale."""
GUIDE_PAGES = RulePattern(_CRAWL["guide_pages"])
"""Gift guides and lists of picks, which name other people's products."""
DISCOUNT_BEFORE = RulePattern(_CRAWL["discount_before"])
"""Words just before a price that make it a discount ("Save up to")."""
DISCOUNT_AFTER = RulePattern(_CRAWL["discount_after"])
"""Words just after a price that make it a discount ("off")."""
SHOPIFY_TYPES: list[tuple[str, Pattern[str]]] = [
    (kind_named(name), compile_rule(pattern)) for name, pattern in _CRAWL["shopify_types"].items()
]
"""Shopify product types and the kind each means, first match wins."""
PRODUCT_KINDS: tuple[ProductKindRule, ...] = tuple(
    ProductKindRule(
        kind_named(rule["kind"]), **{k: compile_rule(rule[k]) for k in ("name", "link", "host", "unless") if k in rule}
    )
    for rule in _CRAWL.get("product_kind", [])
)
"""Products that are not physical items: which kind each is, first match wins."""

RULE_LISTS: dict[str, set[str] | list[str]] = {
    "skip": DEFAULT_SKIP_HOSTS,
    "multi_tenant": MULTI_TENANT_HOSTS,
    "shared_suffixes": SHARED_SUFFIXES,
    "shorteners": SHORTENER_HOSTS,
    "link_hubs": LINK_HUBS,
    "items": ITEM_HOSTS,
    "model3d": MODEL3D_HOSTS,
    "probe_paths": PROBE_PATHS,
    "designer_paths": DESIGNER_PATH_PATTERNS,
    "one_per_row_labels": ONE_PER_ROW_LABELS,
}
"""Lists a user's rules file can add to, by their name in the rule files."""
RULE_PATTERNS: dict[str, RulePattern] = {
    "follow_strong": FOLLOW_PATTERN,
    "follow_weak": FOLLOW_WEAK_PATTERN,
    "skip_path": SKIP_PATH_PATTERN,
    "skip_link_text": SKIP_ANCHOR_PATTERN,
    "skip_href": SKIP_HREF_PATTERN,
    "article_path": ARTICLE_PATH_PATTERN,
    "store_evidence": STORE_EVIDENCE,
    "platform_site_pages": PLATFORM_SITE_PAGES,
    "platform_service_hosts": PLATFORM_SERVICE_HOSTS,
    "info_pages": INFO_PAGES,
    "not_listing_pages": NOT_LISTING_PAGES,
    "guide_pages": GUIDE_PAGES,
    "discount_before": DISCOUNT_BEFORE,
    "discount_after": DISCOUNT_AFTER,
}
"""Patterns a user's rules file can add alternatives to, by their name in the rule files."""
RULE_TABLES = ("platform", "phrase", "no_crawl", "owner_alias", "shopify_types")
"""Tables a user's rules file can add entries to."""
TABLE_KEYS = {
    "platform": {"match", "name", "kind", "giftable"},
    "phrase": {"label", "kind", "pattern", "links_only"},
    "no_crawl": {"owner", "terms_url", "hosts"},
    "owner_alias": {"host", "strip"},
}
"""The keys each repeated table may have."""


def add_rules(data: dict[str, Any]) -> None:
    """Add a user's rules to the built-in ones.

    The file uses the names and formats of ``gift_finder/rules/*.toml``.
    Platforms, phrases and Shopify types it adds are tried before the
    built-in ones.

    Args:
        data: The parsed rules file.

    Raises:
        ValueError: For a name the rule files do not use, or a bad value.
    """
    unknown = set(data) - set(RULE_LISTS) - set(RULE_PATTERNS) - set(RULE_TABLES)
    if unknown:
        allowed = ", ".join(sorted([*RULE_LISTS, *RULE_PATTERNS, *RULE_TABLES]))
        raise ValueError(f"Unknown rule names {sorted(unknown)}; use names from gift_finder/rules/*.toml: {allowed}")
    for table, keys in TABLE_KEYS.items():
        for item in data.get(table, []):
            _check_keys(table, item, keys)
    # Build everything first, so a mistake anywhere in the file changes nothing.
    platforms = [platform_from(item) for item in data.get("platform", [])]
    phrases = [phrase_from(item) for item in data.get("phrase", [])]
    no_crawl = [no_crawl_from(item) for item in data.get("no_crawl", [])]
    aliases = aliases_by_host(data.get("owner_alias", []))
    shopify = [(kind_named(k), compile_rule(v)) for k, v in data.get("shopify_types", {}).items()]
    patterns = {name: str(v) for name, v in data.items() if name in RULE_PATTERNS}
    for source in patterns.values():
        compile_rule(source)
    lists = {name: _cleaned(v, lower=name != "one_per_row_labels") for name, v in data.items() if name in RULE_LISTS}
    PLATFORMS[:0] = platforms
    PHRASE_RULES[:0] = phrases
    NO_CRAWL_RULES.extend(no_crawl)
    for host, prefixes in aliases.items():
        OWNER_ALIASES.setdefault(host, []).extend(prefixes)
    SHOPIFY_TYPES[:0] = shopify
    for name, source in patterns.items():
        RULE_PATTERNS[name].extend(source)
    for name, values in lists.items():
        _extend(RULE_LISTS[name], values)


def _extend(target: set[str] | list[str], values: list[str]) -> None:
    """Add values to a built-in rule list, skipping ones it already has.

    Args:
        target: The built-in set or list.
        values: The checked values from a rules file.
    """
    if isinstance(target, set):
        target.update(values)
    else:
        target.extend(v for v in values if v not in target)


def _check_keys(table: str, item: dict[str, Any], keys: set[str]) -> None:
    """Refuse a table entry with keys it does not use.

    In TOML, a plain line such as ``skip = [...]`` written after a
    ``[[phrase]]`` header belongs to that phrase, which is an easy mistake.

    Args:
        table: The table's name.
        item: One entry.
        keys: The keys it may have.

    Raises:
        ValueError: For an unknown key.
    """
    extra = set(item) - keys
    if extra:
        raise ValueError(
            f"[[{table}]] has unknown keys {sorted(extra)}. Lines such as skip = [...] must come before "
            "the first [[table]] in the file, or they belong to that table."
        )


def _cleaned(values: object, lower: bool) -> list[str]:
    """Check a list from a rules file.

    Args:
        values: The values from the rules file.
        lower: Lower-case them (hosts and paths; labels keep their case).

    Returns:
        The values.

    Raises:
        ValueError: When the values are not a list of strings.
    """
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise ValueError(f"Expected a list of strings, got {values!r}")
    return [v.lower() if lower else v for v in values]


def load_rules_file(path: Path) -> None:
    """Read a user's rules file and add its rules to the built-in ones.

    Args:
        path: A TOML file in the format of ``gift_finder/rules/*.toml``.

    Raises:
        ValueError: When the file is not valid TOML or uses unknown names.
    """
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path}: {exc}") from None
    add_rules(data)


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
    skip_hosts: frozenset[str] = field(default_factory=lambda: frozenset(DEFAULT_SKIP_HOSTS))
    user_agent: str = ""
    per_domain: int = 1
    raw_delay_s: float = 0.25
    per_page: bool = True
