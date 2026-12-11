"""Turn page content into :class:`~gift_finder.models.Signal` objects.

All functions here are pure: they take text or parsed data and return
signals, which keeps them easy to test without a browser.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date
from html import unescape
from urllib.parse import unquote, urlparse

import trafilatura

from .config import (
    DESIGNER_PATH_PATTERNS,
    DISCOUNT_AFTER,
    DISCOUNT_BEFORE,
    INFO_PAGES,
    KIND_BOOK,
    KIND_COURSE,
    KIND_DIGITAL,
    KIND_DONATION,
    KIND_EVENT,
    KIND_GIFT,
    KIND_MEMBERSHIP,
    KIND_NEWSLETTER,
    KIND_SHOP,
    KIND_SPONSOR,
    KIND_STATUS,
    KIND_TIP,
    MAX_PER_KIND,
    MAX_PER_LABEL,
    MAX_PRICES,
    MODEL3D_HOSTS,
    NOT_LISTING_PAGES,
    ONE_PER_ROW_LABELS,
    PHRASE_RULES,
    PLATFORM_SERVICE_HOSTS,
    PLATFORM_SITE_PAGES,
    PLATFORMS,
    PRICE_PATTERN,
    SHOPIFY_TYPES,
    SKIP_HREF_PATTERN,
    STORE_EVIDENCE,
    PhraseRule,
    Platform,
)
from .models import Signal
from .urls import absolute, host_matches, host_of, is_web_url, origin_of, unwrap_redirect

SNIPPET_WIDTH = 100
"""Characters of context kept on each side of a matched phrase."""


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------


def squash(text: str) -> str:
    """Collapse runs of whitespace to single spaces.

    Args:
        text: Any text.

    Returns:
        The text on one line.
    """
    return re.sub(r"\s+", " ", text or "").strip()


def snippet_around(text: str, start: int, end: int, width: int = SNIPPET_WIDTH) -> str:
    """Cut a window of text around a match.

    Args:
        text: Full text.
        start: Match start index.
        end: Match end index.
        width: Characters kept on each side.

    Returns:
        The trimmed window on one line.
    """
    return squash(text[max(0, start - width) : min(len(text), end + width)])


def find_price(text: str) -> str:
    """Return up to ``MAX_PRICES`` distinct prices found in a text.

    Tiered pricing ("$15 per dance, $25 for a double") keeps every tier
    instead of only the first.

    Args:
        text: Text to search.

    Returns:
        Prices joined with "; ", or an empty string.
    """
    found: list[str] = []
    for match in PRICE_PATTERN.finditer(text or ""):
        price = match.group(0).strip()
        if is_discount(text, match.start(), match.end()):
            continue
        if price not in found:
            found.append(price)
        if len(found) >= MAX_PRICES:
            break
    return "; ".join(found)


def is_discount(text: str, start: int, end: int) -> bool:
    """Tell whether the price at ``text[start:end]`` is a saving, not a price.

    "Save up to $2,000 on select courses" and "$10 off" name discounts.

    Args:
        text: Full text.
        start: Price start index.
        end: Price end index.

    Returns:
        True for a discount.
    """
    return bool(DISCOUNT_BEFORE.search(text[max(0, start - 20) : start]) or DISCOUNT_AFTER.search(text[end : end + 12]))


# ---------------------------------------------------------------------------
# Links to known platforms
# ---------------------------------------------------------------------------


def match_platform(url: str) -> Platform | None:
    """Identify the support platform a URL belongs to.

    Args:
        url: Absolute URL.

    Returns:
        The matching platform, or None.
    """
    if not is_web_url(url):
        return None  # "javascript://github.com/sponsors/x" names a platform but is not a link to it
    lowered = url.lower()
    host = host_of(url)
    for platform in PLATFORMS:
        if "/" in platform.match:
            if platform.match in lowered:
                return platform
        elif host_matches(host, (platform.match,)):
            return platform
    return None


def signals_from_links(page_url: str, links: Iterable[tuple], own_host: str) -> list[Signal]:
    """Find links to support platforms on a page.

    Args:
        page_url: Page the links came from.
        links: ``(href, anchor_text)`` pairs.
        own_host: Host of the site being crawled; its own links are ignored
            unless the site itself is a platform.

    Returns:
        One signal per distinct platform link.
    """
    found: list[Signal] = []
    for href, anchor in links:
        url = absolute(page_url, unwrap_redirect(str(href)))
        if not url:
            continue
        platform = match_platform(url)
        if (
            not platform
            or host_of(url) == own_host
            or is_citation(url, str(anchor))
            or is_platform_site_page(url, platform)
        ):
            continue
        found.append(
            Signal(
                kind=platform.kind,
                label=platform.name,
                page_url=page_url,
                link=url,
                snippet=squash(str(anchor))[:120],
                giftable=platform.giftable,
                method="link",
            )
        )
    return found


CITATION_PATHS = re.compile(r"^/(p|note|notes|post|posts|comments|status|article|profile)/", re.IGNORECASE)
"""Paths of posts, articles and reader profiles on blogging platforms: a link to one is not a way to pay."""
CITATION_HOSTS = (
    "substack.com",
    "medium.com",
    "ko-fi.com",
    "buymeacoffee.com",
    "beehiiv.com",
    "ghost.io",
    "buttondown.email",
    "buttondown.com",
)
"""Platforms where a link to a single post is a citation, not support for the author."""
SUPPORT_ANCHOR = re.compile(r"subscribe|support|join|member|donate|tip|sponsor|patron|back (me|us)", re.IGNORECASE)
"""Link texts that make a link to a post a support link after all ("Subscribe", "Become a member")."""
PROFILE_ANCHOR = re.compile(r"\bprofile\b", re.IGNORECASE)
"""Link texts of links to a reader's profile, shown beside comments and likes."""


