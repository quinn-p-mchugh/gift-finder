"""Write the results as one SQLite database for browsing with Datasette.

``gift_finds.db`` has three tables:

- ``finds``: one row per gift or support option, with the saved link it came
  from, its kind, price, price band, whether it is giftable or physical, and
  a link to open it. Full-text search covers titles, snippets, sites and
  folders.
- ``saved_links``: one row per saved link, with its status and how many
  finds it has, so you can see what was checked and what failed.
- ``sites``: one row per website or creator.

``metadata.json`` tells Datasette which facets to show and how to sort, so
``datasette gift_finds.db --metadata metadata.json`` opens a ready browser.
``report.html`` shows the same ``finds`` rows in a page that needs nothing
installed (see ``browse_page``).
Nothing is ranked: browsing is done with facets, search and sorting.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from .browse_page import render_browser
from .categories import categorize
from .config import KIND_STATUS, NON_PHYSICAL_KINDS
from .models import Signal, Site, SiteResult
from .owners import site_key
from .prices import parse_price
from .rates import Rates, load_rates
from .tidy import repeat_key, tidy
from .titles import display_title, matched_text, platform_of, trim_snippet

DB_NAME = "gift_finds.db"
"""File name of the results database."""
METADATA_NAME = "metadata.json"
"""File name of Datasette's settings for the database."""
PAGE_NAME = "report.html"
"""File name of the offline browsing page."""
SCOPE_PAGE, SCOPE_SITE, SCOPE_LINK = "saved page", "site-wide", "saved link"
PRICE_BANDS = (
    (0, "Free"),
    (25, "under 25"),
    (50, "25 to 50"),
    (100, "50 to 100"),
    (250, "100 to 250"),
    (float("inf"), "250 and up"),
)
"""Price bands for browsing: (upper limit, name), from cheapest to dearest."""
HOW_FOUND = {
    "link": "link to a platform",
    "phrase": "words on the page",
    "jsonld": "structured data",
    "meta": "page tags",
    "shopify": "store catalogue",
    "bookmark": "the saved link itself",
    "short-link": "short link",
    "model3d": "3D designer profile",
}
"""Plain names for how each find was found, as shown in the reports."""

SCHEMA = """
CREATE TABLE finds (
    id INTEGER PRIMARY KEY,
    title TEXT, label TEXT, kind TEXT, category TEXT, shopify_category TEXT, giftable TEXT, physical TEXT, price TEXT,
    price_amount REAL, price_currency TEXT, price_assumed TEXT, {converted} REAL, price_band TEXT,
    link TEXT, found_on TEXT, snippet TEXT, matched TEXT, platform TEXT, how_found TEXT, scope TEXT,
    site TEXT, site_name TEXT, saved_title TEXT, saved_url TEXT, folder TEXT, tags TEXT, saved TEXT
);
CREATE TABLE rates (
    currency TEXT PRIMARY KEY, per_eur REAL, date TEXT, source TEXT
);
CREATE TABLE saved_links (
    id INTEGER PRIMARY KEY,
    title TEXT, url TEXT, folder TEXT, tags TEXT, saved TEXT, site TEXT,
    status TEXT, finds INTEGER, site_wide_finds INTEGER, note TEXT
);
CREATE TABLE sites (
    site TEXT PRIMARY KEY, status TEXT, saved_links INTEGER, finds INTEGER, kinds TEXT,
    pages_visited INTEGER, note TEXT
);
CREATE VIRTUAL TABLE finds_fts USING fts5(
    title, snippet, site, saved_title, folder, content="finds", content_rowid="id"
);
"""
"""Tables of the results database, with full-text search on finds.

``{converted}`` is the column of prices in the chosen currency (``price_usd``).
"""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def real_signals(result: SiteResult | None) -> list[Signal]:
    """Drop status lines from a result's signals.

    Args:
        result: A result, or None when the row was not checked yet.

    Returns:
        Signals that describe an opportunity, cleaned up by ``tidy``.
    """
    return tidy(s for s in result.signals if s.kind != KIND_STATUS) if result else []


def _yes(flag: bool) -> str:
    """Write a flag so Datasette facets read naturally.

    Args:
        flag: Value.

    Returns:
        ``yes`` or ``no``.
    """
    return "yes" if flag else "no"


def _join(values: Iterable[str], limit: int = 20) -> str:
    """Join unique non-empty values with " | ".

    Args:
        values: Text values.
        limit: Maximum values kept.

    Returns:
        The joined text.
    """
    out: list[str] = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return " | ".join(out[:limit])


