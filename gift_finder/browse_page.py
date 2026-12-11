"""Render report.html: a self-contained page for browsing finds.

The page reads the same rows as the ``finds`` table in gift_finds.db, so
the two never disagree. It works offline with no external files. Finds are
grouped by site (or shown as one list), filtered with facets that explain
themselves, searched, sorted or shuffled, and shown in any currency.
Nothing is ranked. The page's script and styles live in ``static/browse.js``
and ``static/browse.css``; itemsjs (filters and search) and Floating UI
(placing the filter explanations) are vendored in ``static/vendor/``.
"""

from __future__ import annotations

import html
import json
from importlib import resources

from .config import (
    KIND_BOOK,
    KIND_COURSE,
    KIND_CROWDFUND,
    KIND_DIGITAL,
    KIND_DONATION,
    KIND_EVENT,
    KIND_GIFT,
    KIND_MEMBERSHIP,
    KIND_NEWSLETTER,
    KIND_SERVICE,
    KIND_SHOP,
    KIND_SPONSOR,
    KIND_TIP,
)
from .rates import Rates

FIELDS = (
    "title",
    "kind",
    "category",
    "giftable",
    "physical",
    "price",
    "price_amount",
    "price_currency",
    "price_assumed",
    "link",
    "found_on",
    "snippet",
    "matched",
    "platform",
    "how_found",
    "scope",
    "site",
    "site_name",
    "saved_title",
    "saved_url",
    "folder",
    "saved",
)
"""Columns of the finds table copied into the page."""
VENDOR = ("vendor/itemsjs.umd.js", "vendor/floating-ui.core.umd.min.js", "vendor/floating-ui.dom.umd.min.js")
"""Vendored libraries built into the page, in load order."""
SORTS = (
    ("saved", "Newest saved first"),
    ("site", "Site A to Z"),
    ("title", "Name A to Z"),
    ("low", "Price: low to high"),
    ("high", "Price: high to low"),
    ("shuffle", "Shuffled"),
)
"""Sort choices: (value used by browse.js, label)."""

KIND_HELP = {
    KIND_GIFT: "Something the site sells as a gift: a gift card, gift certificate or gift membership.",
    KIND_MEMBERSHIP: "A membership, subscription or paid plan that gives ongoing access.",
    KIND_COURSE: "A course, class or workshop, online or in person.",
    KIND_EVENT: "Tickets to an event, a trip, a market or a pass.",
    KIND_SERVICE: "Coaching, commissions, appointments or another service you book.",
    KIND_DIGITAL: "A game, app, template, download or other digital item.",
    KIND_BOOK: "A book by the person or organization, or a shop selling it.",
    KIND_SHOP: (
        "A physical item, or a shop that sells them: merch, prints, mugs, clothing. "
        "Items are grouped by Shopify's product categories."
    ),
    KIND_CROWDFUND: "A crowdfunding campaign you can back.",
    KIND_TIP: "A one-off tip, such as Ko-fi or Buy Me a Coffee.",
    KIND_SPONSOR: "A recurring sponsorship, such as GitHub Sponsors or Open Collective.",
    KIND_DONATION: "A donation. Some organizations can send a card saying it was given in someone's name.",
    KIND_NEWSLETTER: "A newsletter platform. Many are free; some offer paid or gift subscriptions.",
}
"""Plain-language meaning of each kind, shown in the filter's explanation."""

