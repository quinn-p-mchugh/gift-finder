"""Tests for inputs: URL arguments, stdin, browsers, Raindrop API, a user's rules file."""

import asyncio
import io
import json
import plistlib
import sqlite3
import urllib.error
from pathlib import Path

import pytest

from gift_finder import browsers, raindrop_api, sources
from gift_finder.cli import parse_args, settings_from_args
from gift_finder.config import CrawlSettings
from gift_finder.crawler import CrawlShared, SiteCrawler
from gift_finder.models import Bookmark, Site
from gift_finder.owners import site_key
from gift_finder.plan import build_plan, order_sites
from gift_finder.urls import unwrap_archive

# -- positional inputs ----------------------------------------------------------


def test_arguments_urls_domains_files_and_stdin(tmp_path: Path):
    """URLs, bare domains, files and stdin all become bookmarks, de-duplicated."""
    listing = tmp_path / "list.txt"
    listing.write_text("# my list\nCool shop https://a.org/\nhttps://b.org\n")
    stdin = io.StringIO("https://c.org\nhttps://a.org\n")
    items = sources.collect(["https://a.org", "d.org", str(listing), "-"], stdin=stdin)
    assert [b.url for b in items] == ["https://a.org", "https://d.org", "https://b.org", "https://c.org"]
    with pytest.raises(ValueError):
        sources.collect(["not a thing"])
    with pytest.raises(ValueError):
        sources.collect([])


def test_stdin_sniffs_csv():
    """A CSV piped in is read as CSV, not as a URL list."""
    stdin = io.StringIO("title,url,folder\nA,https://a.org,Work\n")
    items = sources.collect(["-"], stdin=stdin)
    assert items == [Bookmark("https://a.org", "A", "Work", ())]


# -- browsers ---------------------------------------------------------------------


def _chromium_file(folder: Path) -> Path:
    """Write a small Chromium Bookmarks file.

    Args:
        folder: Where to write.

    Returns:
        The file.
    """
    data = {
        "roots": {
            "bookmark_bar": {
                "type": "folder",
                "name": "Bookmarks bar",
                "children": [
                    {
                        "type": "folder",
                        "name": "Makers",
                        "children": [{"type": "url", "name": "Maker", "url": "https://maker.org/"}],
                    },
                    {"type": "url", "name": "Top", "url": "https://top.org/"},
                ],
            },
            "other": {
                "type": "folder",
                "name": "Other bookmarks",
                "children": [{"type": "url", "name": "JS", "url": "javascript:void(0)"}],
            },
            "synced": {"type": "folder", "name": "Mobile bookmarks", "children": []},
        },
        "version": 1,
    }
    path = folder / "Bookmarks"
    path.write_text(json.dumps(data))
    return path


def test_chromium_bookmarks(tmp_path: Path):
    """Chromium JSON keeps folder paths; non-web entries are dropped."""
    items = sources.collect([str(_chromium_file(tmp_path))])
    assert [(b.url, b.folder) for b in items] == [
        ("https://maker.org/", "Bookmarks bar / Makers"),
        ("https://top.org/", "Bookmarks bar"),
    ]


def test_find_chromium_profiles(tmp_path: Path):
    """Profiles are found under the browser's folder for each OS."""
    profile = tmp_path / ".config" / "google-chrome" / "Profile 1"
    profile.mkdir(parents=True)
    _chromium_file(profile)
    assert browsers.find_bookmark_files("chrome", home=tmp_path, platform="linux") == [profile / "Bookmarks"]
    assert browsers.find_bookmark_files("chrome", home=tmp_path, platform="darwin") == []
    with pytest.raises(ValueError):
        browsers.find_bookmark_files("netscape")