def is_citation(url: str, anchor: str) -> bool:
    """Tell whether a platform link points at someone's article rather than their support page.

    A blog quoting a Substack post links to that post; that is a reference,
    not a way to support the blog. A link whose text asks for support
    ("Subscribe", "Support my work") still counts.

    Args:
        url: The platform link.
        anchor: Its link text.

    Returns:
        True for article-style links without a support request.
    """
    if not host_matches(host_of(url), CITATION_HOSTS) or SUPPORT_ANCHOR.search(anchor or ""):
        return False
    path = "/" + url.split("://", 1)[-1].split("/", 1)[-1] if "/" in url.split("://", 1)[-1] else "/"
    if path.startswith("/@") and PROFILE_ANCHOR.search(anchor or ""):
        return True  # "View Ana's profile" beside a comment
    return bool(CITATION_PATHS.match(path)) or (path.startswith("/@") and "/p-" in path)


def is_platform_site_page(url: str, platform: Platform) -> bool:
    """Tell whether a link goes to the platform's own pages rather than someone's page on it.

    Substack's footer links ("Terms of Use", "Start your Substack"),
    referral links to a platform's home page, and pages on its own
    subdomains (``privacy.patreon.com``) support no one. A link on a
    creator's subdomain (``ana.substack.com/``) or a path rule such as
    ``github.com/sponsors`` is always someone's page.

    Args:
        url: The link.
        platform: The platform it matched.

    Returns:
        True for the platform's own home, legal, sign-up and similar pages.
    """
    if "/" in platform.match:
        return False
    host = host_of(url)
    if host.endswith(f".{platform.match}") and PLATFORM_SERVICE_HOSTS.search(host):
        return True  # privacy.patreon.com, help.gumroad.com
    if host not in (platform.match, f"www.{platform.match}"):
        return False
    return bool(PLATFORM_SITE_PAGES.search(urlparse(url).path or "/"))


def signal_for_bookmark(url: str) -> Signal | None:
    """Treat a saved link to a support platform as a signal in itself.

    Args:
        url: Bookmark URL.

    Returns:
        A signal, or None when the URL is not on a known platform.
    """
    platform = match_platform(url)
    if not platform:
        return None
    return Signal(
        kind=platform.kind,
        label=platform.name,
        page_url=url,
        link=url,
        giftable=platform.giftable,
        method="bookmark",
        snippet="Saved link is itself a support page",
    )


# ---------------------------------------------------------------------------
# Phrases in visible text
# ---------------------------------------------------------------------------


def signals_from_text(page_url: str, text: str, actions: Sequence = ()) -> list[Signal]:
    """Find phrases that suggest memberships, gift cards, tickets and so on.

    Rules for common words ("workshop", "donate", "tickets") only look at
    ``actions``, the texts of links, buttons and headings, because those
    words also turn up in articles that sell nothing.

    Args:
        page_url: Page the text came from.
        text: Visible text of the page.
        actions: Link, button and heading texts of the page, each a string
            or a ``(text, href)`` pair.

    Returns:
        At most one signal per phrase rule.
    """
    found: list[Signal] = []
    for rule in PHRASE_RULES:
        if any(f.label == rule.label for f in found):
            continue  # a body-text and a link rule can share a label
        matched = _first_match(rule, text, actions)
        if matched is None:
            continue
        snippet, href = matched
        found.append(
            Signal(
                kind=rule.kind,
                label=rule.label,
                page_url=page_url,
                link=(absolute(page_url, unwrap_redirect(href)) if href else None) or page_url,
                price=find_price(snippet),
                snippet=snippet[:260],
                giftable=rule.kind == KIND_GIFT,
                method="phrase",
            )
        )
    return found


def _first_match(rule: PhraseRule, text: str, actions: Sequence) -> tuple[str, str] | None:
    """Find a rule's first match and the link it sits on, if any.

    Args:
        rule: A ``PhraseRule``.
        text: Body text.
        actions: Link, button and heading texts (strings or ``(text, href)``).

    Returns:
        ``(snippet, href)`` (href empty when not on a link), or None when the
        rule does not match where it applies.
    """
    if rule.action_only:
        for item in actions:
            label, href = item if isinstance(item, tuple) else (item, "")
            if href and SKIP_HREF_PATTERN.search(href):
                continue  # "Register" pointing at an account page, "Join" at a mailing list
            if len(label) <= 80 and rule.pattern.search(label):
                return label, href
        return None
    match = rule.pattern.search(text or "")
    return (snippet_around(text, match.start(), match.end()), "") if match else None


