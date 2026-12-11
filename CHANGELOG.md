# Changelog

All notable changes, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## 5.0.0 (unreleased)

### Changed

- The startup estimate and the progress line give times as "45 min", "1 hr, 5 min", or "1 day, 3 hr, 12 min" instead of a count of hours or minutes.
- In the **What it is** filter, rows keep a space for the ▸ button only when a row beside them has one. A list with nothing to open now lines up with its search box and the other filters, and labels still line up wherever a ▸ shows, as in a tree view.
- A run that was stopped and continued no longer opens pages again that finished rows already read. Those pages, with their finds and the links worth following, are saved to a new `pages.jsonl` and reused, as in a run that never stopped. Before, a saved page's row could load its site's shop page a second time after a restart. The log now says how many rows an earlier run already crawled, and how many of those failed.

- The **What it is** filter opens into groups. Products are sorted into [Shopify's Standard Product Taxonomy](https://github.com/Shopify/product-taxonomy) (rules in `gift_finder/rules/categories.toml` first, then the model2vec `minishlab/potion-base-8M` embedding model), and other kinds into groups such as "Political campaigns" or "Creator memberships". `gift_finds.db` gains `category` and `shopify_category`. A monthly workflow opens a pull request when Shopify releases a new taxonomy.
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
- `--rules my-rules.toml` replaces `--config settings.json`. A user's rules file now uses the built-in rule files' TOML format and names, and can add to every list, pattern and table in them (platforms, phrases, hosts, shorteners, link words, Shopify types and more), not just four. Unknown names, and keys inside a table that belong outside it, stop the run with a message.
- Saved links on shared hosts (Reddit, Google Docs, Printables, Bookshop and about 80 more) are grouped by owner from the shape of the saved links themselves (`gift_finder/owners.py`), instead of a fixed list of path words that are not names. Several saved links under one name (`old.reddit.com/r/anki`, one Google Doc's edit and view links) are one row; every other link stands alone and only that page is read. On the maintainer's 19,392 bookmarks this ended wrong merges such as 85 Printables contests in one row (`/contest` was taken for an owner), Google searches, Bookshop books, LinkedIn Learning courses and Facebook groups, and kept subreddits and Medium publications together. Exceptions are `[[owner_alias]]` tables in `rules/hosts.toml` or a `--rules` file (`patreon.com/c/ana` is `patreon.com/ana`).
- On shared hosts, an oEmbed or redirect wrapper (`vimeo.com/api/oembed.xml?url=...`) is read as the page it wraps.
- `shared_suffixes` lists only the 21 hosts the Public Suffix List (bundled with tldextract) does not already cover.
- Long functions were split to the limits in CONTRIBUTING.md ("Code style"). `SiteCrawler` now takes a `CrawlShared` with the robots.txt cache, settings and memory, instead of separate arguments.

### Added

- `report.html` can hide its top bar for more room (**Hide top bar**; **Show top bar** or **/** brings it back, and the choice is kept in the browser), and **What it is** has a search box that finds a group by name at any level, opening the groups above it.
- A **Shuffle** button in `report.html` draws a new random order each time it is pressed. Before, the order was drawn once per page load, and choosing "Shuffled" again did nothing.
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

- "Items for sale" finds lost their price range when reports were written; all 298 in the review run showed "No price listed".
- Links to a platform's own subdomains and policy pages (`privacy.patreon.com`, `calendly.com/pages/privacy`) are no longer finds.
- HTML entities in product names are decoded ("Stickers & Bookmark", not "Stickers &amp; Bookmark").
- Snippets no longer start or end mid-word.
- Writing the report no longer crashes with `IndexError` when a snippet is one long word, such as a link's address.
- The README said results are ranked. They are not: finds are browsed with filters.
- Using a browser session before starting it raises a clear error instead of failing on `None`.
- A find with no "how found" value no longer shows empty parentheses ("found on ()") in `report.html`.
- `report.html` only links to web addresses, so a `javascript:` link on a crawled page can never become a clickable link, and such a link is not taken for a support platform.
- When the European Central Bank's file has no rate for one currency (" N/A"), the other currencies are still used instead of falling back to the bundled rates.
- A `--rules` file with a mistake anywhere in it changes nothing, instead of adding the entries before the mistake.
- A crawled page can no longer make gift-finder open an address on the user's own network (a router at `192.168.1.1`, a program on `localhost`) through a link, a redirect, a picture, a frame or a download. Only hosts the user saved may be local (`gift_finder/netguard.py`). Every request the browser makes is now checked through the Chrome DevTools Protocol, which also blocks pictures, video and fonts, in place of a Playwright route that never saw redirects.

### Removed

- The `dev` extra (`pip install -e ".[dev]"`). Development tools are in the `dev` dependency group, installed from `requirements.txt`; see CONTRIBUTING.md, "Setup".
- pyflakes, which ruff covers.
- `KIND_SCORE`, unused since results stopped being ranked.
- `--config` and its JSON settings file (`userconfig.py`); see `--rules` above.
- Unused code: `models.first_or_none` and the browser session kept on `SiteCrawler`, which nothing read.
- `owner_containers` in `rules/hosts.toml`; see the grouping of shared hosts above.

## 4.1.0 and earlier

Not recorded here.