def test_firefox_places(tmp_path: Path):
    """Firefox folders become paths and tag folders become tags."""
    path = tmp_path / "places.sqlite"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT, title TEXT);
        CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER,
                                    parent INTEGER, title TEXT, guid TEXT);
        INSERT INTO moz_places VALUES (1, 'https://shop.org/', 'Shop'), (2, 'place:sort=8', 'Recent');
        INSERT INTO moz_bookmarks VALUES
          (1, 2, NULL, 0, '', 'root________'),
          (2, 2, NULL, 1, 'menu', 'menu________'),
          (3, 2, NULL, 1, 'tags', 'tags________'),
          (4, 2, NULL, 2, 'Gifts', 'gifts_guid__'),
          (5, 1, 1, 4, 'My shop', 'bm1_________'),
          (6, 2, NULL, 3, 'local', 'tag1________'),
          (7, 1, 1, 6, NULL, 'bm2_________'),
          (8, 1, 2, 2, 'Recent', 'bm3_________');
    """)
    db.commit()
    db.close()
    items = browsers.read_bookmark_file_bytes(path)
    shop = [b for b in items if b.url == "https://shop.org/"]
    assert shop == [Bookmark("https://shop.org/", "My shop", "Bookmarks Menu / Gifts", ("local",))]
    assert [b.url for b in sources.collect([str(path)])] == ["https://shop.org/"]


def test_safari_plist(tmp_path: Path):
    """Safari folders and the Reading List are read from a binary plist."""
    data = {
        "WebBookmarkType": "WebBookmarkTypeList",
        "Children": [
            {
                "WebBookmarkType": "WebBookmarkTypeList",
                "Title": "BookmarksBar",
                "Children": [
                    {
                        "WebBookmarkType": "WebBookmarkTypeLeaf",
                        "URLString": "https://a.org/",
                        "URIDictionary": {"title": "A"},
                    }
                ],
            },
            {
                "WebBookmarkType": "WebBookmarkTypeList",
                "Title": "com.apple.ReadingList",
                "Children": [
                    {
                        "WebBookmarkType": "WebBookmarkTypeLeaf",
                        "URLString": "https://b.org/",
                        "URIDictionary": {"title": "B"},
                    }
                ],
            },
        ],
    }
    path = tmp_path / "Bookmarks.plist"
    path.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
    items = sources.collect([str(path)])
    assert [(b.url, b.folder) for b in items] == [
        ("https://a.org/", "BookmarksBar"),
        ("https://b.org/", "Reading List"),
    ]


# -- Raindrop API -------------------------------------------------------------------


class FakeRaindrop:
    """Answer Raindrop API paths from a table, like the real service."""

    def __init__(self, pages):
        """Store responses.

        Args:
            pages: Map from URL path to JSON body or an HTTP error code.
        """
        self.pages = pages
        self.calls = []

    def __call__(self, request, timeout):
        """Return the canned body for a request.

        Args:
            request: urllib request.
            timeout: Ignored.

        Returns:
            Body bytes.
        """
        path = request.full_url.replace(raindrop_api.API, "")
        self.calls.append((path, request.headers.get("Authorization")))
        body = self.pages[path]
        if isinstance(body, list):
            code = body.pop(0)
            if isinstance(code, int):
                raise urllib.error.HTTPError(request.full_url, code, "err", {}, None)
            body = code
        return json.dumps(body).encode()


def test_raindrop_client_pages_paths_and_retries():
    """Collections become paths, pages are followed, and 429 is retried."""
    first = [{"link": f"https://x{i}.org", "title": "X", "tags": ["t"], "collection": {"$id": 2}} for i in range(50)]
    fake = FakeRaindrop(
        {
            "/collections": {"items": [{"_id": 1, "title": "Makers"}]},
            "/collections/childrens": {"items": [{"_id": 2, "title": "Shops", "parent": {"$id": 1}}]},
            "/raindrops/0?perpage=50&page=0": [429, {"items": first}],
            "/raindrops/0?perpage=50&page=1": {"items": [{"link": "https://y.org", "collection": {"$id": -1}}]},
        }
    )
    client = raindrop_api.RaindropClient("tok", opener=fake, sleep=lambda s: None)
    items = client.bookmarks()
    assert len(items) == 51 and items[0].folder == "Makers / Shops" and items[0].tags == ("t",)
    assert items[-1].folder == "Unsorted"
    assert all(auth == "Bearer tok" for _, auth in fake.calls)
    paths = client.collection_paths()
    assert raindrop_api.find_collection(paths, "shops") == 2
    assert raindrop_api.find_collection(paths, "Makers/Shops") == 2
    assert raindrop_api.find_collection(paths, "-1") == -1
    assert raindrop_api.find_collection(paths, "nope") is None


def test_raindrop_bad_token():
    """A rejected token gives a clear error."""
    fake = FakeRaindrop({"/collections": [401]})
    with pytest.raises(PermissionError):
        raindrop_api.RaindropClient("bad", opener=fake, sleep=lambda s: None).collection_paths()


# -- big sites ---------------------------------------------------------------------


def test_terms_forbid_rows_and_item_keys():
    """Amazon, LinkedIn, Meta and X are listed, not crawled; Reddit is crawled."""
    plan = build_plan(
        [
            Bookmark("https://www.amazon.com/Gadget/dp/B09PWNYVYG", "Gadget"),
            Bookmark("https://www.amazon.com/shop/maker"),
            Bookmark("https://amzn.to/abc"),
            Bookmark("https://www.linkedin.com/in/ana"),
            Bookmark("https://x.com/ana/status/1"),
            Bookmark("https://www.instagram.com/ana/"),
            Bookmark("https://www.reddit.com/r/bikecommuting/comments/1/x"),
            Bookmark("https://addons.mozilla.org/en-US/firefox/addon/ublock-origin/"),
            Bookmark("https://web.archive.org/web/2020/https://old-shop.org/page"),
        ],
        [],
        CrawlSettings(),
    )
    product = plan.direct["saved:amazon.com/gadget/dp/b09pwnyvyg"]
    assert product.status == "not-crawled" and "Amazon" in product.note
    assert product.signals[0].giftable and "Gadget" in product.signals[0].label
    assert plan.direct["saved:amazon.com/shop/maker"].signals[0].label == "Amazon storefront"
    for key in ("saved:amzn.to", "saved:linkedin.com/in/ana", "saved:x.com/ana/status/1", "saved:instagram.com/ana"):
        assert plan.direct[key].status == "not-crawled", key
    assert plan.sites["reddit.com/r/bikecommuting/comments/1/x"].source == "item"
    assert {"addons.mozilla.org/en-us/firefox/addon/ublock-origin", "old-shop.org"} <= set(plan.sites)


def test_crawler_never_opens_forbidden_sites():
    """The crawler refuses to request a site whose terms forbid bots."""
    crawler = SiteCrawler(CrawlShared(None, CrawlSettings()), None, Site("a.org", "https://a.org/"))
    assert asyncio.run(crawler._open("https://www.amazon.com/dp/B09PWNYVYG")) is None
    assert asyncio.run(crawler._raw("https://x.com/ana")) is None
    assert "Amazon terms" in crawler.result.signals[0].label


def test_owner_keys_for_big_sites():
    """A lone link on a shared host is its own row, query and all."""
    assert site_key("https://play.google.com/store/apps/details?id=org.fdroid") == (
        "play.google.com/store/apps/details?id=org.fdroid"
    )
    assert site_key("https://docs.google.com/document/d/XYZ/edit") == "docs.google.com/document/d/xyz/edit"
    assert site_key("https://www.goodreads.com/book/show/123.Title") == "goodreads.com/book/show/123.title"
    assert site_key("https://pypi.org/project/requests/") == "pypi.org/project/requests"
    assert unwrap_archive("https://example.org/web/x") == "https://example.org/web/x"


def test_order_mixes_domains():
    """Sites on one domain are spread out so workers do not queue behind it."""
    sites = [
        Site(k, f"https://{h}/{k}")
        for k, h in (("1", "a.com"), ("2", "a.com"), ("3", "a.com"), ("4", "b.com"), ("5", "c.com"))
    ]
    assert [s.key for s in order_sites(sites)] == ["1", "4", "5", "2", "3"]


# -- options and rules files -------------------------------------------------------


def test_folder_options():
    """Folder options are repeatable, comma-separated, and empty by default."""
    args = parse_args(
        ["x.org", "--exclude-folder", "Gifts,Work", "--exclude-collection", "Trash", "--only-folder", "Makers"]
    )
    assert args.exclude == ["Gifts", "Work", "Trash"] and args.only == ["Makers"]
    assert parse_args(["x.org"]).exclude == []
    plan = build_plan(
        [Bookmark("https://a.org", folder="Makers/Shops"), Bookmark("https://b.org", folder="Work")],
        [],
        CrawlSettings(),
        ["Makers"],
    )
    assert list(plan.sites) == ["a.org"]


@pytest.fixture
def built_in_rules():
    """Put the built-in rules back after a test adds a user's rules to them."""
    from gift_finder import config

    lists = {name: type(v)(v) for name, v in config.RULE_LISTS.items()}
    patterns = {name: (list(p._sources), p.pattern) for name, p in config.RULE_PATTERNS.items()}
    tables = [list(t) for t in (config.PLATFORMS, config.PHRASE_RULES, config.NO_CRAWL_RULES, config.SHOPIFY_TYPES)]
    aliases = {host: list(prefixes) for host, prefixes in config.OWNER_ALIASES.items()}
    yield
    config.OWNER_ALIASES.clear()
    config.OWNER_ALIASES.update(aliases)
    for name, saved in lists.items():
        target = config.RULE_LISTS[name]
        target.clear()
        if isinstance(target, set):
            target.update(saved)
        else:
            target.extend(saved)
    for name, (saved_sources, pattern) in patterns.items():
        config.RULE_PATTERNS[name]._sources, config.RULE_PATTERNS[name].pattern = saved_sources, pattern
    for target, saved in zip(
        (config.PLATFORMS, config.PHRASE_RULES, config.NO_CRAWL_RULES, config.SHOPIFY_TYPES), tables, strict=True
    ):
        target[:] = saved