BUTTON_RE = re.compile(r"<(button|h[1-3])\b[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
"""Buttons and top headings, whose text counts as something people click or scan for."""
SUBMIT_RE = re.compile(r'<input[^>]+type=["\'](?:submit|button)["\'][^>]*value=["\']([^"\']+)', re.IGNORECASE)
"""The label of a form button."""
ARIA_RE = re.compile(r'<a\b[^>]*aria-label=["\']([^"\']+)', re.IGNORECASE)
"""The accessible label of a link."""


def action_texts(links: Iterable[tuple], html: str) -> list[tuple[str, str]]:
    """Collect the short texts people click or scan: links, buttons, headings.

    Args:
        links: ``(href, anchor_text)`` pairs.
        html: Page source.

    Returns:
        Distinct ``(text, href)`` pairs; href is empty for buttons and headings.
    """
    pairs = [(str(anchor), str(href)) for href, anchor in links]
    pairs += [(TAG_RE.sub(" ", body), "") for _, body in BUTTON_RE.findall(html or "")]
    pairs += [(value, "") for value in SUBMIT_RE.findall(html or "") + ARIA_RE.findall(html or "")]
    out, seen = [], set()
    for raw, href in pairs:
        text = squash(unescape(raw))
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append((text, href))
    return out


def detect_store(page_url: str, html: str) -> Signal | None:
    """Report the store platform a page runs on, when it shows products.

    Shopify sites are stores by definition; other platforms (WooCommerce,
    Squarespace, Wix ...) load their shop code on every page, so they count
    only when the page shows add-to-cart buttons, prices or product data.

    Args:
        page_url: Page address.
        html: Page source.

    Returns:
        One signal linking to the site, or None.
    """
    store = detect_store_platform(html)
    if not store or (store != "Shopify store" and not STORE_EVIDENCE.search(html or "")):
        return None
    return Signal(kind=KIND_SHOP, label=store, page_url=page_url, link=origin_of(page_url) + "/", method="meta")


# ---------------------------------------------------------------------------
# Structured data (schema.org JSON-LD and meta tags)
# ---------------------------------------------------------------------------

JSONLD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
"""A JSON-LD block (``<script type="application/ld+json">``)."""

SCHEMA_KINDS = {
    "product": KIND_SHOP,
    "event": KIND_EVENT,
    "course": KIND_COURSE,
    "courseinstance": KIND_COURSE,
    "book": KIND_BOOK,
    "softwareapplication": KIND_DIGITAL,
    "videogame": KIND_DIGITAL,
    "donateaction": KIND_DONATION,
    "membershipprogram": KIND_MEMBERSHIP,
    "programmembership": KIND_MEMBERSHIP,
}
"""Kind for each schema.org type reported. Offer and AggregateOffer are left out: they describe the
price of the product or event they belong to, which is reported with that item."""


def extract_jsonld(html: str) -> list[object]:
    """Parse every JSON-LD block in a page.

    Args:
        html: Page HTML.

    Returns:
        Parsed JSON values; blocks that fail to parse are skipped.
    """
    blocks = []
    for raw in JSONLD_RE.findall(html or ""):
        try:
            blocks.append(json.loads(raw.strip()))
        except (ValueError, TypeError):
            continue
    return blocks


JSONLD_SKIP_KEYS = frozenset(
    {
        "hasvariant",
        "isvariantof",
        "review",
        "reviews",
        "aggregaterating",
        "brand",
        "manufacturer",
        "seller",
        "publisher",
        "author",
        "creator",
        "organizer",
        "performer",
        "location",
        "provider",
        "isrelatedto",
        "issimilarto",
        "mainentityofpage",
        "breadcrumb",
        "potentialaction",
    }
)
"""JSON-LD branches not entered: they describe someone else (brand, seller, author) or repeat the
item (variants, reviews), so walking them would list the same thing again."""


def walk_jsonld(node: object) -> Iterable[dict]:
    """Yield every JSON object inside a JSON-LD value, including @graph items.

    Variants, reviews and objects describing other parties are not entered.

    Args:
        node: Parsed JSON-LD value.

    Yields:
        Dictionaries.
    """
    if isinstance(node, dict):
        yield node
        for key, value in node.items():
            if isinstance(value, dict | list) and str(key).lower() not in JSONLD_SKIP_KEYS:
                yield from walk_jsonld(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk_jsonld(item)


def _schema_types(obj: dict) -> list[str]:
    """Return an object's ``@type`` values, lower-cased.

    Args:
        obj: JSON-LD object.

    Returns:
        Type names.
    """
    value = obj.get("@type", [])
    values = value if isinstance(value, list) else [value]
    return [str(v).lower() for v in values]


TYPE_LABELS = {
    "product": "Product",
    "event": "Event",
    "course": "Course",
    "courseinstance": "Course",
    "book": "Book",
    "softwareapplication": "App",
    "videogame": "Game",
    "donateaction": "Donate",
    "membershipprogram": "Membership",
    "programmembership": "Membership",
}
"""Report labels for schema.org types whose names read poorly ("SoftwareApplication" is "App")."""
UNAVAILABLE = re.compile(r"OutOfStock|SoldOut|Discontinued", re.IGNORECASE)
"""Availability values of items that cannot be bought now."""
CANCELLED = re.compile(r"EventCancelled", re.IGNORECASE)
"""Event status of a cancelled event."""


def _first_offer(obj: dict) -> dict:
    """Return an object's offer (or the object itself when it carries the price).

    Args:
        obj: JSON-LD object.

    Returns:
        A dictionary, possibly empty.
    """
    offers = obj.get("offers", obj)
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    return offers if isinstance(offers, dict) else {}


def format_price(amount: object, currency: str = "") -> str:
    """Write an amount for the report; zero becomes "Free".

    Args:
        amount: Number or numeric text.
        currency: ISO currency code, if known.

    Returns:
        ``"25.00 USD"`` (always two decimals), ``"Free"``, or ``""`` when there is no amount.
    """
    if amount in (None, ""):
        return ""
    try:
        value = float(str(amount).replace(",", ""))
    except ValueError:
        return squash(str(amount))[:30]
    if value == 0:
        return "Free"
    return f"{value:.2f} {currency}".strip()


def _offer_price(obj: dict) -> str:
    """Read a price from an object or its ``offers``.

    Args:
        obj: JSON-LD object.

    Returns:
        Price text such as ``25.00 USD`` or ``Free``, or an empty string.
    """
    offer = _first_offer(obj)
    amount = offer.get("price")
    if amount in (None, ""):
        amount = offer.get("lowPrice")
    return format_price(amount, str(offer.get("priceCurrency", "")))


def _iso_date(value: object) -> str:
    """Take the ``YYYY-MM-DD`` part of a JSON-LD date.

    Args:
        value: Date text.

    Returns:
        The date, or an empty string.
    """
    match = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return match.group(0) if match else ""


def is_current(obj: dict, kind: str, today: str) -> bool:
    """Tell whether a JSON-LD item can still be bought or attended.

    Past or cancelled events, out-of-stock or discontinued products, and
    software or games that are free or have no price are left out.

    Args:
        obj: JSON-LD object.
        kind: Its ``KIND_*``.
        today: ``YYYY-MM-DD``.

    Returns:
        True when worth reporting.
    """
    offer = _first_offer(obj)
    if UNAVAILABLE.search(str(offer.get("availability", ""))):
        return False
    if kind == KIND_EVENT:
        if CANCELLED.search(str(obj.get("eventStatus", ""))):
            return False
        last_day = _iso_date(obj.get("endDate")) or _iso_date(obj.get("startDate"))
        return not last_day or last_day >= today
    if kind == KIND_DIGITAL:
        return _offer_price(obj) not in ("", "Free")
    return True


def signals_from_jsonld(page_url: str, html: str, today: str | None = None) -> list[Signal]:
    """Find products, events, courses and donations described in JSON-LD.

    Also reports support-platform links listed in ``sameAs``. Items that
    cannot be bought or attended any more are skipped (see ``is_current``).

    Args:
        page_url: Page the HTML came from.
        html: Page HTML.
        today: ``YYYY-MM-DD`` (defaults to today; set in tests).

    Returns:
        Signals found in structured data.
    """
    today = today or date.today().isoformat()
    found: list[Signal] = []
    for obj in (o for block in extract_jsonld(html) for o in walk_jsonld(block)):
        for schema_type in _schema_types(obj):
            kind = SCHEMA_KINDS.get(schema_type)
            if not kind or not is_current(obj, kind, today):
                continue
            name = squash(str(obj.get("name", "")))[:120]
            price = _offer_price(obj)
            if not name and not price:
                continue  # nothing a person could act on
            raw_link = obj.get("url") if isinstance(obj.get("url"), str) else ""
            link = absolute(page_url, unwrap_redirect(raw_link)) if raw_link else None
            giftable = bool(GIFT_ITEM.search(name)) and price != "Free"
            when = _iso_date(obj.get("startDate")) if kind == KIND_EVENT else ""
            label = TYPE_LABELS.get(schema_type, schema_type.title())
            found.append(
                Signal(
                    kind=KIND_GIFT if giftable else kind,
                    label=f"{label}: {name}" if name else label,
                    page_url=page_url,
                    link=link or page_url,
                    price=price,
                    snippet=f"Starts {when}" if when else "",
                    giftable=giftable,
                    method="jsonld",
                )
            )
            break
        same_as = obj.get("sameAs", [])
        for url in same_as if isinstance(same_as, list) else [same_as]:
            if isinstance(url, str):
                platform = match_platform(url)
                if platform:
                    found.append(
                        Signal(
                            kind=platform.kind,
                            label=platform.name,
                            page_url=page_url,
                            link=url,
                            giftable=platform.giftable,
                            method="jsonld",
                        )
                    )
    return found


META_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\']([^"\']+)["\'][^>]*content=["\']([^"\']*)["\']',
    re.IGNORECASE,
)
"""A ``<meta>`` tag with a name or property and content."""


def extract_meta(html: str) -> dict:
    """Collect ``<meta>`` property/name values from HTML.

    Args:
        html: Page HTML.

    Returns:
        Mapping of lower-case meta name to content (first occurrence wins).
    """
    meta: dict = {}
    for name, content in META_RE.findall(html or ""):
        meta.setdefault(name.lower(), content)
    return meta


def signals_from_meta(page_url: str, html: str) -> list[Signal]:
    """Find product pages and publishing platforms from meta tags.

    Args:
        page_url: Page the HTML came from.
        html: Page HTML.

    Returns:
        Signals derived from Open Graph and generator tags.
    """
    meta = extract_meta(html)
    found: list[Signal] = []
    if meta.get("og:type", "").lower() in {"product", "og:product", "product.item"}:
        price = meta.get("product:price:amount") or meta.get("og:price:amount", "")
        currency = meta.get("product:price:currency") or meta.get("og:price:currency", "")
        title = squash(meta.get("og:title", ""))[:120]
        giftable = "gift" in title.lower()
        found.append(
            Signal(
                kind=KIND_GIFT if giftable else KIND_SHOP,
                label=f"Product: {title}" if title else "Product page",
                page_url=page_url,
                link=page_url,
                price=f"{price} {currency}".strip(),
                giftable=giftable,
                method="meta",
            )
        )
    generator = meta.get("generator", "").lower()
    if "ghost" in generator:
        found.append(
            Signal(
                kind=KIND_NEWSLETTER,
                label="Ghost publication (check for paid tiers)",
                page_url=page_url,
                link=page_url,
                method="meta",
            )
        )
    if "substack" in generator or "substackcdn.com" in (html or ""):
        found.append(
            Signal(
                kind=KIND_NEWSLETTER,
                label="Substack publication (custom domain)",
                page_url=page_url,
                link=page_url,
                giftable=True,
                method="meta",
            )
        )
    return found


# ---------------------------------------------------------------------------
# Store platforms detected from page source
# ---------------------------------------------------------------------------

STORE_FINGERPRINTS = (
    ("cdn.shopify.com", "Shopify store"),
    ("Shopify.theme", "Shopify store"),
    ("woocommerce", "WooCommerce store"),
    ("static.squarespace.com/universal/scripts-compressed/commerce", "Squarespace store"),
    ("squarespace-commerce", "Squarespace store"),
    ("bigcartel", "Big Cartel store"),
    ("square.site", "Square Online store"),
    ("ecwid", "Ecwid store"),
    ("wix-ecommerce", "Wix store"),
    ("snipcart", "Snipcart store"),
)
"""Text in a page's HTML that shows which store platform it runs on: (needle, platform name)."""


def detect_store_platform(html: str) -> str | None:
    """Recognize the e-commerce platform a page runs on.

    Args:
        html: Page HTML.

    Returns:
        Store platform name, or None.
    """
    lowered = (html or "").lower()
    for needle, name in STORE_FINGERPRINTS:
        if needle.lower() in lowered:
            return name
    return None


def is_shopify(html: str) -> bool:
    """Check whether a page belongs to a Shopify store.

    Args:
        html: Page HTML.

    Returns:
        True for Shopify pages.
    """
    return detect_store_platform(html) == "Shopify store"


GIFT_ITEM = re.compile(r"\bgift[ -]?(card|certificate|voucher|subscription|membership)s?\b|\be-?gift\b", re.IGNORECASE)
"""Product names that are gifts in themselves: gift cards, certificates, subscriptions."""
SHOPIFY_ADDONS = re.compile(
    r"shipping protection|route (package|protection)|insurance|gift wrap|"
    r"\btip\b|donation to|custom order|deposit|sample|test product|do not (buy|purchase)",
    re.IGNORECASE,
)
"""Shopify products that are add-ons to an order (shipping protection, tips), not gifts."""
SHOPIFY_CURRENCY = re.compile(r'Shopify\.currency\s*=\s*\{\s*"active"\s*:\s*"([A-Z]{3})"')
"""The store's currency in a Shopify page's script."""


def shopify_currency(html: str) -> str:
    """Read a Shopify store's currency from one of its pages.

    Args:
        html: A store page's HTML.

    Returns:
        ISO code such as ``USD``, or an empty string.
    """
    match = SHOPIFY_CURRENCY.search(html or "")
    return match.group(1) if match else ""


def _shopify_available(product: dict) -> bool:
    """Tell whether any variant of a Shopify product can be bought.

    Args:
        product: One product from ``products.json``.

    Returns:
        False when every variant is marked unavailable.
    """
    variants = [v for v in product.get("variants") or [] if isinstance(v, dict)]
    flags = [v.get("available") for v in variants if "available" in v]
    return not flags or any(flags)


def shopify_kind(product_type: str) -> str:
    """Say what kind of thing a Shopify product is, from its product type.

    Stores sell trainings ("In Person Training"), books ("Booklet") and
    tickets as well as physical goods.

    Args:
        product_type: The product's type, as the store set it.

    Returns:
        The kind; a physical shop item when the type says nothing else.
    """
    return next((kind for kind, pattern in SHOPIFY_TYPES if pattern.search(product_type or "")), KIND_SHOP)


def _shopify_price(variants: object, currency: str) -> str:
    """Price a Shopify product from its variants: "from" the lowest when they differ.

    A gift card sold in $10, $25 and $50 values is "from 10.00 USD".

    Args:
        variants: The product's ``variants`` list.
        currency: The store's currency code, when known.

    Returns:
        The price text, or an empty string.
    """
    amounts = []
    for variant in variants if isinstance(variants, list) else []:
        try:
            amounts.append(float(variant.get("price", "")))
        except (AttributeError, TypeError, ValueError):
            continue
    if not amounts:
        return ""
    price = format_price(f"{min(amounts):.2f}", currency)
    return f"from {price}" if max(amounts) > min(amounts) and price != "Free" else price


def signals_from_shopify_products(store_url: str, payload: dict, limit: int = 15, currency: str = "") -> list[Signal]:
    """Summarize a Shopify ``/products.json`` response.

    Gift cards (Shopify's gift-card product type, or a title naming one)
    come first; then up to ``limit`` other products that can be bought.
    Shipping protection, tips, deposits and similar add-ons, free items and
    sold-out products are left out.

    Args:
        store_url: Store origin, e.g. ``https://shop.example.org``.
        payload: Parsed ``products.json``.
        limit: Maximum non-gift products to report.
        currency: The store's currency code, when known.

    Returns:
        One signal per reported product.
    """
    products = payload.get("products", []) if isinstance(payload, dict) else []
    gifts: list[Signal] = []
    others: list[Signal] = []
    for product in products:
        if not isinstance(product, dict) or not _shopify_available(product):
            continue
        title = squash(str(product.get("title", "")))[:120]
        product_type = str(product.get("product_type", ""))
        price = _shopify_price(product.get("variants"), currency)
        is_gift = product_type.lower().replace("_", " ") == "gift card" or bool(GIFT_ITEM.search(title))
        if not title or price == "Free" or (not is_gift and SHOPIFY_ADDONS.search(f"{title} {product_type}")):
            continue
        signal = Signal(
            kind=KIND_GIFT if is_gift else shopify_kind(product_type),
            label=f"{'Gift card' if is_gift else 'Product'}: {title}",
            page_url=f"{store_url}/products.json",
            link=f"{store_url}/products/{product.get('handle', '')}",
            price=price,
            snippet=product_type,
            giftable=is_gift,
            method="shopify",
        )
        (gifts if is_gift else others).append(signal)
    return gifts[:5] + others[:limit]


# ---------------------------------------------------------------------------
# YouTube and GitHub
# ---------------------------------------------------------------------------

YT_LINK_RE = re.compile(r'"url":"(https?:[^"]+?)"')
"""A link in YouTube's page data."""
YT_REDIRECT_RE = re.compile(r'youtube\.com/redirect\?[^"\s]*?q=([^"&\s]+)')
"""The real address inside a YouTube redirect link."""


def youtube_links(html: str) -> list[str]:
    """Pull external links out of a YouTube channel page's embedded data.

    Args:
        html: Channel page HTML.

    Returns:
        Unique absolute URLs that are not YouTube or Google addresses.
    """
    candidates = [m.replace("\\u0026", "&").replace("\\/", "/") for m in YT_LINK_RE.findall(html or "")]
    candidates += [unquote(m) for m in YT_REDIRECT_RE.findall(html or "")]
    seen, out = set(), []
    for candidate in candidates:
        url = unwrap_redirect(candidate)
        host = host_of(url)
        if not host or host_matches(
            host,
            (
                "youtube.com",
                "google.com",
                "ggpht.com",
                "ytimg.com",
                "gstatic.com",
                "googlevideo.com",
                "youtu.be",
                "schema.org",
                "w3.org",
            ),
        ):
            continue
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


def youtube_has_join(html: str) -> bool:
    """Check whether a YouTube channel offers channel memberships.

    Args:
        html: Channel page HTML.

    Returns:
        True when a Join (sponsor) button is present.
    """
    return '"sponsorButton"' in (html or "") or bool(re.search(r'"text":\s*"Join"', html or ""))


def youtube_channel_aliases(html: str, video: bool = False) -> set:
    """List every address that names the channel a YouTube page belongs to.

    One channel can be saved as ``/@handle``, ``/channel/UC...``,
    ``/c/name`` or ``/name``; all of these are matched so it is read once.

    Args:
        html: Channel page (or, with ``video``, video or playlist page) HTML.
        video: Read the uploader's ids from a video or playlist page.

    Returns:
        Lower-case ``https://www.youtube.com/...`` addresses.
    """
    base = "https://www.youtube.com"
    patterns = (
        ((r'"videoOwnerChannelId":"(UC[\w-]{20,})"', "/channel/{}"), (r'"channelId":"(UC[\w-]{20,})"', "/channel/{}"))
        if video
        else (
            (r'"externalId":"(UC[\w-]{20,})"', "/channel/{}"),
            (r'"vanityChannelUrl":"https?://(?:www\.)?youtube\.com/([^"]+)"', "/{}"),
            (r'<link rel="canonical" href="https://www\.youtube\.com/([^"]+)"', "/{}"),
            (r'"canonicalChannelUrl":"https?://(?:www\.)?youtube\.com/([^"]+)"', "/{}"),
        )
    )
    out = set()
    for pattern, template in patterns:
        match = re.search(pattern, html or "")
        if match:
            out.add((base + template.format(match.group(1))).lower().rstrip("/"))
    return out


def youtube_channel_from_video(html: str) -> str | None:
    """Find the channel address on a YouTube video page.

    Args:
        html: Video page HTML.

    Returns:
        ``https://www.youtube.com/@handle`` or ``/channel/ID`` URL, or None.
    """
    handle = re.search(r'"canonicalBaseUrl":"(/@[^"]+)"', html or "")
    if handle:
        return "https://www.youtube.com" + handle.group(1)
    channel = re.search(r'"channelId":"(UC[\w-]{20,})"', html or "")
    return f"https://www.youtube.com/channel/{channel.group(1)}" if channel else None


FUNDING_KEYS = {
    "github": "https://github.com/sponsors/{}",
    "patreon": "https://www.patreon.com/{}",
    "open_collective": "https://opencollective.com/{}",
    "ko_fi": "https://ko-fi.com/{}",
    "liberapay": "https://liberapay.com/{}",
    "buy_me_a_coffee": "https://buymeacoffee.com/{}",
    "polar": "https://polar.sh/{}",
    "thanks_dev": "https://thanks.dev/{}",
    "tidelift": "https://tidelift.com/funding/github/{}",
    "issuehunt": "https://issuehunt.io/r/{}",
    "lfx_crowdfunding": "https://crowdfunding.lfx.linuxfoundation.org/projects/{}",
    "community_bridge": "https://crowdfunding.lfx.linuxfoundation.org/projects/{}",
    "custom": "{}",
}
"""GitHub FUNDING.yml keys and the address each value goes into."""


def parse_funding_yml(text: str) -> list[str]:
    """Read a GitHub ``FUNDING.yml`` into URLs without a YAML library.

    Handles ``key: value`` and ``key: [a, b]`` forms, which cover the
    documented format.

    Args:
        text: File contents.

    Returns:
        Funding URLs.
    """
    urls: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        template = FUNDING_KEYS.get(key.lower())
        if not template or not value:
            continue
        parts = value.strip("[]").split(",") if value.startswith("[") else [value]
        for item in filter(None, (v.strip(" '\"") for v in parts)):
            custom = key.lower() == "custom" and not item.startswith("http")
            urls.append(template.format("https://" + item if custom else item))
    return urls


def signals_from_funding(repo_url: str, funding_urls: Sequence[str]) -> list[Signal]:
    """Turn funding URLs into signals.

    Args:
        repo_url: Repository the funding file belongs to.
        funding_urls: URLs from :func:`parse_funding_yml`.

    Returns:
        One signal per URL.
    """
    found = []
    for url in funding_urls:
        platform = match_platform(url)
        found.append(
            Signal(
                kind=platform.kind if platform else KIND_SPONSOR,
                label=platform.name if platform else "Funding link",
                page_url=repo_url,
                link=url,
                giftable=platform.giftable if platform else False,
                method="funding",
            )
        )
    return found


def dedupe(signals: Iterable[Signal]) -> list[Signal]:
    """Drop repeated evidence while keeping first-seen order.

    Args:
        signals: Signals, possibly repeated.

    Returns:
        Unique signals.
    """
    seen, out = set(), []
    for signal in signals:
        key = signal.dedupe_key()
        if key not in seen:
            seen.add(key)
            out.append(signal)
    return out


def analyse_page(page_url: str, text: str, links: Iterable[tuple], html: str, own_host: str) -> list[Signal]:
    """Run every page-level detector.

    Args:
        page_url: Final address of the page.
        text: Visible text.
        links: ``(href, anchor_text)`` pairs.
        html: Page HTML.
        own_host: Host of the site being crawled.

    Returns:
        De-duplicated signals, each with the page's title.
    """
    links = list(links)
    meta = extract_meta(html)
    body = main_text(html) or text
    described = " ".join(x for x in (body, meta.get("description", ""), meta.get("og:description", "")) if x)
    signals = (
        signals_from_links(page_url, links, own_host)
        + signals_from_text(page_url, described, action_texts(links, html))
        + signals_from_jsonld(page_url, html)
        + signals_from_meta(page_url, html)
        + items_for_sale(page_url, text, links, html)
        + monetization(page_url, html)
    )
    store = detect_store(page_url, html)
    if store:
        signals.append(store)
    title = page_title(html)
    return [replace(s, page_title=title) for s in cap_per_label(dedupe(signals))]


MIN_MAIN_TEXT = 100
"""Shortest main text trusted over the whole page's text."""


def main_text(html: str) -> str:
    """Return a page's main text, without menus, footers and cookie banners.

    Words such as "Support us" or "Individual Membership" in a site's menu or
    footer appear on every page and offer nothing new. trafilatura keeps the
    page's own content. Phrase rules for body text read this; link, button
    and heading rules still see every link.

    Args:
        html: Page HTML.

    Returns:
        The main text, or an empty string when too little was found to trust.
    """
    if not html:
        return ""
    try:
        extracted = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True)
    except Exception:  # trafilatura can fail on unusual markup; the whole text is the fallback
        return ""
    return extracted if extracted and len(extracted) >= MIN_MAIN_TEXT else ""