FACETS: tuple[dict[str, object], ...] = (
    {
        "key": "kind",
        "title": "What it is",
        "open": True,
        "tree": True,
        "about": "The type of thing you could buy, give or join. Press ▸ next to a type to see what is in it; "
        "products are sorted into Shopify's product categories. Ticking a group inside a type shows only "
        "that group. Type in the search box to find a group by name, at any level, such as mugs.",
        "values": KIND_HELP,
    },
    {
        "key": "giftable",
        "title": "Can be given as a gift",
        "open": True,
        "about": "Whether the site itself offers to sell it as a gift. Many other finds still make good gifts; "
        "this only marks the ones that say so.",
        "labels": {"yes": "Yes, sold as a gift", "no": "Not marked as a gift"},
        "values": {
            "yes": "The page offers a gift card, a gift subscription or a way to buy it for someone else.",
            "no": "The page does not say it can be bought as a gift. It may still be possible.",
        },
    },
    {
        "key": "physical",
        "title": "Physical or not",
        "about": "Whether the find is a thing that gets shipped or handed over.",
        "labels": {"yes": "Physical item", "no": "Not physical"},
        "values": {
            "yes": "Merch, prints, books and other things you hold.",
            "no": "Memberships, courses, events, digital items, tips and donations.",
        },
    },
    {
        "key": "folder",
        "title": "Your folder",
        "about": "The bookmark folder or Raindrop collection you saved the link in.",
        "multi": True,
    },
    {
        "key": "site_name",
        "title": "Site or creator",
        "about": "The website, creator or item the find belongs to. A creator on a shared site, such as "
        "a Patreon page, is listed by its own address.",
    },
    {
        "key": "platform",
        "title": "Platform",
        "more": True,
        "about": "The service a find is on, such as Patreon, Ko-fi or a Shopify store. Finds read from the "
        "page's own words have no platform.",
    },
    {
        "key": "how_found",
        "title": "How it was found",
        "more": True,
        "about": "What gift-finder noticed. Some ways are surer than others.",
        "values": {
            "link to a platform": "The page links to a support or shopping platform. Usually reliable.",
            "store catalogue": "Read from the site's Shopify product list. Reliable, with prices.",
            "structured data": "The page describes a product or event in data meant for search engines. Reliable.",
            "page tags": "The page's hidden tags name a product or a store. Fairly reliable.",
            "words on the page": 'Words such as "gift card" or "become a member". Worth a look before '
            "you rely on it.",
            "the saved link itself": "The link you saved is itself a support or shop page.",
            "short link": "A shortened link (bit.ly and similar) that leads to a platform.",
            "3D designer profile": "The designer behind a saved 3D model, with their tip or shop links.",
        },
    },
    {
        "key": "scope",
        "title": "Where it was found",
        "more": True,
        "about": "How close the find is to the link you saved.",
        "labels": {
            "saved page": "On or near the page you saved",
            "site-wide": "Elsewhere on the site",
            "saved link": "The saved link itself",
        },
        "values": {
            "saved page": "On the page you saved, or a page it links to.",
            "site-wide": "On the site's home, shop or support pages.",
            "saved link": "The link you saved is the option itself, such as a Patreon page.",
        },
    },
)
"""Filters in the side panel, in display order, with plain-language explanations.

``labels`` renames stored values for people; ``values`` explains each one;
``more`` puts a filter under "More filters"; ``multi`` marks values joined
with " | " (a find saved in several folders).
"""

PRICE_HELP = {
    "about": "The price shown on the page, converted to the currency you picked at the European Central "
    "Bank's daily reference rates. Converted prices are approximate.",
    "values": {
        "Free": "Listed as free.",
        "No price listed": "No price was found. Many memberships, donations and events still cost money.",
        "Assumed dollars": 'The page wrote a bare "$". gift-finder reads it as US dollars, or as the dollar '
        "of the site's country (Canada, Australia) when its address says so.",
    },
}
"""Explanation of the price filter."""


def _static(name: str) -> str:
    """Read a file from ``gift_finder/static/``.

    Args:
        name: Path inside ``static/``.

    Returns:
        Its text.
    """
    return resources.files("gift_finder").joinpath(f"static/{name}").read_text("utf-8")


def _json_for_script(value: object) -> str:
    """Serialize data for an inline ``<script type="application/json">`` block.

    Args:
        value: JSON-compatible data.

    Returns:
        JSON text that cannot close the script element early.
    """
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def _data_block(element_id: str, value: object) -> str:
    """Wrap data in an inline JSON script element.

    Args:
        element_id: The element's id, read by browse.js.
        value: JSON-compatible data.

    Returns:
        The element.
    """
    return f"<script id={element_id} type=application/json>{_json_for_script(value)}</script>"