def test_rules_file_adds_to_every_kind_of_rule(tmp_path: Path, built_in_rules):
    """A user's rules file uses the built-in files' format, and its entries take effect everywhere."""
    from gift_finder import crawler, detect, owners, urls
    from gift_finder.config import load_rules_file

    path = tmp_path / "my-rules.toml"
    path.write_text(
        """
skip = ["Intranet.example.org"]
shorteners = ["go.example"]
follow_strong = '\\bpatronage\\b'

[[platform]]
match = "tipjar.example"
name = "Tip Jar"
kind = "tip"

[[phrase]]
label = "Gift adoption"
kind = "gift"
pattern = '\\bgift an adoption\\b'

[[owner_alias]]
host = "x.com"
strip = "i/user"

[shopify_types]
book = '\\bchapbook\\b'
""",
        encoding="utf-8",
    )
    load_rules_file(path)
    assert detect.match_platform("https://tipjar.example/ana").name == "Tip Jar"
    assert detect.signals_from_text("https://z.org", "You can gift an adoption today")[0].label == "Gift adoption"
    assert "intranet.example.org" in settings_from_args(parse_args(["x.org"])).skip_hosts
    assert urls.is_shortener("https://go.example/abc")
    assert crawler.follow_priority("https://a.org/x", "Patronage") == 1
    assert detect.shopify_kind("Chapbook") == "Book"
    assert owners.owner_path("https://x.com/i/user/ana/likes") == (["ana", "likes"], False)
    assert crawler.follow_priority("https://a.org/x", "Donate") == 1  # built-in words still work


