"""End-to-end test: real Chromium against local fixture sites.

Skipped automatically when Playwright or Chromium is unavailable.
"""

import csv
import json
import socket
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from gift_finder.cli import main  # noqa: E402

PAGES = {
    # Site 1: a creator with a shop, a sitemap-only membership page and Shopify.
    ("127.0.0.2", "/"): (
        "text/html",
        "<html><head><script src='https://cdn.shopify.com/x.js'></script>"
        "</head><body><h1>Maker Studio</h1><a href='/shop'>Shop</a> "
        "<a href='/private/support'>Support</a> "
        "<a href='https://www.patreon.com/maker'>Patreon</a> "
        "<a href='http://127.0.0.7:{port}/abc'>Tickets</a> "
        "<a href='http://127.0.0.12:{port}/maker'>Links</a></body></html>",
    ),
    # A link-in-bio page (127.0.0.12 is treated as Linktree) linked from two rows.
    ("127.0.0.12", "/maker"): ("text/html", "<html><body><a href='https://ko-fi.com/maker'>Ko-fi</a>" "</body></html>"),
    ("127.0.0.2", "/shop"): (
        "text/html",
        "<html><body>Gift cards available. Workshops $45 per class."
        "<a href='http://127.0.0.12:{port}/maker'>All my links</a>"
        "<a href='http://127.0.0.7:{port}/abc'>Tickets</a>"
        "<a href='/download.zip'>zip</a></body></html>",
    ),
    ("127.0.0.2", "/robots.txt"): (
        "text/plain",
        "User-agent: *\nDisallow: /private\n" "Sitemap: http://127.0.0.2:{port}/sitemap.xml\n",
    ),
    ("127.0.0.2", "/sitemap.xml"): (
        "application/xml",
        "<urlset><url><loc>http://127.0.0.2:{port}/membership"
        "</loc></url><url><loc>http://127.0.0.2:{port}/blog/post</loc></url></urlset>",
    ),
    ("127.0.0.2", "/membership"): (
        "text/html",
        "<html><body>Become a member: annual membership $60/year." "</body></html>",
    ),
    ("127.0.0.2", "/products.json"): (
        "application/json",
        json.dumps(
            {
                "products": [
                    {"title": "Gift Card", "handle": "gift-card", "variants": [{"price": "25.00"}]},
                    {"title": "Sticker", "handle": "sticker", "variants": [{"price": "3.00"}]},
                ]
            }
        ),
    ),
    ("127.0.0.2", "/download.zip"): ("application/zip", "PK"),
    # Site 2: a bot wall.
    ("127.0.0.3", "/"): (
        "text/html",
        "<html><head><title>Just a moment...</title></head>" "<body>Checking your browser</body></html>",
    ),
    # Site 3: an org with JSON-LD events and a donate page found by probing.
    ("127.0.0.4", "/"): (
        "text/html",
        "<html><body><h1>Org</h1><script type='application/ld+json'>"
        '{"@type":"Event","name":"Winter Dance","offers":{"price":15,'
        '"priceCurrency":"USD"}}</script></body></html>',
    ),
    # Short link (127.0.0.7 is treated as bit.ly) to an unknown ticket seller.
    ("127.0.0.8", "/buy"): ("text/html", "<html><body>Checkout</body></html>"),
    # A club whose membership page lives on another subdomain.
    ("club.localhost", "/"): (
        "text/html",
        "<html><body><h1>Club</h1>" "<a href='http://join.club.localhost:{port}/'>Membership</a></body></html>",
    ),
    ("join.club.localhost", "/"): ("text/html", "<html><body>Become a member today.</body></html>"),
    # Two saved 3D models by one designer (127.0.0.9 is treated as Printables).
    ("127.0.0.9", "/model/1-axolotl"): (
        "text/html",
        "<html><body>Axolotl <a href='/@maker'>maker</a>" "</body></html>",
    ),
    ("127.0.0.9", "/model/2-dragon"): ("text/html", "<html><body>Dragon <a href='/@maker'>maker</a>" "</body></html>"),
    ("127.0.0.9", "/@maker"): (
        "text/html",
        "<html><body>Tip the designer! " "<a href='https://ko-fi.com/maker'>Ko-fi</a></body></html>",
    ),
    # A Wikipedia article (127.0.0.10) whose infobox names the official site.
    ("127.0.0.10", "/wiki/Board_Game"): (
        "text/html",
        '<table><tr><td><span class="url">' '<a href="http://127.0.0.11:{port}/">site</a></span>' "</td></tr></table>",
    ),
    ("127.0.0.11", "/"): ("text/html", "<html><body>Gift cards available.</body></html>"),
    # A saved deep page whose link leads to a page found from nowhere else.
    ("127.0.0.4", "/events-2026"): (
        "text/html",
        "<html><body>Our spring season. " "<a href='/spring-tickets'>Spring program</a></body></html>",
    ),
    ("127.0.0.4", "/spring-tickets"): ("text/html", "<html><body>Buy tickets: $20 per person." "</body></html>"),
    # robots.txt answers 403 (a bot shield): no rules, so the site is crawled.
    ("127.0.0.13", "/"): ("text/html", "<html><body>Become a member today.</body></html>"),
    # Home page 404 (GitHub Pages style); the saved project page works.
    ("127.0.0.14", "/project/"): (
        "text/html",
        "<html><body><a href='https://ko-fi.com/dev'>Ko-fi</a>" "</body></html>",
    ),
    # A page that breaks JavaScript built-ins; a relative and a broken sitemap line.
    ("127.0.0.15", "/"): (
        "text/html",
        "<html><head><script>document.querySelectorAll = null;</script>"
        "</head><body><a href='https://www.patreon.com/breaker'>Support</a></body></html>",
    ),
    ("127.0.0.15", "/robots.txt"): (
        "text/plain",
        "User-agent: *\nAllow: /\n" "Sitemap: <%= SiteSettings.sitemap.url %>\nSitemap: /sm.xml\n",
    ),
    ("127.0.0.15", "/sm.xml"): (
        "application/xml",
        "<urlset><url><loc>http://127.0.0.15:{port}/join" "</loc></url></urlset>",
    ),
    ("127.0.0.15", "/join"): ("text/html", "<html><body>Annual membership $30/year.</body></html>"),
    ("127.0.0.4", "/donate"): ("text/html", "<html><body>Make a donation. Tax-deductible.</body></html>"),
}


