# Architecture

How gift-finder works under the hood, from the outside in:

- **Level 1, context:** gift-finder in its world.
- **Level 2, containers:** the program, the browser it drives, and the files it writes.
- **Level 3, components:** the Python modules and what each does.
- **Level 4, code:** the data types every stage passes along.
- **A run, step by step:** what happens between `gift-finder links.txt` and `report.html`.

The levels follow the [C4 model](https://c4model.com/). Each diagram has a text explanation under it, so nothing here depends on seeing the picture.

## Level 1: context

```mermaid
flowchart LR
    accTitle: Level 1, gift-finder in its world
    accDescr: A person gives gift-finder links from a file, Raindrop.io or a browser. gift-finder visits the websites behind those links, reading robots.txt first, and gives the person a page and a database of finds to browse.

    person(["Person looking for gifts"])
    gf["gift-finder<br/>command-line program"]
    sources[("Bookmarks<br/>URL list, Raindrop.io,<br/>browser bookmarks")]
    web[("The websites<br/>behind the links")]

    person -- "runs, with links" --> gf
    sources -- "saved links" --> gf
    gf -- "reads robots.txt, then pages" --> web
    gf -- "report.html, gift_finds.db" --> person

    classDef default fill:#ffffff,stroke:#1b64be,color:#191919
    classDef store fill:#eef4fc,stroke:#1b64be,color:#191919
    class sources,web store
```

A person runs gift-finder with their saved links: a text file of URLs, a Raindrop.io export or account, or a browser's bookmarks. gift-finder visits the websites behind the links, respecting robots.txt and each site's terms, and writes what can be bought, given or joined. The person browses the finds; nothing is ranked.

## Level 2: containers

```mermaid
flowchart LR
    accTitle: Level 2, the parts of a run
    accDescr: The gift-finder program reads bookmarks and its rule files, drives a headless Chromium browser through Playwright, and saves each result to results.jsonl as it goes. At the end it writes gift_finds.db, metadata.json and report.html. The person opens report.html in any browser, or the database in Datasette.

    rules[("rules/*.toml<br/>platforms, phrases,<br/>hosts, crawl words")]
    cli["gift_finder<br/>Python package"]
    chromium["Chromium<br/>driven by Playwright"]
    jsonl[("results.jsonl<br/>one line per row,<br/>for resuming")]
    out[("gift_finds.db · metadata.json<br/>report.html")]
    datasette["Datasette<br/>(optional)"]
    browser["Any web browser"]

    rules --> cli
    cli <--> chromium
    cli --> jsonl --> cli
    cli --> out
    out --> datasette
    out --> browser

    classDef default fill:#ffffff,stroke:#1b64be,color:#191919
    classDef store fill:#eef4fc,stroke:#1b64be,color:#191919
    class rules,jsonl,out store
```

- **gift_finder** is the program. It plans which links to visit, crawls them a few at a time, and writes the results.
- **Chromium** loads pages the way a person's browser would, so pages built with JavaScript show their content. Files the browser is not needed for (robots.txt, sitemaps, store catalogues) are downloaded directly.
- **results.jsonl** gets one line per finished row as soon as it is done. A run stopped with Ctrl+C, or by a crash, continues from there next time.
- **pages.jsonl** gets the pages each finished row read (finds, and only the links a reusing row would follow). A continued run loads it, so it opens no page an unbroken run would have reused.
- **gift_finds.db, metadata.json and report.html** are rebuilt from results.jsonl at the end of each run (or with `--report-only`). `report.html` works offline in any browser; the database opens in [Datasette](https://datasette.io) for SQL and CSV export.

## Level 3: components

One module per job, in the order a run uses them:

```mermaid
flowchart TB
    accTitle: Level 3, the modules of gift_finder
    accDescr: Read turns inputs into bookmarks. Plan groups them into rows and sets aside the ones that need no crawl. Crawl visits each row's pages with the browser and reads them for finds, using the rule files. Report writes the database and the browsing page from the saved results.

    subgraph read["1 · Read"]
        direction LR
        sources["sources.py<br/>what each input is"] --> readers["inputs.py · files<br/>browsers.py · browser bookmarks<br/>raindrop_api.py · Raindrop.io"]
    end

    subgraph plan["2 · Plan"]
        planpy["plan.py<br/>rows, routes, no-crawl links,<br/>polite order"]
    end

    subgraph crawl["3 · Crawl"]
        direction LR
        clipy["cli.py<br/>workers, limits, Ctrl+C"] --> crawler["crawler.py<br/>one row: which pages,<br/>in what order"]
        crawler --> browser["browser.py<br/>load pages, download files"]
        crawler --> detect["detect.py<br/>read a page for finds"]
        crawler --> robots["robots.py<br/>robots.txt"]
        browser --> netguard["netguard.py<br/>no local addresses"]
        crawler --> memory["memory.py<br/>pages already read this run"]
        clipy --> storage["storage.py<br/>results.jsonl, pages.jsonl"]
    end

    subgraph report["4 · Report"]
        direction LR
        tidy["tidy.py<br/>clean up finds"] --> reportpy["report.py<br/>gift_finds.db, metadata.json<br/>titles.py · names<br/>prices.py + rates.py · currency<br/>categories.py · groups"] --> page["browse_page.py + static/<br/>report.html"]
    end

    config[("config.py + rules/*.toml<br/>kinds, platforms, phrases,<br/>hosts, crawl words")]
    urls["urls.py<br/>address helpers"]

    read --> plan --> crawl --> report
    config -. "rules" .-> plan
    config -. "rules" .-> crawl
    urls -. "used by all" .-> crawl

    classDef default fill:#ffffff,stroke:#1b64be,color:#191919
    classDef store fill:#eef4fc,stroke:#1b64be,color:#191919
    class config store
```

1. **Read.** `sources.py` decides what each input is (an address, a file, standard input) and hands it to a reader. `inputs.py` reads URL lists, Raindrop CSV exports and browser HTML or JSON exports. `browsers.py` finds and reads installed browsers' bookmark files. `raindrop_api.py` reads a Raindrop.io account. Everything becomes a list of `Bookmark`s, without repeats.
2. **Plan.** `plan.py` turns bookmarks into rows. A saved page gets its own row, plus one shared site-wide row for its website. On hosts many people share, `owners.py` first learns who owns each saved link from the shape of all the saved links: a folder whose links mostly lead to different places (`/r/`, `/contest/`) is a hub, and a hub's child with several saved links under it is an owner (`/r/anki`); any other link stands alone and is read as a single item. Links that are themselves a way to pay (a Patreon page) are reported without a crawl, as are links to sites whose terms forbid bots. Videos, repositories, 3D models and Wikipedia articles get routes of their own. Rows are ordered so neighbours are on different domains, which keeps every worker busy while each domain gets one visit at a time.
3. **Crawl.** `cli.py` runs a few rows at once, one per domain, and saves each result as it finishes. `crawler.py` crawls one row: it opens the start page, then the most promising links within the page budget, and asks `detect.py` what each page offers. `browser.py` loads pages in Chromium; `robots.py` is asked first. `browser.py` pauses every request a page makes, redirects included, through the Chrome DevTools Protocol, and `netguard.py` refuses any address on the user's own network that is not a saved host (Playwright's routes never see redirects, so they cannot do this). `memory.py` remembers every page read in the run, so no page is loaded twice.
4. **Report.** `tidy.py` cleans each site's finds: links to a platform's own pages, phrase finds the current rules no longer make, text repeated on every page and the same product found several ways. `titles.py` names each find (the product, the link text or the matched words). `prices.py` reads each price as an amount and currency with price-parser, and `rates.py` gets the European Central Bank's rates through CurrencyConverter. `categories.py` files each find in a group below its kind: products into Shopify's Standard Product Taxonomy (bundled in `data/shopify_categories.txt`), by the rules in `rules/categories.toml` and then by meaning with a small model2vec embedding model, and other finds by their platform or wording. It never changes a find's kind, which `detect.py` and `tidy.py` set; README.md, "How finds are grouped", explains why Shopify's taxonomy is used for shop items only. `report.py` turns the result into rows for `gift_finds.db` and writes Datasette's `metadata.json`. `browse_page.py` writes `report.html` from the same rows, with the script and styles in `static/` and the vendored itemsjs and Floating UI in `static/vendor/`. Because the clean-up happens here, `--report-only` improves results saved by an older version.

`config.py` loads the rules from `rules/*.toml` once, at start. On a page, `detect.py` reads body-text phrases from the page's main text only, which trafilatura separates from menus and footers. `robots.py` reads robots.txt with Protego, and `urls.py` finds a host's registrable domain in the Public Suffix List with tldextract. `config.add_rules` adds a user's own rules from `--rules` files to the same lists and patterns, in place, so every module sees them. `urls.py` holds the address helpers everything shares: canonical forms, site keys, unwrapping redirects.

## Level 4: code

The data types, in `models.py` unless noted:

| Type | What it is | Made by | Used by |
|---|---|---|---|
| `Bookmark` | A saved link: address, title, folder, tags, date saved | readers | `plan.py`, `report.py` |
| `Site` | One row to crawl: key, start page, its bookmarks, and `source` (`web`, `page`, `item`, `youtube`, `youtube-video`, `github`, `model3d`, `designer`, `wikipedia`) | `plan.py` | `crawler.py` |
| `CrawlPlan` (`plan.py`) | Rows to crawl, rows known without crawling, and counts of skipped links | `plan.build_plan` | `cli.py` |
| `PageResult` | One loaded page: final address, status, text, links, HTML, error | `browser.py` | `crawler.py`, `detect.py` |
| `Signal` | One find: kind, label, page, link, price, snippet, giftable, how found, page title | `detect.py` | `crawler.py`, `report.py` |
| `SiteResult` | A finished row: status, pages visited, finds, note | `crawler.py` | `storage.py`, `report.py` |
| `RunMemory` (`memory.py`) | What the run already did: pages read, short links resolved, stores checked, sites found dead | `cli.py` | `crawler.py` |
| `CrawlShared` (`crawler.py`) | What every row shares: browser session, robots.txt cache, settings, memory | `crawler.crawl_site` | `SiteCrawler` |

## A run, step by step

For `gift-finder links.txt`:

1. `cli.main` reads the options and the bookmarks. A bad file stops the run with a message, before any page is opened.
2. `plan.build_plan` makes the rows. `cli.select_sites` drops the rows `results.jsonl` already has, unless `--retry-failed` asks for failed ones again, and the log says how many were skipped. `storage.PageStore` loads the pages those finished rows read from `pages.jsonl` into the run's memory; pages of rows being crawled again are left out, so those rows read them afresh.
3. The time estimate is printed. Ctrl+C now finishes the rows in progress and saves them; a second Ctrl+C stops at once.
4. Workers take rows off the queue. A saved-page row waits for its site-wide row, so the home page and shop pages are read once and reused.
5. For each row, `SiteCrawler` reads robots.txt, opens the start page, reads the sitemap, and follows the most promising links, best first, until `--max-pages` pages are used. Pages another row already read cost nothing. It also resolves short links, opens link-in-bio pages, and reads a Shopify store's catalogue when it finds one.
6. On each page, `detect.analyse_page` collects finds from platform links, structured data (JSON-LD), page tags, store platforms and the phrase rules.
7. Each finished row is appended to `results.jsonl`, and the pages it read to `pages.jsonl`.
8. At the end, the day's exchange rates are downloaded (or the bundled copy is used with `--offline-rates` or without a connection), and `report.write_reports` cleans the saved results and builds `gift_finds.db`, `metadata.json` and `report.html` from them, then swaps them in place of the old files.