def price_band(amount: float | None) -> str:
    """Put an amount, already in the chosen currency, into a band for faceting.

    Args:
        amount: The amount, or None when there is no price or no exchange rate.

    Returns:
        A band name, or ``unknown``.
    """
    if amount is None:
        return "unknown"
    if amount == 0:
        return "Free"
    return next(name for limit, name in PRICE_BANDS[1:] if amount < limit)


def site_name(group: str) -> str:
    """Name a website or creator for people ("saved:patreon.com/ana" becomes "patreon.com/ana").

    Args:
        group: The site key.

    Returns:
        The name.
    """
    return group.split(":", 1)[1] if re.match(r"^[a-z0-9-]+:", group) else group


def price_columns(price: str, site: str, rates: Rates, currency: str) -> dict[str, object]:
    """Read a price as amount and currency, and convert it.

    Args:
        price: The price text.
        site: The site key, for a bare "$".
        rates: Exchange rates.
        currency: The currency prices are converted to.

    Returns:
        ``price_amount``, ``price_currency``, ``price_assumed``, the converted
        column (``price_usd``) and ``price_band``.
    """
    amount = parse_price(price, site_name(site))
    converted = None
    if amount is not None:
        converted = 0.0 if amount.value == 0 else rates.convert(amount.value, amount.currency, currency)
    return {
        "price_amount": amount.value if amount else None,
        "price_currency": amount.currency if amount else "",
        "price_assumed": _yes(bool(amount and amount.assumed)),
        converted_column(currency): round(converted, 2) if converted is not None else None,
        "price_band": price_band(converted),
    }


def converted_column(currency: str) -> str:
    """Name the column of prices converted to a currency.

    Args:
        currency: An ISO code, already checked against the rates.

    Returns:
        ``price_`` plus the code in lower case.
    """
    return f"price_{currency.lower()}"


def group_of(site: Site) -> str:
    """Return the website or creator a row belongs to.

    Args:
        site: A planned row.

    Returns:
        The site key; saved-page rows share their site's key.
    """
    return site_key(site.start_url) if site.source in ("page", "web") else site.key


def _scope(site: Site) -> str:
    """Say where a row's finds come from.

    Args:
        site: A planned row.

    Returns:
        ``saved page``, ``site-wide`` or ``saved link``.
    """
    if site.source == "page":
        return SCOPE_PAGE
    return SCOPE_SITE if site.source == "web" else SCOPE_LINK


# ---------------------------------------------------------------------------
# Building rows
# ---------------------------------------------------------------------------


def find_rows(
    results: dict[str, SiteResult], sites: dict[str, Site], rates: Rates, currency: str
) -> list[dict[str, object]]:
    """List every find once, with the saved links it belongs to.

    Within a website, a find reached from several rows (a shop page linked
    from two saved pages and from the site-wide check) is one row; saved-page
    rows are listed first so the find points at the most specific saved link.
    Each find is filed one level below its kind (``categories``).

    Args:
        results: Results keyed by row key.
        sites: Planned rows keyed by row key.
        rates: Exchange rates.
        currency: The currency prices are converted to.

    Returns:
        Rows for the ``finds`` table.
    """
    rows: OrderedDict[tuple, dict[str, object]] = OrderedDict()
    for site in sorted(sites.values(), key=lambda s: (group_of(s), s.source != "page")):
        marks = site.bookmarks
        for s in real_signals(results.get(site.key)):
            key = (group_of(site), repeat_key(s))
            if key in rows:
                row = rows[key]
                row["saved_url"] = _join([str(row["saved_url"]), *(b.url for b in marks)])
                row["saved_title"] = _join([str(row["saved_title"]), *(b.title for b in marks)])
                continue
            rows[key] = _find_row(s, site, rates, currency)
    found = list(rows.values())
    categorize(found)
    return found


def _find_row(signal: Signal, site: Site, rates: Rates, currency: str) -> dict[str, object]:
    """Build one row of the ``finds`` table.

    Args:
        signal: The find.
        site: The planned row it came from.
        rates: Exchange rates.
        currency: The currency prices are converted to.

    Returns:
        The row.
    """
    marks = site.bookmarks
    group = group_of(site)
    return {
        "title": display_title(signal, site_name(group)),
        "label": signal.label,
        "kind": signal.kind,
        "giftable": _yes(signal.giftable),
        "physical": _yes(signal.kind not in NON_PHYSICAL_KINDS),
        "price": signal.price,
        **price_columns(signal.price, group, rates, currency),
        "link": signal.link or signal.page_url,
        "found_on": signal.page_url,
        "snippet": trim_snippet(signal.snippet),
        "matched": matched_text(signal) if signal.method == "phrase" else "",
        "platform": platform_of(signal),
        "how_found": HOW_FOUND.get(signal.method, signal.method),
        "scope": _scope(site),
        "site": group,
        "site_name": site_name(group),
        "saved_title": _join(b.title for b in marks),
        "saved_url": _join(b.url for b in marks),
        "folder": _join(b.folder for b in marks),
        "tags": _join(t for b in marks for t in b.tags),
        "saved": max((b.created[:10] for b in marks), default=""),
    }