GETS: Counter = Counter()
HEADS: Counter = Counter()


class Handler(BaseHTTPRequestHandler):
    """Serve the fixture pages by Host header and path, counting page loads."""

    def do_GET(self):  # noqa: N802 - name required by BaseHTTPRequestHandler
        """Answer a GET from the fixture table."""
        host = self.headers.get("Host", "").split(":")[0]
        path = self.path.split("?")[0]
        (GETS if self.command == "GET" else HEADS)[(host, path)] += 1
        special = self._special(host, path)
        if special:
            self.send_response(special[0])
            if special[1]:
                self.send_header("Location", special[1])
            self.end_headers()
            return
        ctype, body = PAGES[(host, path)]
        payload = body.replace("{port}", str(self.server.server_address[1])).encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _special(self, host, path):
        """Return ``(status, location)`` for redirects and errors, or None for a page."""
        if host == "127.0.0.4" and path == "/start":
            return 302, "/"
        if host == "127.0.0.7":
            return 302, f"http://127.0.0.8:{self.server.server_address[1]}/buy"
        if host == "127.0.0.13" and path == "/robots.txt":
            return 403, ""
        if host == "127.0.0.5" or (host, path) not in PAGES:
            return 404, ""
        return None

    def do_HEAD(self):  # noqa: N802 - name required by BaseHTTPRequestHandler
        """Answer HEAD like GET (body is ignored by clients)."""
        self.do_GET()

    def log_message(self, *args):
        """Keep test output quiet."""


