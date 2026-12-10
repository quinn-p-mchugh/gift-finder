# Changelog

All notable changes, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## 5.0.0 (unreleased)

### Changed

- The **What it is** filter opens into groups. Products are sorted into [Shopify's Standard Product Taxonomy](https://github.com/Shopify/product-taxonomy) (rules in `gift_finder/rules/categories.toml` first, then the model2vec `minishlab/potion-base-8M` embedding model), and other kinds into groups such as "Political campaigns" or "Creator memberships". `gift_finds.db` gains `category` and `shopify_category`. A monthly workflow opens a pull request when Shopify releases a new taxonomy.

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
- Products that are not physical items are filed under their real kind by their name, link and store (`[[product_kind]]` in `rules/crawl.toml`): memberships and subscriptions, plans on `/pricing` pages, templates and widgets, gift memberships, donations, screenings, installation services, and signed or bookshop books. On the December 2026 crawl this moved 61 finds out of "Shop / merch (physical)", with none moved wrongly.
- A link's text can give its price ("Support PnP Paradise ($5)"). Prices are written with two decimals.
- New database columns: `label` (the platform or rule that found it), `matched` (the words that matched), `platform`, `site_name`.
- CI runs ruff, ruff format, pydoclint, mypy, the tests under coverage, and pip-audit, on Python 3.11 and 3.13, on every push and every Monday. Actions are pinned to a commit, and Dependabot proposes updates to them.
- `requirements.txt` locks every package CI uses, with hashes.
- A golden file (`tests/golden/finds.json`) holds every find from the end-to-end test's fixture sites. Any change in what is found shows as a diff; `UPDATE_GOLDEN=1` refreshes it.
- Tests that every module constant has a docstring and that no file or report contains an em dash.
- ARCHITECTURE.md, CONTRIBUTING.md and this changelog.

### Fixed

- A snippet that is a single long link (senja.io's Google Play link) no longer stops the report from being written.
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
