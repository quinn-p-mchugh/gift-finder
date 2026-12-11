# gift-finder

Find gifts and ways to support the people and organizations you bookmark.

Give gift-finder some links: a list of URLs, a Raindrop.io export or account,
or your browser's bookmarks. It visits each site with a real browser and
reports what you could buy, give or join: gift cards and gift memberships,
memberships and subscriptions, courses and workshops, tickets, coaching,
digital products, shops, books, tips, donations and sponsorships. Nothing
is ranked: you browse the finds with filters and search.

## Install

```bash
pipx install git+https://github.com/quinn-p-mchugh/gift-finder   # or: pip install .
python3 -m playwright install chromium
```

Python 3.11 or newer. The first report downloads a small embedding model
(about 30 MB, once) that sorts products into categories; see
[How finds are grouped](#how-finds-are-grouped).

## Give it links

```bash
gift-finder https://example.org https://another.example   # URLs or bare domains
gift-finder links.txt                                      # one URL per line, # comments ok
cat links.txt | gift-finder -                              # standard input
```

### Raindrop.io

Either export a CSV (Settings > Backups) and pass the file:

```bash
gift-finder Raindrop.io-Export.csv
```

or read your account through the API. Create an app at
<https://app.raindrop.io/settings/integrations>, copy its **Test token**, then:

```bash
export RAINDROP_TOKEN=your-test-token
gift-finder --raindrop                                  # everything except Trash
gift-finder --raindrop --raindrop-collection "Makers"   # one collection and its subcollections
```

### Browser bookmarks

gift-finder reads installed browsers directly (it only reads; Firefox's
database is copied first so a running browser is not disturbed):

```bash
gift-finder --browser firefox
gift-finder --browser chrome --browser brave
gift-finder --browser all
```

Supported: `chrome`, `chromium`, `brave`, `edge`, `vivaldi`, `opera`,
`firefox`, `librewolf`, `safari`, on Linux, macOS and Windows. Every
profile found is read. To read one file instead, pass it as an input or
with `--browser-file`: Chromium's `Bookmarks`, Firefox's `places.sqlite`,
or Safari's `Bookmarks.plist` (on macOS, Safari's file needs Full Disk
Access for your terminal). An HTML bookmark export from any browser works
too.

Phone bookmarks: Chrome and Firefox sync mobile bookmarks to their
desktop versions, where gift-finder finds them ("Mobile bookmarks").

All sources can be combined in one run; duplicate links are merged.

## Choose what to check

| Option | What it does |
| --- | --- |
| `--exclude-folder NAME` | Leave out a folder (browser) or collection (Raindrop) and everything under it. Repeatable or comma-separated. A plain name matches at any depth; `A/B` (or `A / B`, as Raindrop writes it) matches that path. Alias `--exclude-collection`. |
| `--only-folder NAME` | Use only these folders or collections. Alias `--only-collection`. |
| `--skip-domains a.com,b.org` | Hosts to leave out |
| `--only-domains a.com` | Crawl only these hosts |
| `--limit 20` | Try a small batch first |

## Crawling

| Option | What it does |
| --- | --- |
| `--concurrency 4` | Sites crawled at once |
| `--per-domain 1` | Sites crawled at once on one domain |
| `--max-pages 5` | Pages opened per saved link, starting from it (see "How each link is checked") |
| `--quick` | 2 pages per saved link, no sitemaps or path probing: roughly twice as fast |
| `--per-site` | One row per website instead of one per saved page |
| `--delay 1` | Seconds between pages on one site |
| `--user-agent "..."` | Send your own user-agent string |
| `--rules my-rules.toml` | Add your own rules, in the built-in rule files' format (see below) |
| `--no-github`, `--no-3d`, `--no-wikipedia`, `--no-short-links`, `--no-youtube-videos`, `--no-sitemap`, `--no-probe`, `--no-link-hubs`, `--no-shopify` | Turn off single features |
| `--headful` | Show the browser |