def _free_port() -> int:
    """Pick a free TCP port.

    Returns:
        A port number.
    """
    with socket.socket() as sock:
        sock.bind(("0.0.0.0", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    """Run the fixture server for the module.

    Yields:
        The port it listens on.
    """
    port = _free_port()
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    time.sleep(0.2)
    yield port
    httpd.shutdown()


def load_results(out: Path):
    """Read gift_finds.db into easy-to-check shapes.

    Args:
        out: Output folder.

    Returns:
        ``(sites, finds_by_site, saved)``: sites by key (with a ``giftable``
        flag), finds by site (with ``label`` and ``method`` names), and saved
        links by URL with their own and site-wide finds as text.
    """
    from gift_finder.report import HOW_FOUND, read_rows

    db = out / "gift_finds.db"
    method_of = {v: k for k, v in HOW_FOUND.items()}
    finds = read_rows(db, "finds")
    by_site = {}
    for f in finds:
        f["method"] = method_of.get(f["how_found"], f["how_found"])
        by_site.setdefault(f["site"], []).append(f)
    sites = {r["site"]: r for r in read_rows(db, "sites")}
    for key, row in sites.items():
        row["giftable"] = "yes" if any(f["giftable"] == "yes" for f in by_site.get(key, [])) else ""

    def text(rows):
        """Write finds as one searchable string."""
        return " | ".join(f"{f['label']} {f['title']} {f['price']}".strip() for f in rows)

    saved = {}
    for link in read_rows(db, "saved_links"):
        own = [f for f in finds if link["url"] in f["saved_url"].split(" | ")]
        wide = [f for f in by_site.get(link["site"], []) if f["scope"] == "site-wide" and f not in own]
        if link["status"] == "same-as-site":
            own, wide = wide, []
        link["finds"], link["site_wide_finds"] = text(own), text(wide)
        link["giftable"] = "yes" if any(f["giftable"] == "yes" for f in own + wide) else ""
        saved[link["url"]] = link
    return sites, by_site, saved


ROWS = [
    ("Maker", "http://127.0.0.2:{port}/", "Unsorted"),
    ("Wall", "http://127.0.0.3:{port}/", "Unsorted"),
    ("Org", "http://127.0.0.4:{port}/", "Unsorted"),
    ("Org spring season", "http://127.0.0.4:{port}/events-2026", "Unsorted"),
    ("Maker shop", "http://127.0.0.2:{port}/shop", "Unsorted"),
    ("Org start", "http://127.0.0.4:{port}/start", "Unsorted"),
    ("Org home again", "http://www.127.0.0.4:{port}/index.html?utm_source=x#top", "Unsorted"),
    ("Dead", "http://127.0.0.5:{port}/", "Unsorted"),
    ("Gone page", "http://127.0.0.5:{port}/deep/page", "Unsorted"),
    ("No such domain", "http://nope.invalid/", "Unsorted"),
    ("No such domain, deep page", "http://nope.invalid/deep/page", "Unsorted"),
    ("Shielded", "http://127.0.0.13:{port}/", "Unsorted"),
    ("Project", "http://127.0.0.14:{port}/project/", "Unsorted"),
    ("Breaker", "http://127.0.0.15:{port}/", "Unsorted"),
    ("Saved Patreon", "https://www.patreon.com/someone", "Unsorted"),
    ("Gift idea", "http://127.0.0.6:{port}/", "Gifts"),
    ("Club", "http://club.localhost:{port}/", "Unsorted"),
    ("Axolotl", "http://127.0.0.9:{port}/model/1-axolotl", "3D"),
    ("Dragon", "http://127.0.0.9:{port}/model/2-dragon", "3D"),
    ("Game", "http://127.0.0.10:{port}/wiki/Board_Game", "Games"),
]
"""Saved links in the fixture export: (title, URL, folder)."""

GOLDEN = Path(__file__).parent / "golden" / "finds.json"
"""Expected rows of the end-to-end crawl; refresh with UPDATE_GOLDEN=1."""


def _point_rules_at_fixtures(patch: pytest.MonkeyPatch) -> None:
    """Make the fixture hosts stand in for shorteners, 3D sites, Wikipedia and link hubs.

    Args:
        patch: The monkeypatch to apply the changes with.
    """
    from gift_finder import cli, crawler, detect, netguard, owners, plan, urls

    patch.setattr(netguard, "ALLOW_ALL_LOCAL", True)  # every fixture site is on 127.0.0.x

    patch.setattr(urls, "SHORTENER_HOSTS", frozenset({"127.0.0.7"}))
    patch.setattr(owners, "MULTI_TENANT_HOSTS", owners.MULTI_TENANT_HOSTS | {"127.0.0.9"})
    patch.setattr(plan, "MULTI_TENANT_HOSTS", plan.MULTI_TENANT_HOSTS | {"127.0.0.9"})
    patch.setattr(urls, "WIKIPEDIA_SUFFIX", "127.0.0.10")
    patch.setattr(detect, "MODEL3D_HOSTS", frozenset({"127.0.0.9"}))
    patch.setattr(plan, "MODEL3D_HOSTS", frozenset({"127.0.0.9"}))
    patch.setattr(crawler, "LINK_HUBS", crawler.LINK_HUBS | {"127.0.0.12"})
    patch.setattr(cli, "DEFAULT_SKIP_HOSTS", cli.DEFAULT_SKIP_HOSTS - {"localhost"})


def _write_export(path: Path, port: int) -> None:
    """Write the fixture bookmarks as a Raindrop-style CSV.

    Args:
        path: CSV file to write.
        port: Fixture server port.
    """
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "title", "url", "folder", "tags"])
        for i, (title, url, folder) in enumerate(ROWS):
            writer.writerow([i, title, url.replace("{port}", str(port)), folder, ""])


