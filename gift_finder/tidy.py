"""Clean up finds before they are reported.

This runs when the reports are written, so results saved by an older
version improve too, with ``--report-only`` and no new crawl:

- Links to a platform's own pages (a Substack footer's "Terms of Use") go,
  and so do unpriced "products" that are a site's home page.
- Words on help, documentation and legal pages go ("redeem a gift card"),
  and so do price lists on donation and pricing pages.
- Links a Substack shows to other writers (its recommendations and
  commenters' profiles) go.
- On gift guides, only the site's own offers count; links to other sellers'
  products go.
- Links to one item in several languages or spellings
  (``/app/280720?l=german``, ``/app/280720/Imagine_Earth``) are one find.
- HTML entities in names are decoded ("Stickers &amp; Bookmark").
- Finds made by a phrase rule that has since been narrowed go.
- Text repeated on every page of a site (a menu's "Make a Donation") is one find.
- Shopify products are filed by their product type (a "Booklet" is a book).
- The same product found in a store catalogue, structured data and page tags
  is one find, and a gift or merch phrase about that product's page goes.
- Discounts ("Save up to $2,000") are not prices; a link's text can give
  its price ("Support us ($5)"); prices get two decimals.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlparse

from .config import GUIDE_PAGES, KIND_GIFT, KIND_SHOP, PHRASE_RULES, PRODUCT_KINDS, ProductKindRule
from .detect import (
    find_price,
    format_price,
    is_citation,
    is_info_page,
    is_listing_page,
    is_platform_site_page,
    match_platform,
    shopify_kind,
    squash,
)
from .models import Signal
from .owners import site_key
from .urls import brand_token, canonical, host_of, same_site

PRODUCT_METHODS = ("shopify", "jsonld", "meta")
"""Detectors that describe one product or event, best first."""
LINK_METHODS = ("link", "short-link")
"""Detectors that report a link to a platform."""
NUMERIC_PRICE = re.compile(r"^(from )?(\d+(?:\.\d+)?) ([A-Z]{3})$")
"""A price written by a detector as number and code ("10.0 GBP")."""
REPEAT_MIN_LENGTH = 40
"""Snippets shorter than this are link texts, not page text, and are not merged as repeats."""
LISTING_LABEL = "Items for sale"
"""Label of the finds made from several prices on one page."""
RECOMMENDATION_LINK = re.compile(r"[?&]utm_(source=homepage_recommendations|content=comment_metadata)\b", re.IGNORECASE)
"""Tracking that Substack adds to links to other writers it recommends, and to commenters."""
LANGUAGE_PARAMS = frozenset({"l", "lang", "hl", "language", "locale"})
"""Query keys that only pick the language of the same page."""
ID_SEGMENT = re.compile(r"^(id)?\d{3,}$", re.IGNORECASE)
"""A path segment that is an item's number; anything after it is a spelling of its name."""


def tidy(signals: Iterable[Signal]) -> list[Signal]:
    """Apply every clean-up to one site's finds.

    Args:
        signals: Finds, without status lines.

    Returns:
        The finds worth reporting, in their original order.
    """
    kept = [_unescaped(s) for s in signals]
    kept = [s for s in kept if _is_offer(s)]
    kept = _without_recommendations(_own_offers_on_guides(kept))
    kept = [_with_clean_price(_reclassified(s)) for s in kept]
    return _without_repeats(_merge_products(kept))


def _is_offer(signal: Signal) -> bool:
    """Apply the clean-ups that look at one find alone.

    Args:
        signal: A find.

    Returns:
        False for platform pages, links to posts and profiles, unpriced
        home-page products, phrase finds the rules no longer make, and words
        on help or pricing pages.
    """
    if _platform_page(signal) or _unpriced_home_product(signal) or not _still_matches(signal):
        return False
    if signal.method in LINK_METHODS and is_citation(signal.link, signal.snippet):
        return False
    if signal.method != "phrase":
        return True
    if is_info_page(signal.page_url):
        return False
    return signal.label != LISTING_LABEL or is_listing_page(signal.page_url)


def _unescaped(signal: Signal) -> Signal:
    """Decode HTML entities left in a find's name, snippet or page title.

    Args:
        signal: A find.

    Returns:
        The find with plain text.
    """
    if "&" not in signal.label + signal.snippet + signal.page_title:
        return signal
    return replace(
        signal, label=unescape(signal.label), snippet=unescape(signal.snippet), page_title=unescape(signal.page_title)
    )


