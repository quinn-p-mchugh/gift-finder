# Changelog

All notable changes, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## 5.0.0 (unreleased)

### Changed

- From a review of 1,200 real results: card titles that only named a kind ("Shopify store", "Items for sale", "Donate", "App Store") now say whose offer it is, from the page's title, the creator in the link (`patreon.com/projectoutfox` gives "Projectoutfox"), the app name in the address, or the site's name. Finds keep their page's title (new `page_title` field; empty in older results). Matched words that stop mid-phrase are finished ("Give the gift of Lights on the Lake").
- Narrower rules from the same review: "Commissions" no longer matches government bodies ("Labor Commission") or affiliate offers; "Paid subscription" no longer matches "founding member"; "guided tour" in body text and "eGift card" in contest rules and feature lists no longer count. Words on help, documentation and legal pages, and "Items for sale" on donation and pricing pages, are left out. On the review run this took 3,639 finds to 3,296.
- On gift guides only the site's own offers count; other sellers' listings go (pleasurepie.org's guides had 32 Etsy listings by others). Links Substack adds to recommended writers and commenters' profiles go, and links to one item in several languages are one find.
- Articles are not followed for gift words in their titles ("Gift giving revisited"), Substack posts (`/p/`) and year-only archives (`/2005/...`) count as articles, and gift guides are read last, so the page budget goes to shops and support pages.
- `report.html` is redesigned for browsing. Finds are grouped by site (or listed together with **All finds**), with clearer cards, removable chips for the filters in use, filters kept in the page address (Back undoes one), plain-language filter names, less-used filters under **More filters**, a "How to use this page" guide, and dark mode that follows the system setting.
- Each filter has an **i** button that opens an explanation of the filter and each of its options in plain words, next to the filter (a native popover, placed with Floating UI), not in a dialog that would cover the options.
- Finds have specific titles: the product or event name, the link's text, or the words that matched ("Buy the book"), instead of the rule that found them ("Book").
- Filters and search in `report.html` use itemsjs, and robots.txt is read with Protego (RFC 9309 wildcards and longest match). Registrable domains come from the Public Suffix List (tldextract).
- Narrower phrase rules, from a review of 200 real results: trips and tours ("Product Tour", a "Retreat Program Supervisor" job, trip insurance), registration ("Forum Registration", an email address), merch ("Remove poster image"), paid plans ("Storage Plan (pdf)"), courses ("Garage/Workshop") and support ("Support us in demanding...") no longer count. Tag and category links are not followed as offers.
- Body-text phrase rules read a page's main text only (trafilatura), so words in menus and footers ("Support Us", "Individual Membership") no longer count on every page.
- Needs Python 3.11 or newer, for the standard library's TOML reader.
- The platforms, phrases, host lists and crawl words moved from `config.py` into TOML files in `gift_finder/rules/`, so a missed find can often be fixed without changing code. CONTRIBUTING.md has a table of which file fixes which symptom. The rules themselves are unchanged: a test compared every loaded value with the old ones.
- `report.html` shows when a link was saved as "Saved Dec 4, 2026" instead of "saved 2026-12-04".
- The report page's script and styles moved to `gift_finder/static/`, as normal files. `report.html` still has them built in and works offline.
- A settings file's phrases accept `"links_only": true`, like the built-in rules. Settings files and rule files are read by the same code.
- Long functions were split to the limits in CONTRIBUTING.md ("Code style"). `SiteCrawler` now takes a `CrawlShared` with the session, robots.txt cache, settings and memory, instead of five separate arguments.

### Added

- Currency conversion. Prices are read as amount and currency (price-parser) and converted at the European Central Bank's daily reference rates (CurrencyConverter, downloaded each run, with a bundled copy for offline use). `report.html` has a **Prices in** picker that also changes the price filter; `gift_finds.db` gains `price_amount`, `price_currency`, `price_assumed`, `price_usd` (or the `--currency` chosen) and a `rates` table. New options: `--currency`, `--offline-rates`.
- Price filter with minimum and maximum boxes, bands in the chosen currency, "Free" and "No price listed".
- Shortlist and Hide in `report.html`, kept in the browser. The shortlist can be shown alone, copied as rows for Google Sheets, or downloaded as CSV.
- Clean-up when reports are written (`gift_finder/tidy.py`), so `--report-only` improves results saved earlier: links to a platform's own pages (Substack footers, referral links to a home page), text repeated on every page of a site, the same product found in a store catalogue, structured data and page tags, unpriced "products" that are a site's home page, discounts read as prices, and phrase finds the current rules no longer make. On the 200-link review run this took 626 finds to 482.
- Shopify products are filed by product type (trainings as courses, booklets as books), and gift cards sold in several values are priced "from" the lowest.
- A link's text can give its price ("Support PnP Paradise ($5)"). Prices are written with two decimals.
- New database columns: `label` (the platform or rule that found it), `matched` (the words that matched), `platform`, `site_name`.
- CI runs ruff, ruff format, pydoclint, mypy, the tests under coverage, and pip-audit, on Python 3.11 and 3.13, on every push and every Monday. Actions are pinned to a commit, and Dependabot proposes updates to them.
- `requirements.txt` locks every package CI uses, with hashes.
- A golden file (`tests/golden/finds.json`) holds every find from the end-to-end test's fixture sites. Any change in what is found shows as a diff; `UPDATE_GOLDEN=1` refreshes it.
- Tests that every module constant has a docstring and that no file or report contains an em dash.
- ARCHITECTURE.md, CONTRIBUTING.md and this changelog.

### Fixed

- "Items for sale" finds lost their price range when reports were written; all 298 in the review run showed "No price listed".
- Links to a platform's own subdomains and policy pages (`privacy.patreon.com`, `calendly.com/pages/privacy`) are no longer finds.
- Writing reports no longer fails on a find whose snippet is one long address (a link whose text is its URL).
- HTML entities in product names are decoded ("Stickers & Bookmark", not "Stickers &amp; Bookmark").
- Snippets no longer start or end mid-word.
- The README said results are ranked. They are not: finds are browsed with filters.
- Using a browser session before starting it raises a clear error instead of failing on `None`.
- A find with no "how found" value no longer shows empty parentheses ("found on ()") in `report.html`.

### Removed

- The `dev` extra (`pip install -e ".[dev]"`). Development tools are in the `dev` dependency group, installed from `requirements.txt`; see CONTRIBUTING.md, "Setup".
- pyflakes, which ruff covers.
- `KIND_SCORE`, unused since results stopped being ranked.

## 4.1.0 and earlier

Not recorded here.