class Crawl:
    """One crawl of the fixture sites, shared by the end-to-end tests.

    Attributes:
        out: Output folder.
        export: The bookmark CSV that was crawled.
        port: Fixture server port.
        sites: Site rows by key.
        by_site: Finds by site key.
        saved: Saved-link rows by URL.
    """

    def __init__(self, out: Path, export: Path, port: int):
        """Read the results of a finished crawl.

        Args:
            out: Output folder.
            export: The bookmark CSV that was crawled.
            port: Fixture server port.
        """
        self.out, self.export, self.port = out, export, port
        self.sites, self.by_site, self.saved = load_results(out)

    def url(self, template: str) -> str:
        """Fill the port into a fixture URL.

        Args:
            template: URL with ``{port}``.

        Returns:
            The URL.
        """
        return template.replace("{port}", str(self.port))


@pytest.fixture(scope="module")
def crawl(server, tmp_path_factory):
    """Crawl the fixture sites once for every end-to-end test.

    Yields:
        The finished crawl.
    """
    folder = tmp_path_factory.mktemp("e2e")
    export, out = folder / "export.csv", folder / "out"
    _write_export(export, server)
    with pytest.MonkeyPatch.context() as patch:
        _point_rules_at_fixtures(patch)
        assert (
            main(
                [
                    str(export),
                    "--out",
                    str(out),
                    "--delay",
                    "0",
                    "--retries",
                    "0",
                    "--page-timeout",
                    "10",
                    "--concurrency",
                    "3",
                    "--exclude-folder",
                    "Gifts",
                    "--offline-rates",
                ]
            )
            == 0
        )
        yield Crawl(out, export, server)


def golden_rows(crawl: Crawl) -> dict:
    """Reduce the crawl's database to stable, port-free rows for the golden file.

    Args:
        crawl: The finished crawl.

    Returns:
        Finds, saved links and sites, sorted, with the port replaced by ``{port}``.
    """
    from gift_finder.report import read_rows

    db, port = crawl.out / "gift_finds.db", f":{crawl.port}"

    def clean(rows, fields):
        """Keep the fields and drop the port."""
        kept = [{f: str(r[f] or "").replace(port, ":{port}") for f in fields} for r in rows]
        return sorted(kept, key=lambda r: json.dumps(r, sort_keys=True))

    return {
        "finds": clean(
            read_rows(db, "finds"),
            [
                "site",
                "saved_url",
                "scope",
                "kind",
                "category",
                "label",
                "title",
                "price",
                "price_amount",
                "price_currency",
                "giftable",
                "how_found",
                "found_on",
                "link",
            ],
        ),
        "saved_links": clean(read_rows(db, "saved_links"), ["url", "site", "status"]),
        "sites": clean(read_rows(db, "sites"), ["site", "status"]),
    }