def test_readme_rules_example_loads(tmp_path: Path, built_in_rules):
    """The example in the README's "Your own rules" is a working rules file."""
    import re

    from conftest import ROOT

    from gift_finder import detect
    from gift_finder.config import load_rules_file

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    example = re.search(r"## Your own rules.*?```toml\n(.*?)```", readme, re.S).group(1)
    path = tmp_path / "example.toml"
    path.write_text(example, encoding="utf-8")
    load_rules_file(path)
    assert detect.match_platform("https://tipjar.example/ana").name == "Tip Jar"


def test_rules_file_mistakes_are_explained(tmp_path: Path, built_in_rules):
    """Unknown names, bad kinds and broken TOML stop the run with a message."""
    from gift_finder.config import load_rules_file

    for text, message in (
        ('platforms = ["x"]', "Unknown rule names"),
        ('[[platform]]\nmatch = "a"\nname = "A"\nkind = "nope"', "Unknown kind"),
        ("skip = [", "my-rules.toml"),
        ("skip = 3", "Expected a list of strings"),
        ('[[owner_alias]]\nhost = "x.com"', "needs host and strip"),
        ('[[phrase]]\nlabel = "A"\nkind = "gift"\npattern = "x"\nskip = ["a.org"]', "must come before"),
    ):
        path = tmp_path / "my-rules.toml"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            load_rules_file(path)