def _header(intro: str) -> str:
    """Build the page header: search, view, currency, sorting, shuffling, the shortlist, and hiding it.

    Args:
        intro: Escaped summary shown until the script runs.

    Returns:
        HTML.
    """
    sorts = "".join(f"<option value={value}>{label}</option>" for value, label in SORTS)
    return (
        "<header class=top><div class=bar>"
        "<h1>gift-finder</h1>"
        "<label class=search><span class=vh>Search finds</span>"
        "<input id=q type=search placeholder='Search finds, sites and folders  ( / )' autocomplete=off></label>"
        "<div class=views role=group aria-label='Show finds'>"
        "<button id=view-sites class=seg aria-pressed=true>By site</button>"
        "<button id=view-all class=seg aria-pressed=false>All finds</button></div>"
        "<label class=pick>Prices in <select id=currency></select></label>"
        f"<label class=pick>Sort <select id=sort>{sorts}</select></label>"
        "<button id=reshuffle class=pill>Shuffle</button>"
        "<button id=shortlist-only class=pill aria-pressed=false>★ Shortlist <span id=shortlist-count>0</span>"
        "</button>"
        "</div>"
        f"<div class=status><p id=count role=status aria-live=polite>{intro}</p>"
        "<ul id=chips class=chips aria-label='Filters in use'></ul>"
        "<button id=open-guide class=link-button>How to use this page</button>"
        "<button id=hide-top class=link-button>Hide top bar</button></div></header>"
    )


def _guide() -> str:
    """Build the "How to use this page" dialog.

    Returns:
        HTML.
    """
    return (
        "<dialog id=guide aria-labelledby=guide-title><form method=dialog>"
        "<h2 id=guide-title>How to use this page</h2>"
        "<p>Every find is something you could buy, give or join from a site you saved. Nothing is ranked: "
        "browse, filter and search until something fits the person.</p>"
        "<ul>"
        "<li><b>By site</b> groups finds under the site or creator they belong to. <b>All finds</b> lists "
        "them together.</li>"
        "<li>Tick options in the filters on the left. Options in one filter widen the results (this "
        "<i>or</i> that); different filters narrow them (this <i>and</i> that). The numbers show how many "
        "finds each option would give.</li>"
        "<li>Press <b>i</b> next to a filter to see what it and its options mean.</li>"
        "<li>Press <b>☆ Shortlist</b> on a find to keep it, and <b>Hide</b> to put away finds that are not "
        "useful. Both are kept in this browser only. <b>Copy for Google Sheets</b> copies the shortlist as "
        "rows you can paste.</li>"
        "<li>Prices are converted at the European Central Bank's daily reference rates, so converted "
        "prices are approximate. The page's own price is shown next to them.</li>"
        "<li>Type in the box under <b>What it is</b> to find a group by name, such as mugs or posters.</li>"
        "<li><b>Hide top bar</b> puts away the search and sorting bar for more room. <b>Show top bar</b> "
        "brings it back, and so does pressing <b>/</b> to search.</li>"
        "<li>The page address keeps your filters, so the Back button undoes them and a bookmark "
        "returns to them.</li>"
        "</ul><p id=rates-note></p>"
        "<button class=pill autofocus>Close</button></form></dialog>"
    )


def render_browser(finds: list[dict[str, object]], saved_count: int, rates: Rates, currency: str) -> str:
    """Build the browsing page.

    Args:
        finds: Rows of the ``finds`` table.
        saved_count: Number of saved links in the run.
        rates: Exchange rates, built into the page so it works offline.
        currency: The currency shown until the reader picks another.

    Returns:
        A complete HTML document.
    """
    rows = [{key: row.get(key, "") for key in FIELDS} for row in finds]
    intro = html.escape(f"{len(rows)} finds from {saved_count} saved links")
    settings = {
        "facets": FACETS,
        "price": PRICE_HELP,
        "currency": currency,
        "rates": {"per_eur": rates.per_eur, "date": rates.date, "source": rates.source},
    }
    scripts = "".join(f"<script>{_static(path)}</script>" for path in (*VENDOR, "browse.js"))
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<meta name=color-scheme content='light dark'>"
        f"<title>gift-finder results</title><style>{_static('browse.css')}</style>"
        f"{_header(intro)}"
        "<main><aside aria-label=Filters><button id=show-top class=pill hidden>Show top bar</button>"
        "<div id=filters></div></aside>"
        "<section aria-label=Finds><div id=results></div>"
        "<button id=more class=pill hidden>Show more</button></section></main>"
        "<div id=tips></div>"
        f"{_guide()}"
        f"{_data_block('data', rows)}{_data_block('settings', settings)}"
        f"{scripts}</html>"
    )