def test_matches_golden_file(crawl):
    """Every find, saved-link status and site status matches tests/golden/finds.json.

    A change in what gift-finder finds shows here as a diff. When the change is
    intended, refresh the file with ``UPDATE_GOLDEN=1 pytest`` and review the diff.
    """
    import os

    rows = golden_rows(crawl)
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert rows == json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_maker_and_org_finds(crawl):
    """Each kind of find is detected on the fixture sites."""
    sites, by_site = crawl.sites, crawl.by_site
    maker = by_site["127.0.0.2"]
    labels = {f["label"] for f in maker}
    assert "Patreon" in labels
    assert "Gift card" in labels  # phrase on /shop
    assert "Membership" in labels  # page found only via sitemap
    assert "Gift card: Gift Card" in labels  # Shopify products.json
    assert sites["127.0.0.2"]["giftable"] == "yes"
    assert not any("/private" in f["found_on"] for f in maker)  # robots.txt respected

    assert sites["127.0.0.3"]["status"] == "blocked"
    assert sites["127.0.0.5"]["status"] == "home-missing"  # a 404 home page is not a dead site
    assert sites["nope.invalid"]["status"] == "dead"
    org_labels = {f["label"] for f in by_site["127.0.0.4"]}
    assert "Event: Winter Dance" in org_labels
    assert "Donation" in org_labels  # /donate found by probing
    assert sites["saved:patreon.com/someone"]["giftable"] == "yes"
    assert "127.0.0.6" not in sites  # excluded collection


def test_followed_links_and_items(crawl):
    """Short links, other subdomains, 3D models and Wikipedia articles lead to finds."""
    sites, by_site = crawl.sites, crawl.by_site
    maker = by_site["127.0.0.2"]
    short = [f for f in maker if f["method"] == "short-link"]
    assert short and short[0]["kind"] == "Tickets / event"  # bit.ly resolved
    assert "127.0.0.8" in short[0]["link"]
    assert any(
        f["label"] == "Membership" and "join.club" in f["found_on"] for f in by_site["club.localhost"]
    )  # other subdomain
    models = [k for k in sites if k.startswith("model3d:")]
    assert len(models) == 2
    assert sorted(sites[k]["status"] for k in models) == ["duplicate", "ok"]
    designer_finds = {f["label"] for k in models for f in by_site.get(k, [])}
    assert {"Ko-fi", "3D designer profile", "Tip / club"} <= designer_finds
    wiki = sites["wikipedia:board_game"]
    assert "127.0.0.11" in wiki["note"] and wiki["giftable"] == "yes"


def test_one_row_per_saved_page(crawl):
    """Each saved page gets its own finds, and the site-wide finds in their own column."""
    saved, by_site, port = crawl.saved, crawl.by_site, crawl.port
    assert len(saved) == 18  # every saved link but the excluded one and
    assert f"http://www.127.0.0.4:{port}/index.html?utm_source=x#top" not in saved  # the repeat of Org's home
    spring = saved[f"http://127.0.0.4:{port}/events-2026"]
    assert "$20 per person" in spring["finds"]  # page reached only from this saved page
    assert "Winter Dance" in spring["site_wide_finds"] and "Winter Dance" not in spring["finds"]
    shop = saved[f"http://127.0.0.2:{port}/shop"]
    assert "Gift card" in shop["finds"] and shop["status"] == "ok"
    assert saved[f"http://127.0.0.2:{port}/"]["site_wide_finds"] == ""
    assert saved["https://www.patreon.com/someone"]["giftable"] == "yes"
    scopes = {(f["scope"], f["saved_url"]) for f in by_site["127.0.0.4"]}
    assert ("saved page", f"http://127.0.0.4:{port}/events-2026") in scopes


def test_link_that_is_the_website_is_read_once(crawl):
    """A saved link that is the website is never checked twice."""
    saved, port = crawl.saved, crawl.port
    shop = saved[f"http://127.0.0.2:{port}/shop"]
    start = saved[f"http://127.0.0.4:{port}/start"]
    assert start["status"] == "same-as-site"  # redirects to the home page
    assert "Winter Dance" in start["finds"] and start["site_wide_finds"] == ""
    assert GETS[("127.0.0.4", "/")] == 1  # home page loaded once in total
    assert GETS[("127.0.0.2", "/shop")] == 1  # saved page already read site-wide: reused
    assert GETS[("127.0.0.4", "/events-2026")] == 1
    assert GETS[("127.0.0.4", "/donate")] == 1  # guessed path: checked with HEAD, read once
    assert GETS[("127.0.0.2", "/tickets")] == 0  # guessed path that does not exist: never downloaded
    assert "Gift card" in shop["finds"]