def test_rules_file_with_a_mistake_changes_nothing(tmp_path: Path, built_in_rules):
    """A bad entry late in the file leaves the earlier ones unapplied too."""
    from gift_finder import config

    before = (len(config.PLATFORMS), set(config.SHORTENER_HOSTS))
    path = tmp_path / "my-rules.toml"
    path.write_text('shorteners = ["go.example"]\n[[platform]]\nmatch = "a"\nname = "A"\nkind = "nope"\n')
    with pytest.raises(ValueError):
        config.load_rules_file(path)
    assert (len(config.PLATFORMS), set(config.SHORTENER_HOSTS)) == before


# -- found by running a real 19,000-bookmark Raindrop export ---------------------------------


def test_csv_with_line_breaks_and_dates(tmp_path: Path):
    """Quoted excerpts with line breaks (including U+2028) stay in one row."""
    path = tmp_path / "export.csv"
    path.write_text(
        "id,title,note,excerpt,url,folder,tags,created\n"
        '1,A,,"line one\nline two three",https://a.org/,Unsorted,"x, y",2026-12-04T02:17:05Z\n'
        "2,B,,,https://b.org/,Resources / GitHub Stars,,2025-01-01T00:00:00Z\n",
        encoding="utf-8",
    )
    items = sources.collect([str(path)])
    assert [(b.url, b.created[:4]) for b in items] == [("https://a.org/", "2026"), ("https://b.org/", "2025")]


def test_youtube_playlists_and_legacy_channels():
    """Playlists resolve to their channel; /name custom URLs are channels."""
    plan = build_plan(
        [
            Bookmark("https://www.youtube.com/playlist?list=PL1"),
            Bookmark("https://m.youtube.com/playlist?list=PL2&si=x"),
            Bookmark("https://www.youtube.com/technologyconnections"),
            Bookmark("https://www.youtube.com/feed/subscriptions"),
            Bookmark("https://thangs.com/"),
            Bookmark("https://github.com/"),
        ],
        [],
        CrawlSettings(),
    )
    sources_ = {k: s.source for k, s in plan.sites.items()}
    assert sum(1 for v in sources_.values() if v == "youtube-video") == 2
    assert sources_["youtube:technologyconnections"] == "youtube"
    notes = {r.note for r in plan.direct.values()}
    assert "Home page of a 3D-model site (no designer to check)" in notes
    assert "GitHub page without an owner" in notes


def test_item_sites_read_only_saved_pages():
    """Each saved course or app is its own row and only that page is read."""
    plan = build_plan(
        [
            Bookmark("https://www.edx.org/masters/micromasters/delftx-solar-energy-engineering"),
            Bookmark("https://www.edx.org/learn/permaculture"),
            Bookmark("https://www.coursera.org/specializations/climate"),
            Bookmark("https://ankiweb.net/shared/info/1896102355"),
        ],
        [],
        CrawlSettings(),
    )
    assert {k: s.source for k, s in plan.sites.items()} == {
        "edx.org/masters/micromasters/delftx-solar-energy-engineering": "item",
        "edx.org/learn/permaculture": "item",
        "coursera.org/specializations/climate": "item",
        "ankiweb.net/shared/info/1896102355": "item",
    }
    assert plan.sites["edx.org/learn/permaculture"].start_url == "https://www.edx.org/learn/permaculture"


def test_newest_bookmarks_first():
    """Within a tier, sites with the newest bookmarks are crawled first."""
    sites = [
        Site("old", "https://old.org/", [Bookmark("https://old.org", created="2020-01-01")]),
        Site("new", "https://new.org/", [Bookmark("https://new.org", created="2026-12-01")]),
        Site("none", "https://none.org/", [Bookmark("https://none.org")]),
    ]
    assert [s.key for s in order_sites(sites)] == ["new", "old", "none"]


def test_estimate_and_quick():
    """The estimate respects per-domain limits; --quick lowers the page budget."""
    from gift_finder.cli import estimate_hours, settings_from_args

    youtube = [Site(str(i), f"https://www.youtube.com/@c{i}", source="youtube") for i in range(1200)]
    web = [Site(str(i), f"https://s{i}.org/") for i in range(40)]
    settings = settings_from_args(parse_args(["x.org"]))
    assert estimate_hours(youtube, settings) == pytest.approx(1200 * 3 / 3600)
    assert estimate_hours(web, settings) == pytest.approx(40 * 30 / 4 / 3600)
    quick = settings_from_args(parse_args(["x.org", "--quick"]))
    assert quick.max_pages == 2 and not quick.use_sitemap and not quick.probe_paths
    assert settings.max_pages == 5 and settings.per_page
    assert not settings_from_args(parse_args(["x.org", "--per-site"])).per_page