Before crawling, gift-finder prints a rough time estimate. Large
collections take hours (a 19,000-bookmark export is roughly 25 hours, or 12
with `--quick`), mostly because it visits one site per domain at a time.
Sites with your newest bookmarks are crawled first, so an early stop still
covers what you saved recently.

The crawl saves each site as it finishes. Press Ctrl+C once to stop after
the sites in progress (reports are still written), twice to stop at once.

To continue, run the same command again with the same `--out` folder. Every
row an earlier run finished is skipped, and the log says how many. Pages
those rows read are reused rather than opened again, so a run that was
stopped and continued opens the same pages as one that never stopped. To
crawl everything again, use a new `--out` folder.

`--retry-failed` tries failed sites again; `--report-only` rebuilds the
results without crawling; `--browse` opens them in Datasette when the run
ends.

## How each link is checked

Every saved link is its own row. For a saved page, gift-finder opens that
page, then follows its most promising links on the same site (gift, shop,
membership, ticket, course and support pages first), up to `--max-pages`
pages in total for that link.

Things that belong to the whole website (the home page, the sitemap,
`/shop`-style pages, a Shopify catalogue, link-in-bio pages) are checked
once per website, also within `--max-pages`, and shown in a separate
"site-wide" column on each of that site's rows, so they are not repeated as
if each page had them. Saving a site's home page makes that check the
link's own row.

No page is loaded twice in a run. A saved link that is the site's home page
in another spelling (`http://www.a.org/index.html?utm_source=x` is
`https://a.org/`) or that redirects to it is checked with a lightweight
request first and marked `same-as-site`: its row shows the site-wide finds
and nothing is crawled again. A page another row already read is reused,
and guessed paths like `/shop` are checked with a HEAD request so a guess
that does not exist, or that redirects to a page already read, is never
downloaded.
Creator and item links (a Patreon page, a course, an app, a YouTube video)
are matched to their creator or item and checked once.

## Browsing the results (in `gift_finds/`, or `--out DIR`)

Nothing is ranked: more finds does not make a better gift. Instead every
find can be filtered, searched, sorted or shuffled. The **Shuffle** button
draws a new random order each time you press it.