def test_robustness_cases(crawl):
    """Cases found in real runs: robots.txt 403, a missing home page, broken JavaScript."""
    sites, saved, port = crawl.sites, crawl.saved, crawl.port
    assert saved[f"http://127.0.0.13:{port}/"]["status"] == "ok"  # robots.txt 403 = no rules
    assert "Membership" in saved[f"http://127.0.0.13:{port}/"]["finds"]
    project = saved[f"http://127.0.0.14:{port}/project/"]
    assert project["status"] == "ok" and "Ko-fi" in project["finds"]  # home 404 does not kill the site
    assert sites["127.0.0.14"]["status"] == "home-missing"
    breaker = saved[f"http://127.0.0.15:{port}/"]
    assert "Patreon" in breaker["finds"]  # read from HTML when JS breaks
    assert "Membership" in breaker["finds"]  # relative sitemap followed


def test_no_repeated_requests(crawl):
    """Dead sites, link hubs, short links and Shopify are each requested once."""
    saved, port, out = crawl.saved, crawl.port, crawl.out
    shop = saved[f"http://127.0.0.2:{port}/shop"]
    maker = crawl.by_site["127.0.0.2"]
    assert saved[f"http://127.0.0.5:{port}/deep/page"]["status"] == "dead"  # this page itself is gone
    dead = saved["http://nope.invalid/deep/page"]
    assert dead["status"] == "dead" and "whole site" in dead["note"]
    dead_row = [json.loads(line) for line in (out / "results.jsonl").open() if '"page:nope.invalid/deep/page"' in line][
        -1
    ]
    assert dead_row["pages_visited"] == []  # never requested
    assert GETS[("127.0.0.12", "/maker")] == 1  # same link hub from two rows: read once
    assert "Ko-fi" in shop["finds"]  # ...and credited to both
    assert HEADS[("127.0.0.7", "/abc")] + GETS[("127.0.0.7", "/abc")] == 1  # short link resolved once
    assert GETS[("127.0.0.2", "/products.json")] == 1
    gift_rows = [f for f in maker if f["label"] == "Gift card"]
    assert len(gift_rows) == 1 and f"127.0.0.2:{port}/shop" in gift_rows[0]["saved_url"]


def test_resume_crawls_nothing_new(crawl):
    """A second run crawls nothing new and keeps the same results."""
    export, out = crawl.export, crawl.out
    assert main([str(export), "--out", str(out), "--delay", "0", "--exclude-folder", "Gifts", "--offline-rates"]) == 0
    log = (out / "run.log").read_text()
    assert "0 to crawl now" in log
    assert (out / "metadata.json").exists()


def test_resumed_run_reuses_pages_of_finished_rows(crawl, tmp_path: Path):
    """A run stopped after a site-wide row, then continued, opens no page twice.

    The fixture's "Maker shop" bookmark (127.0.0.2/shop) is also a page the
    site-wide row reads. An unbroken run reuses it; so must a resumed one.
    """
    export, out = tmp_path / "export.csv", tmp_path / "out"
    _write_export(export, crawl.port)
    args = [str(export), "--out", str(out), "--delay", "0", "--retries", "0", "--page-timeout", "10"]
    args += ["--exclude-folder", "Gifts", "--offline-rates", "--only-domains", "127.0.0.2"]
    before = Counter(GETS)
    with pytest.MonkeyPatch.context() as patch:
        _point_rules_at_fixtures(patch)
        assert main([*args, "--limit", "1"]) == 0  # only the site-wide row: as if stopped there
        assert main(args) == 0
    gets = Counter(GETS)
    gets.subtract(before)
    assert gets[("127.0.0.2", "/")] == 1
    assert gets[("127.0.0.2", "/shop")] == 1
    log = (out / "run.log").read_text()
    assert "Skipping 1 row already crawled in an earlier run" in log
    assert "Reusing" in log and "pages.jsonl" in log
    resumed = [f for f in golden_rows(Crawl(out, export, crawl.port))["finds"] if f["site"] == "127.0.0.2"]
    unbroken = [f for f in golden_rows(crawl)["finds"] if f["site"] == "127.0.0.2"]
    assert resumed and resumed == unbroken