def test_links_from_raw_html():
    """Links and text are read from downloaded HTML without a browser."""
    from gift_finder.detect import links_from_html, visible_text

    html = (
        '<script>var a="<a href=x>";</script><p>Hi &amp; bye</p>'
        '<a class="c" href="/@maker/models"><span>Maker</span></a><a href=\'#top\'>top</a>'
    )
    assert links_from_html(html)[-1] == ("/@maker/models", "Maker")
    assert visible_text(html) == "Hi & bye Maker top"


# -- repeated work removed ---------------------------------------------------------------


def test_same_page_saved_twice_is_one_row():
    """Spellings of one page collapse to the first bookmark."""
    items = sources.collect(["https://a.org/x/", "http://www.a.org/x?utm_source=y", "https://a.org/y"])
    assert [b.url for b in items] == ["https://a.org/x/", "https://a.org/y"]


def test_dead_domains_are_not_retried():
    """Unknown domains fail once: no retries and no http:// second try."""
    from gift_finder.browser import is_permanent_error, is_retryable
    from gift_finder.models import PageResult

    dead = PageResult("https://nope.example", error="net::ERR_NAME_NOT_RESOLVED at https://nope.example")
    flaky = PageResult("https://a.org", error="net::ERR_CONNECTION_RESET")
    assert is_permanent_error(dead) and not is_retryable(dead)
    assert is_retryable(flaky)


def test_youtube_channel_aliases():
    """A channel saved by handle and by id is recognized as one channel."""
    from gift_finder.detect import youtube_channel_aliases

    channel_html = (
        '"externalId":"UCabcdefghijklmnopqrstuv","vanityChannelUrl":"http://www.youtube.com/@Maker"'
        '<link rel="canonical" href="https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv">'
    )
    assert youtube_channel_aliases(channel_html) == {
        "https://www.youtube.com/channel/ucabcdefghijklmnopqrstuv",
        "https://www.youtube.com/@maker",
    }
    video_html = '"videoOwnerChannelId":"UCabcdefghijklmnopqrstuv"'
    assert youtube_channel_aliases(video_html, video=True) == {
        "https://www.youtube.com/channel/ucabcdefghijklmnopqrstuv"
    }


def test_designer_keys_ignore_profile_tabs():
    """/@ana and /@ana/models are one designer."""
    assert site_key("https://www.printables.com/@Ana_1/models") == site_key("https://www.printables.com/@Ana_1")


def test_memory_survives_restart(tmp_path: Path):
    """Home pages read and dead sites found before a restart are still known."""
    from gift_finder.cli import memory_from_saved
    from gift_finder.models import SiteResult
    from gift_finder.storage import ResultStore

    store = ResultStore(tmp_path / "r.jsonl")
    store.save(SiteResult("a.org", "web", pages_visited=["https://a.org/", "https://a.org/shop"]))
    store.save(SiteResult("b.org", "web", status="dead", note="ERR_NAME_NOT_RESOLVED"))
    memory = memory_from_saved(ResultStore(tmp_path / "r.jsonl"))
    assert memory.page("http://www.a.org/index.html")[0] == "home"
    assert memory.page("https://a.org/shop") is None  # may be read again by a saved page
    assert memory.site_status["b.org"][0] == "dead"


def test_library_chatter_is_kept_off_the_console(tmp_path: Path):
    """Each download request is not shown during a run.

    A first run on Windows printed dozens of ``HTTP Request:`` lines (httpx)
    while the category model downloaded.
    """
    import logging

    from gift_finder.cli import QUIET_LOGGERS, setup_logging

    root = logging.getLogger()
    saved = root.handlers[:], root.level, {name: logging.getLogger(name).level for name in QUIET_LOGGERS}
    try:
        setup_logging(tmp_path, verbose=False)
        for name in QUIET_LOGGERS:
            assert not logging.getLogger(name).isEnabledFor(logging.WARNING)
            assert logging.getLogger(name).isEnabledFor(logging.ERROR)
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], level, levels = saved
        root.setLevel(level)
        for name, old_level in levels.items():
            logging.getLogger(name).setLevel(old_level)