COMMERCE_WORDS = re.compile(
    r"\b(add to (cart|bag|basket)|buy|order|in stock|sold out|available|shop|" r"price|checkout|each|set of)\b",
    re.IGNORECASE,
)
"""Words that, with several prices, show a page sells things."""


def items_for_sale(page_url: str, text: str, links: Iterable[tuple], html: str) -> list[Signal]:
    """Notice a page that lists several things with prices, with no shop software.

    Small makers often sell from a plain page ("Blue Tumblers, set of 2,
    $25.00"). Three or more different prices together with shop words count
    as a listing; article pages (dated or marked as articles), donation and
    pricing pages, and help pages do not.

    Args:
        page_url: Page address.
        text: Visible text.
        links: ``(href, anchor)`` pairs (unused; kept for a uniform signature).
        html: Page source.

    Returns:
        One "Items for sale" signal with the price range, or nothing.
    """
    if not is_listing_page(page_url):
        return []
    amounts = []
    for match in PRICE_PATTERN.finditer(text or ""):
        number = re.search(r"\d[\d,]*(?:\.\d+)?", match.group(0))
        if number:
            value = float(number.group(0).replace(",", ""))
            if value > 0 and value not in amounts:
                amounts.append(value)
    if len(amounts) < 3 or not COMMERCE_WORDS.search(text or ""):
        return []
    if re.search(r'og:type"\s+content="article"|"@type"\s*:\s*"(News)?Article|BlogPosting"', html or "", re.IGNORECASE):
        return []
    low, high = min(amounts), max(amounts)
    return [
        Signal(
            kind=KIND_SHOP,
            label="Items for sale",
            page_url=page_url,
            link=page_url,
            price=f"${low:g} to ${high:g}",
            snippet=f"{len(amounts)} prices on this page",
            method="phrase",
        )
    ]