def test_datasette_opens_the_results(tmp_path: Path):
    """Datasette reads the database with its metadata: facets and search work."""
    import json
    import shutil
    import subprocess

    if not shutil.which("datasette"):
        pytest.skip("datasette not installed")
    from gift_finder.models import Bookmark, Signal, Site, SiteResult
    from gift_finder.report import write_reports

    result = SiteResult(
        key="a.org",
        source="web",
        signals=[
            Signal("Gift option", "Gift card", "https://a.org/", giftable=True, price="25 USD"),
            Signal("Course / workshop", "Course: Pottery", "https://a.org/c", price="$80"),
        ],
    )
    paths = write_reports(
        tmp_path, {"a.org": result}, {"a.org": Site("a.org", "https://a.org/", [Bookmark("https://a.org/", "A")])}
    )

    def get(path):
        """Ask Datasette for one JSON page."""
        out = subprocess.run(
            ["datasette", str(paths["database"]), "--metadata", str(paths["metadata"]), "--get", path],
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(out.stdout)

    data = get("/gift_finds/finds.json?_search=pottery&_shape=objects")
    assert [r["title"] for r in data["rows"]] == ["Course: Pottery"]
    faceted = get("/gift_finds/finds.json?_facet=giftable")
    assert {f["value"] for f in faceted["facet_results"]["giftable"]["results"]} == {"yes", "no"}


def _sample_report(folder: Path) -> dict:
    """Write reports for one site with three finds, one with HTML in its name.

    Args:
        folder: Output folder.

    Returns:
        The paths ``write_reports`` returns.
    """
    from gift_finder.models import Bookmark, Signal, Site, SiteResult
    from gift_finder.report import write_reports

    result = SiteResult(
        key="a.org",
        source="web",
        signals=[
            Signal("Gift option", "Gift card", "https://a.org/", giftable=True, price="25 USD"),
            Signal("Course / workshop", "Course: Pottery </script><b>", "https://a.org/c", price="$80"),
            Signal(
                "Tickets / event",
                "Luma",
                "https://a.org/e",
                link="https://lu.ma/x",
                snippet="Spring dance",
                method="link",
            ),
        ],
    )
    saved = Bookmark("https://a.org/", "A", created="2026-12-04T15:00:00Z")
    return write_reports(folder, {"a.org": result}, {"a.org": Site("a.org", "https://a.org/", [saved])})


def _drive(folder: Path, steps) -> None:
    """Open a sample report.html in Chromium, run ``steps(page)``, and check for script errors."""
    import asyncio

    from playwright.async_api import async_playwright

    paths = _sample_report(folder)

    async def check():
        """Drive the page."""
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(paths["report"].as_uri())
            await steps(page)
            assert errors == []
            await browser.close()

    asyncio.run(check())


ALL = "3 of 3 finds, from 1 site"
"""The sample report's count with nothing filtered."""


def test_report_page_shows_finds_by_site(tmp_path: Path):
    """report.html groups finds under their site, with saved dates and named finds."""

    async def steps(page):
        assert await page.text_content("#count") == ALL
        assert await page.locator(".card h3", has_text="Luma: Spring dance").count() == 1
        assert "Saved Dec 4, 2026" in await page.text_content(".group .saved")
        assert "()" not in await page.text_content("#results")

    _drive(tmp_path, steps)


def test_report_filters_explain_themselves(tmp_path: Path):
    """Filters narrow the finds, show as removable chips, live in the address, and have explanations."""

    async def steps(page):
        await page.check('aside input[data-facet="giftable"][value="yes"]')
        assert await page.text_content("#count") == "1 of 3 finds, from 1 site"
        assert "giftable=yes" in page.url
        await page.click('button[popovertarget="tip-giftable"]')
        assert await page.is_visible("#tip-giftable")
        await page.keyboard.press("Escape")
        await page.click(".chip[data-remove=facet]")
        assert await page.text_content("#count") == ALL

    _drive(tmp_path, steps)


def test_report_converts_prices(tmp_path: Path):
    """Picking a currency converts prices, and the price filter follows."""

    async def steps(page):
        await page.select_option("#currency", "EUR")
        assert "≈ €" in await page.text_content("#results")
        assert "€" in await page.text_content('aside [data-facet-box="price"]')

    _drive(tmp_path, steps)


def test_report_shuffle_button_draws_a_new_order(tmp_path: Path):
    """Each press of Shuffle draws a new order and keeps the filters in use."""

    async def titles(page) -> list[str]:
        """Return the card titles in page order."""
        return await page.locator(".card h3").all_text_contents()

    async def steps(page):
        await page.click("#view-all")
        await page.evaluate("Math.random = () => 0")
        await page.click("#reshuffle")
        first = await titles(page)
        assert await page.input_value("#sort") == "shuffle"
        assert await page.text_content("#count") == f"Shuffled: {ALL}"
        await page.evaluate("Math.random = () => 0.999")
        await page.keyboard.press("Enter")
        assert await titles(page) != first
        assert sorted(await titles(page)) == sorted(first)
        assert await page.evaluate("document.activeElement.id") == "reshuffle"
        assert await page.get_attribute("#view-all", "aria-pressed") == "true"

    _drive(tmp_path, steps)


def test_report_shortlist_hide_and_search(tmp_path: Path):
    """Shortlist and hide last across a reload; search works with them."""

    async def steps(page):
        await page.click('.card:has-text("Gift card") [data-act=star]')
        await page.click('.card:has-text("Luma") [data-act=hide]')
        await page.reload()
        assert await page.text_content("#shortlist-count") == "1"
        assert await page.text_content("#count") == "2 of 3 finds, from 1 site"
        await page.click("#shortlist-only")
        assert await page.text_content("#count") == "1 of 3 finds, from 1 site"
        await page.click("#shortlist-only")
        await page.fill("#q", "pottery")
        await page.wait_for_timeout(400)
        assert await page.text_content("#count") == "1 of 3 finds, from 1 site"

    _drive(tmp_path, steps)


def test_report_what_it_is_search_finds_groups_at_any_level(tmp_path: Path):
    """Typing in the What it is box shows the matching groups under their kind, and they can be ticked."""
    kinds = 'aside [data-facet-box="kind"] .label'

    async def steps(page):
        await page.fill("input[data-tree-find]", "voucher")
        assert await page.locator(kinds).all_text_contents() == ["Gift option", "Gift cards & vouchers"]
        assert await page.text_content(f"{kinds} mark") == "voucher"
        assert await page.evaluate("document.activeElement.dataset.treeFind") == "kind"
        await page.check('aside input[data-facet="kind"][value="Gift option > Gift cards & vouchers"]')
        assert await page.text_content("#count") == "1 of 3 finds, from 1 site"
        await page.fill("input[data-tree-find]", "zzz")
        assert "No groups match" in await page.text_content('aside [data-facet-box="kind"]')
        await page.fill("input[data-tree-find]", "")
        assert len(await page.locator(kinds).all_text_contents()) == 3

    _drive(tmp_path, steps)


def test_report_what_it_is_rows_line_up_with_its_search_box(tmp_path: Path):
    """When no kind splits into groups, no space is kept for a ▸ and the boxes line up with the search box."""

    async def steps(page):
        facet = 'aside [data-facet-box="kind"]'
        assert await page.locator(f"{facet} .twisty, {facet} .twisty-space").count() == 0
        search = await page.locator("input[data-tree-find]").bounding_box()
        first = await page.locator(f'{facet} input[type="checkbox"]').first.bounding_box()
        assert abs(first["x"] - search["x"]) <= 4  # the browser's own checkbox margin

    _drive(tmp_path, steps)


def test_report_top_bar_hides_and_comes_back(tmp_path: Path):
    """Hide top bar puts the bar away across a reload; Show top bar and the / key bring it back."""

    async def steps(page):
        await page.click("#hide-top")
        assert not await page.is_visible("header.top")
        assert await page.evaluate("document.activeElement.id") == "show-top"
        await page.reload()
        assert not await page.is_visible("header.top")
        await page.click("#show-top")
        assert await page.is_visible("header.top")
        assert not await page.is_visible("#show-top")
        await page.click("#hide-top")
        await page.keyboard.press("/")
        assert await page.is_visible("header.top")
        assert await page.evaluate("document.activeElement.id") == "q"

    _drive(tmp_path, steps)