- `report.html`: open it in any web browser. No install, works offline.
  - Finds are grouped under the site or creator they belong to; **All
    finds** lists them together.
  - Each find's title says what it is and whose it is: the product or
    event name, the link's text, or the words that matched. A title that
    only names a kind ("Shopify store", "Donate") adds the page's title,
    the creator named in the link, or the site's name ("Patreon:
    Projectoutfox").
  - Filters: what it is, price, whether it is sold as a gift, physical or
    not, your folder, site, and (under **More filters**) platform, how it
    was found and where. Each has an **i** button that explains it and its
    options. Filters in use show as chips you can remove, and the page
    address keeps them, so Back undoes a filter and a bookmark returns to it.
  - **What it is** opens into groups: press ▸ next to a type, such as
    "Shop / merch (physical)", to see the groups inside it ("Apparel &
    accessories", then "Clothing"). Only groups with finds are shown.
    Ticking a group shows only that group. The search box under **What
    it is** finds a group by name at any level ("mugs" shows "Home &
    Garden", then each group down to "Mugs").
  - **Hide top bar** puts away the search and sorting bar for more room;
    **Show top bar**, above the filters, brings it back, and so does
    pressing **/** to search. The choice is kept in your browser.
  - **Prices in** shows every price in the currency you pick, converted at
    the European Central Bank's daily reference rates (so approximate), with
    the page's own price next to it. The price filter follows the currency.
  - **☆ Shortlist** keeps finds you like; **Copy for Google Sheets** copies
    them as rows to paste. **Hide** puts away finds that are not useful.
    Both are kept in your browser only.
- `gift_finds.db`: the same finds in SQLite, plus every saved link with its
  status, and a table of sites. Browse it with
  [Datasette](https://datasette.io) for SQL queries, saved filters, and
  CSV/JSON export of any filtered view (for example to paste into a
  spreadsheet):

  ```bash
  python3 -m pip install datasette
  datasette gift_finds/gift_finds.db --metadata gift_finds/metadata.json --open
  ```

  or add `--browse` to the gift-finder command to open it when the run ends.
- `results.jsonl`, `run.log`: raw saved results (used to resume) and the
  full log.
- `pages.jsonl`: the pages finished rows read, with their finds and the links
  worth following, so a continued run does not open them again.

Tables in `gift_finds.db`:

| Table | One row per | Useful columns |
| --- | --- | --- |
| `finds` | gift or support option | title, kind, category, shopify_category, price, price_amount, price_currency, price_usd, price_band, giftable, physical, link, saved_title, folder, saved, platform, how_found, scope |
| `saved_links` | saved link | status, finds, site_wide_finds, note |
| `sites` | website or creator | status, saved_links, finds, pages_visited |
| `rates` | currency | per_eur, date, source |

Prices are converted to US dollars by default (`price_usd`). `--currency EUR`
picks another currency for the database and the page's starting view, and
`--offline-rates` uses the rates bundled with gift-finder instead of
downloading the day's rates. A bare "$" on a page is read as US dollars,
or as the dollar of the site's country (`.ca`, `.au`), and marked
`price_assumed = yes`.

The finds are cleaned up each time the reports are written: links to a
platform's own pages (terms, sign-up), text repeated on every page of a
site, and the same product found several ways each count once or not at
all. Results saved by an older version get the same clean-up with
`--report-only`, without crawling again.

`scope` says where a find came from: `saved page` (on or from that page),
`site-wide` (the site's home, shop or support pages) or `saved link` (the
saved link is itself the option, such as a Patreon page).

Every link you give appears in `saved_links`. A link that was not crawled
has a status saying why: `not-crawled` (the site's terms forbid bots),
`same-as-site` (the link is the site's home page; its finds are the
site-wide ones), `home-missing` (the home page is gone or not a web page,
but the site's other pages are still checked), `skipped` (a feature you
turned off, a host you skipped, or a page with no owner such as a site's
home page), `robots` (robots.txt disallows it), `blocked`, `dead`,
`timeout`, `rate-limited` or `error`. `--retry-failed` retries `blocked`,
`timeout`, `rate-limited` and `error`.

## How finds are grouped

Every find has a **kind** ("Donation", "Shop / merch (physical)") and, under
it, a **group** (`category` in `gift_finds.db`). The **What it is** filter
shows both: press ▸ next to a kind to see its groups.

### Step 1: the kind

The kind comes from how the find was found: the platform (Patreon is a
membership), the words on the link or button ("Donate"), the store's own
product type ("Booklet" is a book), and the `[[product_kind]]` rules in
`gift_finder/rules/crawl.toml` (a product called "Monthly Print & Digital"
is a membership). See [What it looks for](#what-it-looks-for).

### Step 2: the group

The group is picked inside the kind. It never changes the kind: if a find
is filed under the wrong kind, fix step 1, not step 2.

- **Shop items** are sorted into
  [Shopify's Standard Product Taxonomy](https://github.com/Shopify/product-taxonomy),
  an open (MIT) list of about 14,600 product categories that Shopify
  maintains and releases every few months. The report shows the first two
  levels ("Home & garden > Plants"); `shopify_category` keeps the full path.
  1. A rule in `gift_finder/rules/categories.toml` is tried first ("tee"
     or "hoodie" is a clothing top, "sticker" a decorative sticker). Rules
     exist for words the model reads the wrong way.
  2. Otherwise [model2vec](https://github.com/MinishLab/model2vec) with the
     `minishlab/potion-base-8M` model compares the product's name (and the
     store's product type) with the name of every Shopify category, by
     meaning, and picks the closest.
  3. If nothing is close enough, the item is "Other item". A shop found as a
     whole, not one item, is "Whole shop or store".
- **Every other kind** is grouped by the platform or words that found it,
  with the `[[group]]` rules in the same file: ActBlue is "Political
  campaigns", Patreon "Creator memberships". Books use Shopify's names
  ("Books", "Magazines & newspapers").

### Why Shopify's categories are used only for shop items

Shopify's taxonomy lists products. Most kinds are not products, and the
rest do not have useful groups in it:

| Kind | In Shopify's taxonomy |
| --- | --- |
| Donation, Membership, Tip, Sponsorship, Newsletter, Crowdfunding | Not at all |
| Course, Tickets / event, Gift option | One category each ("Online Courses", "Event Tickets", "Gift Cards"), with nothing under it |
| Book | Print, e-book or audiobook, which finds rarely say |
| Coaching / service | By industry (legal, tax, real estate), which finds rarely say |
| Digital product | By subject (AI, antivirus software), which a "Google Play" link does not say |

Sorting by meaning also needs a name to compare. Shop items have one
("Organic Cotton Duvet Cover"); most other finds only have a platform or a
button ("Donate", "Upgrade to Pro"). Their own words are the better guide.

For the same reason, the model never files a shop item in the Shopify
categories that are other kinds here (gift cards, services, software,
online courses, event tickets), that are not physical (podcasts,
printables), or that are not products (add-ons such as warranties and
shipping insurance, and "Uncategorized"). These are listed under `exclude`
in `categories.toml`. A real gift card or course gets its own kind in step
1; a shop item whose name only sounds like one ("Gift Box") must not end up
as "Shop / merch (physical) > Gift cards".

### How well it works

On 107 real products the rules and model filed 98 in the right group, 7 as
"Other item", and 2 in a wrong one. Those examples were also used to write
the rules, so expect more mistakes on new products: in a check of 40 others,
31 were right, 5 "Other item", and 3 or 4 wrong. A wrong group never hides a
find, because it still counts under its kind. Fix one with a rule (see
CONTRIBUTING.md).

The model is downloaded once (about 30 MB) and pinned to one version, so
the same product is always filed the same way. If it cannot be downloaded,
shop items are filed by the rules alone and the rest are "Other item". A
monthly GitHub Action opens a pull request when Shopify releases a new
taxonomy.

## What it looks for

- Links to about 100 support platforms: Patreon, Ko-fi, Buy Me a Coffee,
  Substack, Ghost, Steam, itch.io, Bandcamp, Gumroad, course and ticketing
  platforms, Calendly-style booking, crowdfunding, GitHub Sponsors and more.
  A saved link that is itself one of these is reported without crawling,
  one row per creator, shop or item.
- On hosts many people share (Reddit, Google Docs, Medium, Printables),
  saved links are grouped by owner when several of them sit under one name
  (`old.reddit.com/r/anki`); any other link is its own row, and only that
  page is read.
- Page text: gift cards, gift memberships, tickets, registration, coaching,
  trips, CSA shares, paid plans and similar phrases, with prices.
- Structured data (JSON-LD products, events, courses, books, apps) and
  product tags. Past or cancelled events, sold-out products, free apps and
  product variants are left out.
- Shopify product lists: real gift cards first, then products; shipping
  protection, tips, deposits, free and sold-out items are left out.
- A "product" that is not a physical item is filed under its real kind:
  by the store's product type ("Booklet" is a book), or by its name, link
  and store ("Monthly Print & Digital" is a membership, a page under
  `/pricing` is a plan, "(Signed)" is a book, books from a store named
  "...books" are books unless the name says tee, tote or similar).
- Store platforms (WooCommerce, Squarespace ...) only when a page shows
  products. Links to other people's articles (a Substack post a blog
  quotes) are not counted as ways to support the blog; affiliate redirect
  links are unwrapped to the real shop.
- Wishlists and registries (Amazon, Throne, Zola ...) linked from a site,
  gifts made in someone's honor, gift wrapping, commissions, bookable
  appointments, subscription boxes, recurring prices ("$5/month"), "Buy
  now" buttons, pop-up markets, and plain pages that list several priced
  items without shop software.
- The owner's shops on other hosts named after the site
  (`remnote.com` to `remnote.myspreadshop.com`). Careers, login, account
  and help-desk pages are never followed.
- Sitemaps, likely pages (`/shop`, `/membership`, `/gift-cards`,
  `/coaching` ...), the owner's other subdomains (`join.example.org`),
  link-in-bio pages and short links (bit.ly and others).
- YouTube channels (channel memberships and linked sites); videos, shorts
  and playlists are resolved to their channel, once per channel.
- Course, app-store, book and similar item pages (edX, Coursera, Udemy,
  Google Play, Firefox add-ons, Goodreads ...): each saved page is its own
  row and only that page is read.
- GitHub `FUNDING.yml` files and Sponsors pages.
- Saved 3D models (Printables, MakerWorld, Thangs, Cults, Thingiverse,
  MyMiniFactory), resolved to the designer once per designer.
- Wikipedia articles, resolved to the official website.
- Wayback Machine and AMP cache links, checked against the live site.
- What it leaves out: words on help, documentation and legal pages ("redeem
  a gift card"), price lists on donation and pricing pages, other people's
  products on a site's gift guides (its own shops still count), the writers
  a Substack recommends, commenters' profiles, and the same item linked in
  several languages. Articles about gifts are not followed, and gift guides
  are read last.

## Being a good visitor

- robots.txt is followed for every request, under the agent name
  `gift-finder`. As the robots standard (RFC 9309) says, a robots.txt that
  answers with an error such as 403 or 404 means there are no rules. Site owners can opt out with
  `User-agent: gift-finder` / `Disallow: /`.
- The browser's user agent ends in `gift-finder/<version>` so owners can
  see who is visiting.
- One site per domain at a time by default, with a delay between pages.
- Sites whose terms of use explicitly forbid bots or automated collection
  are never requested. Saved links to them are reported from the URL alone
  (for example, a saved Amazon product is listed as a giftable item).
  Currently: Amazon, LinkedIn, Facebook, Instagram and X. Their terms are
  linked in each row's note.

## Your own network stays private

A crawled page is written by someone else, so its links are not trusted.
gift-finder never opens an address on your own network (your router at
`192.168.1.1`, a program on `localhost`, a `.local` printer) unless you
saved a link to that host yourself. This covers links, redirects (every
hop), pictures, frames, and downloads such as robots.txt. A refused page
says "Local network address, not opened".

## Your own rules

`--rules my-rules.toml` adds rules of your own to the built-in ones, without
changing gift-finder. The file uses the same names and format as the
built-in rule files in
[`gift_finder/rules/`](gift_finder/rules/), so you can copy any entry from
them. Everything in it is added: nothing built in is removed.

```toml
# Plain lists and patterns come first. After a [[table]] header, a line
# belongs to that table.
skip = ["intranet.example.org"]          # hosts never crawled
shorteners = ["go.example"]              # short links to follow
follow_strong = '\bpatronage\b'          # link words worth opening first

[[platform]]
match = "tipjar.example"                 # a host, or host/path
name = "Tip Jar"
kind = "tip"
giftable = false

[[phrase]]
label = "Gift adoption"
kind = "gift"
pattern = '\bgift an adoption\b'        # a regular expression, case ignored
links_only = false                       # true: only link, button and heading text

[[owner_alias]]
host = "patreon.com"                     # on a shared host, /c/ana is
strip = "c"                              # just another spelling of /ana

[shopify_types]
book = '\bchapbooks?\b'                 # Shopify product types that are books
```

Kinds: `gift`, `membership`, `digital`, `course`, `event`, `shop`, `book`,
`tip`, `donation`, `sponsor`, `crowdfund`, `newsletter`, `service`.
Platforms, phrases and Shopify types you add are tried before the built-in
ones. `--rules` can be given more than once. A name the rule files do not
use stops the run with a message listing the names that work.

To change the built-in rules for everyone, see
[CONTRIBUTING.md](CONTRIBUTING.md#fixing-a-find-without-code).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, the checks CI runs, and
which file to edit when a find is missing or wrong.
[ARCHITECTURE.md](ARCHITECTURE.md) explains the modules and a run step by
step, and [CHANGELOG.md](CHANGELOG.md) lists what changed.

## License

MIT