def is_info_page(url: str) -> bool:
    """Tell whether a page is help, documentation or legal text.

    Args:
        url: Page address.

    Returns:
        True for pages such as ``help.x.com/...`` or ``x.com/terms``.
    """
    parsed = urlparse(url)
    return bool(INFO_PAGES.search(f"{parsed.hostname or ''}{parsed.path or '/'}"))


def is_listing_page(url: str) -> bool:
    """Tell whether prices on a page can be things for sale.

    Prices on a donation form are gift amounts, on a pricing page plan
    prices, and in help pages examples; all are reported in other ways.

    Args:
        url: Page address.

    Returns:
        False for donation, pricing, membership and help pages.
    """
    return not NOT_LISTING_PAGES.search(urlparse(url).path or "/") and not is_info_page(url)


TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
"""The document's ``<title>`` element."""
PAGE_TITLE_LIMIT = 120
"""Longest page title kept."""


def page_title(html: str) -> str:
    """Read a page's title: its Open Graph title, else its ``<title>``.

    Args:
        html: Page HTML.

    Returns:
        The title, unescaped and trimmed, or an empty string.
    """
    meta = extract_meta(html)
    title = meta.get("og:title", "")
    if not title:
        match = TITLE_RE.search(html or "")
        title = match.group(1) if match else ""
    return squash(unescape(title))[:PAGE_TITLE_LIMIT]