def split_finds(result: SiteResult | None, site_wide: SiteResult | None) -> tuple[list[Signal], list[Signal]]:
    """Separate a saved page's own finds from its site's, without repeats.

    Args:
        result: The saved page's result.
        site_wide: Its site's site-wide result, if any.

    Returns:
        ``(own, site_wide_only)``.
    """
    own, wide = real_signals(result), real_signals(site_wide)
    if result is not None and result.status == "same-as-site":
        return wide, []
    keys = {repeat_key(s) for s in own}
    return own, [s for s in wide if repeat_key(s) not in keys]


def saved_link_rows(results: dict[str, SiteResult], sites: dict[str, Site]) -> list[dict[str, object]]:
    """List every saved link with its status and number of finds.

    Args:
        results: Results keyed by row key.
        sites: Planned rows keyed by row key.

    Returns:
        Rows for the ``saved_links`` table.
    """
    rows = []
    for key, site in sites.items():
        result = results.get(key)
        site_wide = results.get(group_of(site)) if site.source == "page" else None
        own, wide = split_finds(result, site_wide)
        for b in site.bookmarks:
            rows.append(
                {
                    "title": b.title,
                    "url": b.url,
                    "folder": b.folder,
                    "tags": ", ".join(b.tags),
                    "saved": b.created[:10],
                    "site": group_of(site),
                    "status": result.status if result else "not checked yet",
                    "finds": len(own),
                    "site_wide_finds": len(wide),
                    "note": result.note if result else "",
                }
            )
    return rows


