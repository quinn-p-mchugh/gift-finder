"""Clean up finds before they are reported.

This runs when the reports are written, so results saved by an older
version improve too, with ``--report-only`` and no new crawl:

- Links to a platform's own pages (a Substack footer's "Terms of Use") go,
  and so do unpriced "products" that are a site's home page.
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
from urllib.parse import urlparse

from .config import KIND_GIFT, KIND_SHOP, PHRASE_RULES, PRODUCT_KINDS, ProductKindRule
from .detect import find_price, format_price, is_platform_site_page, match_platform, shopify_kind, squash
from .models import Signal
from .urls import canonical

PRODUCT_METHODS = ("shopify", "jsonld", "meta")
"""Detectors that describe one product or event, best first."""
LINK_METHODS = ("link", "short-link")
"""Detectors that report a link to a platform."""
NUMERIC_PRICE = re.compile(r"^(from )?(\d+(?:\.\d+)?) ([A-Z]{3})$")
"""A price written by a detector as number and code ("10.0 GBP")."""
REPEAT_MIN_LENGTH = 40
"""Snippets shorter than this are link texts, not page text, and are not merged as repeats."""


def tidy(signals: Iterable[Signal]) -> list[Signal]:
    """Apply every clean-up to one site's finds.

    Args:
        signals: Finds, without status lines.

    Returns:
        The finds worth reporting, in their original order.
    """
    kept = [s for s in signals if not _platform_page(s) and not _unpriced_home_product(s) and _still_matches(s)]
    kept = [_with_clean_price(_reclassified(s)) for s in kept]
    return _without_repeats(_merge_products(kept))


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
    if signal.method == "phrase" and signal.price:
        price = find_price(signal.snippet)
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
    the same find wherever it appears; anything else is keyed as before.

    Args:
        signal: A find.

    Returns:
        The key.
    """
    if signal.method == "phrase" and len(signal.snippet) >= REPEAT_MIN_LENGTH:
        return (signal.kind, signal.label, squash(signal.snippet).lower())
    return signal.dedupe_key()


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