def _without_recommendations(signals: list[Signal]) -> list[Signal]:
    """Drop links to other writers that a Substack recommends, and to commenters.

    Substack lists each recommended publication twice, once with tracking
    and once without, so every link to a recommended host goes.

    Args:
        signals: One site's finds.

    Returns:
        The finds without recommendation links.
    """
    recommended = {host_of(s.link) for s in signals if s.method in LINK_METHODS and RECOMMENDATION_LINK.search(s.link)}
    return [s for s in signals if not (s.method in LINK_METHODS and host_of(s.link) in recommended)]


def is_guide_page(url: str) -> bool:
    """Tell whether a page is a gift guide or a list of picks.

    Args:
        url: Page address.

    Returns:
        True for addresses such as ``/holiday-gift-guide.html`` or ``/lists/``.
    """
    return bool(GUIDE_PAGES.search(urlparse(url).path or "/"))


def _own_offers_on_guides(signals: list[Signal]) -> list[Signal]:
    """Keep only a site's own offers on its gift guides.

    A gift guide names other people's products. A link from it still counts
    when it goes to the site itself, to a shop the site links to from other
    pages, or to an address carrying the site's name
    (``patreon.com/girlonthenet`` from girlonthenet.com); structured product
    data describes the page itself and counts too. Phrase finds there describe other people's
    products and go.

    Args:
        signals: One site's finds.

    Returns:
        The finds without other people's products.
    """
    owners = {site_key(s.link) for s in signals if s.method in LINK_METHODS and not is_guide_page(s.page_url)}
    return [s for s in signals if not is_guide_page(s.page_url) or _own_offer(s, owners)]


def _own_offer(signal: Signal, owners: set[str]) -> bool:
    """Tell whether a find on a gift guide is the site's own offer.

    Args:
        signal: A find on a gift guide.
        owners: Owners of the platform links found on the site's other pages.

    Returns:
        True for structured product data and for links to the site or its own shops.
    """
    if signal.method in PRODUCT_METHODS:
        return True
    if signal.method not in LINK_METHODS:
        return False
    page_host = host_of(signal.page_url)
    if site_key(signal.link) in owners or same_site(host_of(signal.link), page_host):
        return True
    token = brand_token(page_host)
    return bool(token) and token in re.sub(r"[^a-z0-9]", "", signal.link.lower())


def _platform_page(signal: Signal) -> bool:
    """Tell whether a link find points at the platform's own pages.

    Args:
        signal: A find.

    Returns:
        True for links such as substack.com/tos.
    """
    if signal.method not in LINK_METHODS or not signal.link:
        return False
    platform = match_platform(signal.link)
    return bool(platform and is_platform_site_page(signal.link, platform))


def _unpriced_home_product(signal: Signal) -> bool:
    """Tell whether a find is a product with no price that is the site's home page itself.

    Software companies describe their whole site as a product for search
    engines ("90+ Website Widgets"); that is not something to give.

    Args:
        signal: A find.

    Returns:
        True for such a find.
    """
    if signal.method not in ("jsonld", "meta") or signal.price or signal.label.endswith(" store"):
        return False  # "Shopify store" says the site has a shop, which is worth knowing
    return urlparse(signal.link or signal.page_url).path in ("", "/")


def _still_matches(signal: Signal) -> bool:
    """Check a phrase find against the current phrase rules.

    Args:
        signal: A find.

    Returns:
        False only for a phrase find whose label's rules no longer match its text.
    """
    if signal.method != "phrase":
        return True
    rules = [r for r in PHRASE_RULES if r.label == signal.label]
    if not rules:
        return True
    text = signal.snippet
    return any(r.pattern.search(text) and (not r.action_only or len(text) <= 80) for r in rules)


def _reclassified(signal: Signal) -> Signal:
    """File a product that is not a physical item under its real kind.

    A Shopify product's type says first ("Booklet", "Training"); then the
    ``product_kind`` rules read its name, link and host.

    Args:
        signal: A find.

    Returns:
        The find, with a better kind when one is known.
    """
    if signal.kind != KIND_SHOP or signal.method not in PRODUCT_METHODS or not signal.label.startswith("Product: "):
        return signal
    kind = shopify_kind(signal.snippet) if signal.method == "shopify" else KIND_SHOP
    if kind == KIND_SHOP:
        name = signal.label.removeprefix("Product: ")
        kind = next(
            (r.kind for r in PRODUCT_KINDS if _product_rule_matches(r, name, signal.link or signal.page_url)), kind
        )
    return replace(signal, kind=kind)


def _product_rule_matches(rule: ProductKindRule, name: str, link: str) -> bool:
    """Tell whether a ``product_kind`` rule matches a product.

    Args:
        rule: The rule.
        name: The product's name.
        link: The link to the product.

    Returns:
        True when every part the rule has matches and ``unless`` does not.
    """
    parsed = urlparse(link)
    checks = ((rule.name, name), (rule.link, parsed.path), (rule.host, parsed.hostname or ""))
    if any(pattern is not None and not pattern.search(text) for pattern, text in checks):
        return False
    return rule.unless is None or not rule.unless.search(name)