def site_rows(results: dict[str, SiteResult], sites: dict[str, Site]) -> list[dict[str, object]]:
    """Summarize each website or creator.

    Args:
        results: Results keyed by row key.
        sites: Planned rows keyed by row key.

    Returns:
        Rows for the ``sites`` table.
    """
    groups: OrderedDict[str, list[Site]] = OrderedDict()
    for site in sites.values():
        groups.setdefault(group_of(site), []).append(site)
    rows = []
    for group, members in groups.items():
        found = [results[s.key] for s in members if s.key in results]
        signals = list({repeat_key(s): s for r in found for s in real_signals(r)}.values())
        main = results.get(group) or (found[0] if found else None)
        rows.append(
            {
                "site": group,
                "status": main.status if main else "not checked yet",
                "saved_links": sum(len(s.bookmarks) for s in members),
                "finds": len(signals),
                "kinds": _join(s.kind for s in signals),
                "pages_visited": sum(len(r.pages_visited) for r in found),
                "note": _join((r.note for r in found), 3),
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _insert(db: sqlite3.Connection, table: str, rows: Sequence[Mapping[str, object]]) -> None:
    """Insert dictionaries into a table.

    Args:
        db: Open database.
        table: Table name.
        rows: Rows with the table's column names as keys.
    """
    if not rows:
        return
    columns = list(rows[0])
    db.executemany(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
        [tuple(r[c] for c in columns) for r in rows],
    )


def metadata(rates: Rates, currency: str) -> dict:
    """Describe the database for Datasette: titles, facets, sorting, help text.

    Args:
        rates: The exchange rates used.
        currency: The currency prices were converted to.

    Returns:
        Datasette metadata.
    """
    converted = converted_column(currency)
    return {
        "title": "gift-finder results",
        "description": "Gifts and ways to support the people and organizations you saved. "
        "Filter with the facets, search, or sort any column; nothing is ranked.",
        "databases": {
            "gift_finds": {
                "tables": {
                    "finds": {
                        "description": "One row per gift or support option found.",
                        "facets": [
                            "kind",
                            "category",
                            "giftable",
                            "physical",
                            "price_band",
                            "folder",
                            "platform",
                            "how_found",
                        ],
                        "sort_desc": "saved",
                        "label_column": "title",
                        "size": 50,
                        "fts_table": "finds_fts",
                        "fts_pk": "id",
                        "columns": {
                            "category": "What it is, one level below its kind. Products follow Shopify's "
                            "Standard Product Taxonomy, two levels deep.",
                            "shopify_category": "The product's full Shopify category, when it is a product.",
                            "giftable": "The page offers buying it for someone else (gift card, gift membership).",
                            "physical": "no = digital, membership, course, event or other non-physical option.",
                            "scope": "saved page: found on or from that page; site-wide: from the site's home, "
                            "shop or support pages; saved link: the saved link itself is the option.",
                            "saved": "When you saved the link.",
                            "price_amount": "The lowest amount in the price, in its own currency.",
                            "price_currency": "The price's currency (ISO code).",
                            "price_assumed": 'yes = the page wrote a bare "$", read as US dollars '
                            "(or the dollar of the site's country domain).",
                            converted: f"The price in {currency}, approximately, at the European Central Bank's "
                            f"reference rates for {rates.date}.",
                            "price_band": f"Price range in {currency}.",
                            "label": "The platform or rule that found it, as gift-finder names it.",
                            "matched": "The words on the page that made it a find.",
                            "platform": "The platform or store the find is on, if any.",
                        },
                    },
                    "saved_links": {
                        "description": "Every saved link and what happened when it was checked.",
                        "facets": ["status", "folder"],
                        "sort_desc": "saved",
                        "label_column": "title",
                    },
                    "sites": {
                        "description": "One row per website or creator.",
                        "facets": ["status"],
                        "sort_desc": "finds",
                    },
                    "rates": {
                        "description": f"Units of each currency per euro on {rates.date}. {rates.source}.",
                    },
                    "finds_fts": {"hidden": True},
                }
            }
        },
    }


def _write_database(out_dir: Path, tables: dict[str, list[dict[str, object]]], currency: str) -> Path:
    """Write the tables to ``gift_finds.db`` through a temporary file.

    An open Datasette never sees a half-written database. On Windows, where
    Datasette may hold the old file open, a new file name is used instead.

    Args:
        out_dir: Output folder.
        tables: Rows for each table.
        currency: The currency of the converted price column.

    Returns:
        The database's path.
    """
    db_path, temp_path = out_dir / DB_NAME, out_dir / (DB_NAME + ".tmp")
    temp_path.unlink(missing_ok=True)
    with sqlite3.connect(temp_path) as db:
        db.executescript(SCHEMA.format(converted=converted_column(currency)))
        for table, rows in tables.items():
            _insert(db, table, rows)
        db.execute("INSERT INTO finds_fts(finds_fts) VALUES ('rebuild')")
    db.close()
    try:
        temp_path.replace(db_path)
    except PermissionError:  # Windows: Datasette still has the old file open
        db_path = out_dir / f"gift_finds-{int(time.time())}.db"
        temp_path.replace(db_path)
    return db_path


def write_reports(
    out_dir: Path,
    results: dict[str, SiteResult],
    sites: dict[str, Site],
    rates: Rates | None = None,
    currency: str = "USD",
) -> dict[str, Path]:
    """Write ``gift_finds.db``, its Datasette ``metadata.json`` and ``report.html``.

    The database is rebuilt from scratch each time (results.jsonl is the
    source of truth), via a temporary file so an open Datasette never sees
    a half-written database.

    Args:
        out_dir: Folder for the outputs.
        results: Results keyed by row key.
        sites: Planned rows keyed by row key (crawled and known without crawling).
        rates: Exchange rates; the copy bundled with CurrencyConverter when not given.
        currency: The currency prices are converted to (an ISO code with a rate).

    Returns:
        Paths written, keyed by ``database``, ``metadata`` and ``report``.

    Raises:
        ValueError: When there is no exchange rate for ``currency``.
    """
    rates = rates or load_rates(offline=True)
    if currency not in rates.per_eur:
        raise ValueError(f"No exchange rate for {currency}; choose one of {', '.join(rates.per_eur)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    finds = find_rows(results, sites, rates, currency)
    links = saved_link_rows(results, sites)
    tables = {
        "finds": finds,
        "saved_links": links,
        "sites": site_rows(results, sites),
        "rates": [
            {"currency": c, "per_eur": r, "date": rates.date, "source": rates.source} for c, r in rates.per_eur.items()
        ],
    }
    db_path = _write_database(out_dir, tables, currency)
    meta_path = out_dir / METADATA_NAME
    meta_path.write_text(json.dumps(metadata(rates, currency), indent=2), encoding="utf-8")
    page_path = out_dir / PAGE_NAME
    page_path.write_text(render_browser(finds, len(links), rates, currency), encoding="utf-8")
    return {"database": db_path, "metadata": meta_path, "report": page_path}


def read_rows(db_path: Path, table: str) -> list[dict[str, object]]:
    """Read a table back as dictionaries (used by tests and scripts).

    Args:
        db_path: The database.
        table: Table name.

    Returns:
        Rows.
    """
    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(f"SELECT * FROM {table}")]