MONETIZATION_RE = re.compile(
    r'<(?:meta[^>]+name=["\']monetization["\'][^>]+content|link[^>]+rel=["\']monetization'
    r'["\'][^>]+href)=["\']([^"\']+)',
    re.IGNORECASE,
)
"""A Web Monetization tag (the page accepts streaming payments)."""


def monetization(page_url: str, html: str) -> list[Signal]:
    """Notice Web Monetization tags (tips streamed to the site while reading).

    Args:
        page_url: Page address.
        html: Page source.

    Returns:
        One signal, or nothing.
    """
    match = MONETIZATION_RE.search(html or "")
    if not match:
        return []
    return [
        Signal(
            kind=KIND_TIP,
            label="Web Monetization",
            page_url=page_url,
            link=page_url,
            snippet=match.group(1)[:80],
            method="meta",
        )
    ]


def cap_per_label(signals: list[Signal]) -> list[Signal]:
    """Keep at most ``MAX_PER_LABEL`` findings per label and ``MAX_PER_KIND`` per kind.

    Store platforms are reported once.

    A directory page linking to hundreds of apps or events then yields a
    few examples instead of hundreds of rows.

    Args:
        signals: Findings in order of discovery.

    Returns:
        The capped list, order kept.
    """
    counts: dict[str, int] = {}
    out = []
    for signal in signals:
        limit = 1 if signal.label in ONE_PER_ROW_LABELS else MAX_PER_LABEL
        kind_key = f"kind:{signal.kind}"
        if signal.kind == KIND_STATUS:
            out.append(signal)
        elif counts.get(signal.label, 0) < limit and counts.get(kind_key, 0) < MAX_PER_KIND:
            counts[signal.label] = counts.get(signal.label, 0) + 1
            counts[kind_key] = counts.get(kind_key, 0) + 1
            out.append(signal)
    return out