def _with_clean_price(signal: Signal) -> Signal:
    """Clean a find's price: no discounts, prices from link texts, two decimals.

    Args:
        signal: A find.

    Returns:
        The find with a clean price.
    """
    if signal.method == "phrase" and signal.price and signal.price in signal.snippet:
        price = find_price(signal.snippet)  # the price came from the snippet: read it again
    elif signal.method in LINK_METHODS and not signal.price:
        price = find_price(signal.snippet)  # "Support PnP Paradise ($5)"
    else:
        price = signal.price
    match = NUMERIC_PRICE.match(price or "")
    if match:
        price = f"{match.group(1) or ''}{format_price(match.group(2), match.group(3))}"
    return signal if price == signal.price else replace(signal, price=price)


def _product_key(signal: Signal) -> str:
    """Key a product find by its page, ignoring letter case and tracking parameters.

    Args:
        signal: A find.

    Returns:
        The key.
    """
    return canonical(signal.link or signal.page_url).lower()


def _better(current: Signal, candidate: Signal) -> Signal:
    """Choose between two finds for the same product, keeping a price.

    A specific kind (course, book, gift) beats a plain shop item, then the
    store catalogue beats structured data, which beats page tags.

    Args:
        current: The find kept so far.
        candidate: Another find for the same page.

    Returns:
        The better find.
    """
    best, other = (candidate, current) if _rank(candidate) < _rank(current) else (current, candidate)
    return replace(best, price=best.price or other.price, giftable=best.giftable or other.giftable)


def _rank(signal: Signal) -> tuple[bool, int]:
    """Order product finds: specific kinds first, then by detector.

    Args:
        signal: A product find.

    Returns:
        A sort key; lower is better.
    """
    return (signal.kind == KIND_SHOP, PRODUCT_METHODS.index(signal.method))


def _merge_products(signals: list[Signal]) -> list[Signal]:
    """Keep one find per product page, and drop gift or merch phrases about a product page.

    Args:
        signals: Finds.

    Returns:
        Finds without product repeats.
    """
    products: dict[str, Signal] = {}
    for s in signals:
        if s.method in PRODUCT_METHODS:
            key = _product_key(s)
            products[key] = _better(products[key], s) if key in products else s
    kept: list[Signal] = []
    placed: set[str] = set()
    for s in signals:
        key = _product_key(s)
        if s.method in PRODUCT_METHODS:
            if key not in placed:
                placed.add(key)
                kept.append(products[key])
        elif not (s.method == "phrase" and s.kind in (KIND_GIFT, KIND_SHOP) and key in products):
            kept.append(s)  # a gift or merch phrase about a listed product adds nothing
    return kept


def repeat_key(signal: Signal) -> tuple:
    """Key a find so the same text found on several pages counts once.

    Page text (a snippet of 40 characters or more) found by the same rule is
    the same find wherever it appears; a link is keyed by the item it opens;
    anything else is keyed as before.

    Args:
        signal: A find.

    Returns:
        The key.
    """
    if signal.method == "phrase" and len(signal.snippet) >= REPEAT_MIN_LENGTH:
        return (signal.kind, signal.label, squash(signal.snippet).lower())
    if signal.method in LINK_METHODS and signal.link:
        return (signal.kind, signal.label, item_key(signal.link))
    return signal.dedupe_key()


def item_key(url: str) -> str:
    """Key a link by the item it opens, whatever its language or spelling.

    ``store.steampowered.com/app/280720/Imagine_Earth/?l=german`` and
    ``store.steampowered.com/app/280720`` open the same game.

    Args:
        url: The link.

    Returns:
        The key: lower-case address without language parameters, cut after
        an item number.
    """
    parsed = urlparse(url)
    segments = [p for p in parsed.path.split("/") if p]
    for index, segment in enumerate(segments):
        if ID_SEGMENT.match(segment):
            segments = segments[: index + 1]
            break
    query = urlencode([(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in LANGUAGE_PARAMS])
    rebuilt = parsed._replace(path="/" + "/".join(segments), query=query).geturl()
    return canonical(rebuilt).lower()


def _without_repeats(signals: list[Signal]) -> list[Signal]:
    """Drop finds already seen under the same repeat key.

    Args:
        signals: Finds.

    Returns:
        First occurrences only.
    """
    seen: set[tuple] = set()
    out = []
    for s in signals:
        key = repeat_key(s)
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out