# ---------------------------------------------------------------------------
# Pages downloaded without a browser
# ---------------------------------------------------------------------------

ANCHOR_RE = re.compile(r"<a\b[^>]*?href=[\"']([^\"'#][^\"']*)[\"'][^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)
"""A link and its text, for pages read without the browser."""
HIDDEN_RE = re.compile(r"<(script|style|noscript|template)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
"""Page parts that are never shown: scripts, styles and templates."""
TAG_RE = re.compile(r"<[^>]+>")
"""Any HTML tag."""


def links_from_html(html: str) -> list[tuple]:
    """Extract ``(href, anchor_text)`` pairs from raw HTML.

    Args:
        html: Page source.

    Returns:
        Links in document order; hrefs are left as written (possibly relative).
    """
    return [(unescape(href), squash(TAG_RE.sub(" ", unescape(text)))) for href, text in ANCHOR_RE.findall(html or "")]


def visible_text(html: str) -> str:
    """Approximate a page's visible text from raw HTML.

    Args:
        html: Page source.

    Returns:
        Text without scripts, styles and tags, whitespace collapsed.
    """
    return squash(unescape(TAG_RE.sub(" ", HIDDEN_RE.sub(" ", html or ""))))


APP_SHELL_RE = re.compile(
    r'id=["\'](?:root|app|__next|__nuxt|svelte|main-app)["\']' r"|<noscript[^>]*>[^<]*(?:enable|requires?) javascript",
    re.IGNORECASE,
)
"""Markers of a page that shows nothing until its JavaScript runs."""


def needs_browser(html: str, text: str) -> bool:
    """Tell whether downloaded HTML is an empty shell filled in by JavaScript.

    Args:
        html: Page source.
        text: Its visible text (``visible_text``).

    Returns:
        True when the page has almost no text and looks like a script app.
    """
    return len(text) < 200 and bool(APP_SHELL_RE.search(html or ""))


# ---------------------------------------------------------------------------
# 3D-model designers
# ---------------------------------------------------------------------------


def is_designer_profile(url: str) -> bool:
    """Check whether a URL is a designer profile on a 3D-model site.

    Args:
        url: Absolute URL.

    Returns:
        True for profiles such as ``printables.com/@ana`` or
        ``thangs.com/designer/Ana``.
    """
    if not host_matches(host_of(url), MODEL3D_HOSTS):
        return False
    path = "/" + url.split("://", 1)[-1].split("/", 1)[-1].split("?", 1)[0].split("#", 1)[0]
    return any(re.match(p, path, re.IGNORECASE) for p in DESIGNER_PATH_PATTERNS)


def designer_profile(page_url: str, links: Iterable[tuple]) -> str | None:
    """Find the designer's profile link on a 3D-model page.

    Args:
        page_url: The model page.
        links: ``(href, anchor_text)`` pairs.

    Returns:
        The first profile URL on the same 3D site, or None.
    """
    own = host_of(page_url)
    for href, _ in links:
        url = absolute(page_url, str(href))
        if url and host_of(url) == own and is_designer_profile(url):
            return url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return None


# ---------------------------------------------------------------------------
# Wikipedia
# ---------------------------------------------------------------------------

WIKI_INFOBOX_URL_RE = re.compile(r'class="[^"]*\burl\b[^"]*"[^>]*>\s*<a[^>]+href="(https?://[^"]+)"', re.IGNORECASE)
"""The website in a Wikipedia infobox."""
WIKI_OFFICIAL_RE = re.compile(r'<a[^>]+href="(https?://[^"]+)"[^>]*>\s*Official (?:website|site)\s*</a>', re.IGNORECASE)
"""An "Official website" link on a Wikipedia article."""


def wikipedia_official_site(html: str) -> str | None:
    """Return the official website listed on a Wikipedia article.

    The infobox ``url`` field wins; the "Official website" external link is
    the fallback. Links back to Wikimedia projects are ignored.

    Args:
        html: Article HTML.

    Returns:
        The website URL, or None.
    """
    for pattern in (WIKI_INFOBOX_URL_RE, WIKI_OFFICIAL_RE):
        for match in pattern.finditer(html or ""):
            url = match.group(1).replace("&amp;", "&")
            host = host_of(url)
            if host and not host_matches(host, ("wikipedia.org", "wikimedia.org", "wikidata.org")):
                return url
    return None


__all__ = [
    "analyse_page",
    "dedupe",
    "designer_profile",
    "detect_store_platform",
    "find_price",
    "is_designer_profile",
    "is_shopify",
    "links_from_html",
    "match_platform",
    "needs_browser",
    "parse_funding_yml",
    "signal_for_bookmark",
    "signals_from_funding",
    "signals_from_jsonld",
    "signals_from_links",
    "signals_from_meta",
    "signals_from_shopify_products",
    "signals_from_text",
    "visible_text",
    "wikipedia_official_site",
    "youtube_channel_aliases",
    "youtube_channel_from_video",
    "youtube_has_join",
    "youtube_links",
]
