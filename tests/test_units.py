"""Unit tests for the pure (network-free) parts of gift_finder."""

from pathlib import Path

from gift_finder import detect, inputs, owners, urls
from gift_finder.cli import format_duration
from gift_finder.config import KIND_GIFT, KIND_MEMBERSHIP, KIND_SHOP, CrawlSettings
from gift_finder.models import Bookmark, Signal, Site, SiteResult
from gift_finder.plan import build_plan
from gift_finder.report import price_band, read_rows, write_reports
from gift_finder.storage import PageStore, ResultStore

# -- urls ---------------------------------------------------------------------


def test_host_and_site_key():
    """Hosts drop www.; on a shared host an @handle is the owner."""
    assert urls.host_of("https://www.Example.org/x") == "example.org"
    assert owners.site_key("https://medium.com/@ana/post-1") == "medium.com/@ana"
    assert owners.site_key("https://blog.example.org/a/b") == "blog.example.org"


def test_unwrap_redirect():
    """YouTube redirect wrappers reveal their target."""
    wrapped = "https://www.youtube.com/redirect?event=x&q=https%3A%2F%2Fko-fi.com%2Fabc"
    assert urls.unwrap_redirect(wrapped) == "https://ko-fi.com/abc"


def test_youtube_helpers():
    """Channel links resolve; videos are recognized."""
    assert (
        urls.youtube_channel_url("https://www.youtube.com/@stevemould/videos") == "https://www.youtube.com/@stevemould"
    )
    assert (
        urls.youtube_channel_url("https://youtube.com/channel/UCabc123/about")
        == "https://www.youtube.com/channel/UCabc123"
    )
    assert urls.is_youtube_video("https://youtu.be/abc")
    assert urls.is_youtube_video("https://www.youtube.com/watch?v=abc")
    assert urls.youtube_channel_url("https://www.youtube.com/watch?v=abc") is None


def test_github_helpers():
    """Owners and repos come out of GitHub URLs."""
    assert urls.github_owner("https://github.com/simonw/datasette") == "simonw"
    assert urls.github_repo("https://github.com/simonw/datasette/issues") == "simonw/datasette"
    assert urls.github_owner("https://github.com/sponsors/simonw") is None


def test_normalize_drops_tracking():
    """Tracking parameters, fragments and trailing slashes are removed."""
    assert urls.normalize("https://A.org/shop/?utm_source=x&id=2#top") == "https://a.org/shop?id=2"


# -- inputs -------------------------------------------------------------------


def test_parse_csv_and_exclusion():
    """Raindrop CSV columns are read and excluded collections are skipped."""
    text = (
        "id,title,note,excerpt,url,folder,tags,created\n"
        '1,A,,,https://a.org,Unsorted,"x, y",\n'
        "2,B,,,https://b.org,Wishlist/Electronics,,\n"
        "3,C,,,https://c.org,Gifts / Rose,,\n"
    )
    items = inputs.parse_csv(text)
    assert [b.title for b in items] == ["A", "B", "C"]
    assert items[0].tags == ("x", "y")
    kept = [b for b in items if not inputs.is_excluded(b, ["Wishlist", "Gifts"])]
    assert [b.title for b in kept] == ["A"]


def test_parse_netscape_html():
    """Browser HTML exports keep nested folder paths."""
    text = (
        "<DL><p><DT><H3>Tools</H3><DL><p><DT><H3>PKM</H3><DL><p>"
        '<DT><A HREF="https://obsidian.md" TAGS="pkm">Obsidian</A>'
        '</DL><p></DL><p><DT><A HREF="https://x.org">X</A></DL>'
    )
    items = inputs.parse_netscape_html(text)
    assert items[0] == Bookmark(url="https://obsidian.md", title="Obsidian", folder="Tools/PKM", tags=("pkm",))
    assert items[1].folder == ""


def test_parse_json_and_list(tmp_path: Path):
    """JSON exports and plain URL lists are understood."""
    json_file = tmp_path / "b.json"
    json_file.write_text('{"items":[{"link":"https://a.org","title":"A","collection":{"title":"F"},"tags":["t"]}]}')
    assert inputs.read_bookmarks(json_file)[0].folder == "F"
    txt = tmp_path / "b.txt"
    txt.write_text("https://a.org\nnot a url\nhttps://b.org\n")
    assert [b.url for b in inputs.read_bookmarks(txt)] == ["https://a.org", "https://b.org"]


# -- detect -------------------------------------------------------------------


def test_platform_links_and_text():
    """Platform links and gift phrases become signals with prices."""
    links = [
        ("https://www.patreon.com/x", "Patreon"),
        ("/about", "About"),
        ("https://www.youtube.com/redirect?q=https%3A%2F%2Fko-fi.com%2Fy", "tip"),
    ]
    found = detect.signals_from_links("https://site.org/", links, "site.org")
    assert {s.label for s in found} == {"Patreon", "Ko-fi"}
    text = "Join us! Gift memberships from $40/year. Become a member today. Shop our merch."
    labels = {s.label: s for s in detect.signals_from_text("https://site.org/", text, ["Shop merch"])}
    assert labels["Gift subscription / membership"].giftable
    assert labels["Gift subscription / membership"].price == "$40/year"
    assert "Membership" in labels and "Merch / prints" in labels


def test_jsonld_and_meta():
    """Structured data yields products, events, gift items and sameAs links."""
    html = (
        '<script type="application/ld+json">{"@graph":[{"@type":"Product","name":"Gift Card",'
        '"offers":{"price":"25.00","priceCurrency":"USD"}},{"@type":"Event","name":"Spring Ball"},'
        '{"@type":"Organization","sameAs":["https://opencollective.com/x"]}]}</script>'
        '<meta property="og:type" content="product"><meta property="og:title" content="Tote">'
        '<meta property="product:price:amount" content="18">'
    )
    jsonld = detect.signals_from_jsonld("https://s.org/", html)
    assert any(s.kind == KIND_GIFT and s.price == "25.00 USD" for s in jsonld)
    assert any("Spring Ball" in s.label for s in jsonld)
    assert any(s.label == "Open Collective" for s in jsonld)
    assert all(s.link == "https://s.org/" for s in jsonld if s.label.startswith("Event"))  # page as fallback
    meta = detect.signals_from_meta("https://s.org/p", html)
    assert meta[0].kind == KIND_SHOP and meta[0].price.startswith("18")


def test_shopify_products_put_gift_cards_first():
    """Gift card products lead the Shopify summary."""
    payload = {
        "products": [
            {"title": "Mug", "handle": "mug", "variants": [{"price": "12.00"}]},
            {
                "title": "Digital Gift Card",
                "handle": "gift-card",
                "product_type": "Gift Card",
                "variants": [{"price": "25.00"}],
            },
        ]
    }
    found = detect.signals_from_shopify_products("https://shop.org", payload)
    assert found[0].giftable and found[0].link == "https://shop.org/products/gift-card"
    assert found[1].label == "Product: Mug"


def test_youtube_parsing():
    """Channel data yields external links, Join, and channel from a video."""
    html = (
        '{"url":"https://www.youtube.com/redirect?q=https%3A%2F%2Fwww.patreon.com%2Fabc"}'
        '"sponsorButton" {"url":"https://example.org/"} "canonicalBaseUrl":"/@maker"'
    )
    links = detect.youtube_links(html)
    assert "https://www.patreon.com/abc" in links and "https://example.org/" in links
    assert detect.youtube_has_join(html)
    assert detect.youtube_channel_from_video(html) == "https://www.youtube.com/@maker"


def test_funding_yml():
    """FUNDING.yml values expand to URLs."""
    text = 'github: [alice, bob]\npatreon: carol # note\ncustom: ["example.org/donate"]\n'
    found = detect.parse_funding_yml(text)
    assert "https://github.com/sponsors/alice" in found
    assert "https://www.patreon.com/carol" in found
    assert "https://example.org/donate" in found


# -- plan, storage, report ---------------------------------------------------------


def test_build_plan_routes_bookmarks():
    """Bookmarks are grouped, routed or skipped as configured."""
    settings = CrawlSettings(include_github=True)
    bookmarks = [
        Bookmark("https://a.org/x"),
        Bookmark("https://a.org/y"),
        Bookmark("https://www.patreon.com/z"),
        Bookmark("https://en.wikipedia.org/wiki/A"),
        Bookmark("https://www.youtube.com/@chan"),
        Bookmark("https://www.youtube.com/watch?v=1"),
        Bookmark("https://github.com/o/r"),
        Bookmark("https://b.org", folder="Gifts"),
        Bookmark("https://www.amazon.com/dp/B0"),
    ]
    plan = build_plan(bookmarks, ["Gifts"], settings)
    assert "en.wikipedia.org" not in plan.sites
    assert plan.sites["a.org"].bookmarks == []  # site-wide row, nothing saved there
    assert {"page:a.org/x", "page:a.org/y"} <= set(plan.sites)
    grouped = build_plan(bookmarks, ["Gifts"], CrawlSettings(include_github=True, per_page=False))
    assert len(grouped.sites["a.org"].bookmarks) == 2
    assert "saved:patreon.com/z" in plan.direct and "saved:patreon.com/z" not in plan.sites
    assert "youtube:@chan" in plan.sites and "github:o" in plan.sites
    assert any(k.startswith("youtube-video:") for k in plan.sites)
    assert plan.sites["wikipedia:a"].source == "wikipedia"
    assert plan.skipped == {"Excluded folder": 1}
    assert plan.direct["saved:amazon.com/dp/b0"].status == "not-crawled"


# -- edge cases found by comparing with the hand-made gift sheet -------------------


def test_saved_platform_pages_stay_separate():
    """Each Patreon creator, Etsy shop and Steam game keeps its own row."""
    plan = build_plan(
        [
            Bookmark("https://www.patreon.com/3blue1brown"),
            Bookmark("https://www.patreon.com/c/boochaces/home"),
            Bookmark("https://www.patreon.com/boochaces/posts"),
            Bookmark("https://www.etsy.com/shop/StefsPrints"),
            Bookmark("https://www.etsy.com/shop/RileeJSmithCo"),
            Bookmark("https://store.steampowered.com/app/400/Portal"),
            Bookmark("https://store.steampowered.com/app/553420/TUNIC"),
            Bookmark("https://www.eventbrite.com/o/keswick-cycle-62162985083"),
        ],
        [],
        CrawlSettings(),
    )
    assert set(plan.direct) == {
        "saved:patreon.com/3blue1brown",
        "saved:patreon.com/boochaces",
        "saved:etsy.com/shop/stefsprints",
        "saved:etsy.com/shop/rileejsmithco",
        "saved:store.steampowered.com/app/400/portal",
        "saved:store.steampowered.com/app/553420/tunic",
        "saved:eventbrite.com/o/keswick-cycle-62162985083",
    }
    assert len(plan.direct_sites["saved:patreon.com/boochaces"].bookmarks) == 2


def test_owners_learned_from_saved_links():
    """Shared-host links group by owner only where the saved links cluster.

    Every URL is from the maintainer's Raindrop export. Before, a fixed list
    of "not a name" words put all 85 Printables contests in one row
    (``/contest`` was taken for an owner) and all searches in another.
    """
    saved = [
        "https://www.printables.com/contest/8-practical-models",
        "https://www.printables.com/contest/7-everyday-life-necessities",
        "https://www.printables.com/contest/4-lights-and-3d-printing",
        "https://www.google.com/search?q=garden+loppers",
        "https://www.google.com/search?q=pruning+snips+garden+clippers",
        "https://bookshop.org/p/books/order-without-design-how-markets-shape-cities-alain-bertaud/11603279",
        "https://bookshop.org/p/books/power-to-the-public-the-promise-of-public-interest-technology/18896185",
        "https://bookshop.org/p/books/the-model-thinker-what-you-need-to-know-to-make-data-work-for-you-scott-e-page/f4d1607248ec8c6b",
        "https://old.reddit.com/r/ObsidianMD/comments/qbrruf/seeking_help_with_templaters_create_new_function",
        "https://old.reddit.com/r/ObsidianMD/comments/qp28ob/object_oriented_notes",
        "https://old.reddit.com/r/Anki/",
        "https://old.reddit.com/r/Anki/comments/v3ebs3/what_is_your_study_routinesystemworkflow_like",
        "https://old.reddit.com/r/minnesota/",
        "https://docs.google.com/document/d/16wKEfYBbd7pcHbs3UmT9iMSiqqkXggZgXAc0sybzMRc/edit",
        "https://docs.google.com/document/d/16wKEfYBbd7pcHbs3UmT9iMSiqqkXggZgXAc0sybzMRc/edit?usp=embed_facebook",
        "https://docs.google.com/document/d/1DMRg097Bs_0I_I0kRwAvWULjTucIywbzUxA2bKdw4-s/edit",
        "https://www.patreon.com/c/boochaces/home",
        "https://www.patreon.com/boochaces/posts",
        "https://www.patreon.com/indigotraveller",
        "https://www.printables.com/@HandsOnKatie_827995/models",
    ]
    owners.learn_owners(saved)
    keys = {url: owners.site_key(url) for url in saved}
    assert len({keys[u] for u in saved[:3]}) == 3  # each contest stands alone
    assert keys[saved[3]] != keys[saved[4]]  # so does each search
    assert len({keys[u] for u in saved[5:8]}) == 3  # and each book
    assert keys[saved[8]] == keys[saved[9]] == "old.reddit.com/r/obsidianmd"
    assert keys[saved[10]] == keys[saved[11]] == "old.reddit.com/r/anki"
    assert keys[saved[12]] == "old.reddit.com/r/minnesota"  # alone, keyed by itself
    assert keys[saved[13]] == keys[saved[14]] != keys[saved[15]]  # one doc, two addresses
    assert keys[saved[16]] == keys[saved[17]] == "patreon.com/boochaces"  # [[owner_alias]] strips /c/
    assert owners.site_root(saved[16]) == "https://www.patreon.com/boochaces"
    assert keys[saved[19]] == "printables.com/@handsonkatie_827995"  # an @handle is always the owner
    assert owners.site_root(saved[0]) == saved[0]


def test_lone_shared_host_links_are_items():
    """A lone link on a shared host reads only that page; wrapped embeds are unwrapped first."""
    plan = build_plan(
        [
            Bookmark("https://vimeo.com/api/oembed.xml?url=https://vimeo.com/296879266"),
            Bookmark("https://sites.google.com/view/tonys-lists/home?authuser=0"),
            Bookmark("https://sites.google.com/view/tonys-lists"),
            Bookmark("https://sites.google.com/view/datafestphilly/home"),
            Bookmark("https://sites.google.com/view/ithacollapseniks/home"),
        ],
        [],
        CrawlSettings(per_page=False),
    )
    assert plan.sites["vimeo.com/296879266"].source == "item"
    assert plan.sites["sites.google.com/view/datafestphilly/home"].source == "item"
    tony = plan.sites["sites.google.com/view/tonys-lists"]
    assert tony.source == "web" and tony.start_url == "https://sites.google.com/view/tonys-lists"
    assert len(tony.bookmarks) == 2


def test_subdomain_tenants():
    """Substack posts key on the subdomain; a lone link on a shared host keys on itself."""
    assert owners.site_key("https://sambowman.substack.com/p/things") == "sambowman.substack.com"
    assert owners.site_key("https://makerworld.com/en/models/441862-ninja") == "makerworld.com/en/models/441862-ninja"
    assert urls.same_site("join.wildones.org", "hgcny.wildones.org")
    assert urls.same_site("subscribe.makezine.com", "makezine.com")
    assert not urls.same_site("ana.substack.com", "bo.substack.com")
    assert not urls.same_site("a.co.uk", "b.co.uk")
    assert not urls.same_site("127.0.0.2", "127.0.0.3")


def test_3d_models_and_wikipedia_are_routed():
    """3D models go to their designer; Wikipedia articles to the official site."""
    plan = build_plan(
        [
            Bookmark("https://www.printables.com/model/217417-articulated-axolotl"),
            Bookmark("https://thangs.com/designer/LoftedGoods"),
            Bookmark("https://www.thingiverse.com/thing:4679744"),
            Bookmark("https://en.wikipedia.org/wiki/Secret_Hitler"),
            Bookmark("https://en.wikipedia.org/wiki/Special:Random"),
        ],
        [],
        CrawlSettings(),
    )
    sources = {k: s.source for k, s in plan.sites.items()}
    assert sources["model3d:printables.com/model/217417-articulated-axolotl"] == "model3d"
    assert sources["designer:thangs.com/designer/loftedgoods"] == "designer"
    assert sources["model3d:thingiverse.com/thing:4679744"] == "model3d"
    assert sources["wikipedia:secret_hitler"] == "wikipedia"
    assert sources["en.wikipedia.org"] == "web"  # non-article pages are crawled too
    off = build_plan([Bookmark("https://www.printables.com/model/1-x")], [], CrawlSettings(models_3d=False))
    assert not off.sites
    assert off.direct["skipped:https://www.printables.com/model/1-x"].status == "skipped"


def test_designer_profiles():
    """Designer profile links are recognized on each 3D site."""
    assert detect.is_designer_profile("https://www.printables.com/@Ana_123")
    assert detect.is_designer_profile("https://makerworld.com/en/@ana/upload")
    assert detect.is_designer_profile("https://thangs.com/designer/Micropolitan")
    assert detect.is_designer_profile("https://cults3d.com/en/users/ana/creations")
    assert detect.is_designer_profile("https://www.thingiverse.com/ana/designs")
    assert not detect.is_designer_profile("https://www.printables.com/model/1-x")
    links = [("/model/2-y", "Other"), ("/@Ana_123/models", "Ana")]
    assert (
        detect.designer_profile("https://www.printables.com/model/1-x", links)
        == "https://www.printables.com/@Ana_123/models"
    )


def test_wikipedia_official_site():
    """The infobox website wins over the external-links entry."""
    html = (
        '<td class="infobox-data"><span class="url"><a rel="nofollow" class="external text" '
        'href="https://www.cardsagainsthumanity.com/">cardsagainsthumanity.com</a></span></td>'
        '<li><a href="https://other.example/">Official website</a></li>'
    )
    assert detect.wikipedia_official_site(html) == "https://www.cardsagainsthumanity.com/"
    assert detect.wikipedia_official_site('<a href="https://x.org">Official website</a>') == "https://x.org"
    commons = '<span class="url"><a href="https://commons.wikimedia.org/x">c</a></span>'
    assert detect.wikipedia_official_site(commons) is None


def test_prices_from_sheet():
    """Every price format seen in the hand-made sheet is read whole."""
    cases = {
        "$15 per dance, $25 for a double": "$15 per dance; $25",
        "$5, $10, $25, $50 or $100": "$5; $10; $25",
        "$2-5 sliding scale": "$2-5",
        "$925 + $70 registration (PRO $1,425 + $70)": "$925; $70; $1,425",
        "2 GB $20/yr; 6 GB $60/yr": "$20/yr; $60/yr",
        "$5 per packet": "$5 per packet",
        "\u00a38 per month": "\u00a38 per month",
    }
    for text, expected in cases.items():
        assert detect.find_price(text) == expected, text


def test_new_follow_words():
    """Pages the sheet found by hand are now followed."""
    from gift_finder.crawler import follow_priority, guess_kind

    for url in (
        "https://lynettebye.com/coaching",
        "https://syracusecountrydancers.org/upcoming-dances",
        "https://onondagaskiclub.org/Trips",
        "https://zotero.org/storage",
        "https://menloinnovations.com/tours-and-workshops/factory-tours",
    ):
        assert follow_priority(url, "") is not None, url
    assert guess_kind("Tickets https://example.org/x") == "Tickets / event"
    assert guess_kind("Read more https://example.org/x") is None


def test_new_phrases_and_platforms():
    """Coaching, trips, CSA and booking links are detected."""
    text = (
        "Book a free call to start 1:1 coaching. Join our club trips to Telluride. "
        "Join our CSA this spring. You can buy it as a gift."
    )
    labels = {s.label for s in detect.signals_from_text("https://x.org/", text)}
    assert {"Coaching / sessions", "Trip / tour / retreat", "Order online / CSA", "Can be bought as a gift"} <= labels
    found = detect.signals_from_links("https://x.org/", [("https://calendly.com/kg/coaching", "Book")], "x.org")
    assert found[0].kind == "Coaching / service"


def test_store_roundtrip(tmp_path: Path):
    """Results survive a restart; the latest line wins; damaged lines are skipped."""
    path = tmp_path / "results.jsonl"
    store = ResultStore(path)
    store.save(SiteResult(key="a.org", source="web", status="error"))
    store.save(SiteResult(key="a.org", source="web", signals=[Signal("Donation", "x", "u")]))
    with path.open("a") as handle:
        handle.write("{broken\n")
    again = ResultStore(path)
    assert again.all()["a.org"].status == "ok" and again.all()["a.org"].signals[0].label == "x"
    assert again.done_keys() == {"a.org"}


def test_page_store_restores_pages_of_finished_rows(tmp_path: Path):
    """A later run gets back each page under every address, except pages of rows it redoes."""
    from gift_finder.memory import SITE, RunMemory

    memory = RunMemory()
    found = [Signal("Gift option", "Gift card", "https://a.org/shop")]
    memory.remember(["https://a.org/store", "https://a.org/shop"], SITE, found, [("/gift-cards", "Gift cards")])
    memory.remember(["https://b.org/about"], SITE, [], [])
    store = PageStore(tmp_path / "pages.jsonl")
    store.save_row(
        SiteResult(key="a.org", source="web", pages_visited=["https://a.org/shop"]), memory, lambda url, links: links
    )
    store.save_row(
        SiteResult(key="b.org", source="web", pages_visited=["https://b.org/about"]), memory, lambda url, links: links
    )
    store.save_row(
        SiteResult(key="page:a.org/x", source="page", pages_visited=["https://a.org/shop"]), memory, lambda u, x: x
    )
    with store.path.open("a") as handle:
        handle.write("{broken\n")
    assert store.path.read_text().count("\n") == 3  # a page shared by two rows is saved once
    later = RunMemory()
    assert PageStore(store.path).load_into(later, skip_rows=["b.org"]) == 1
    owner, signals, links = later.page("http://www.a.org/store")
    assert owner == SITE and signals == found and links == [("/gift-cards", "Gift cards")]
    assert later.page("https://b.org/about") is None


def test_reusable_links_keep_only_what_a_reusing_row_follows():
    """Saved pages keep shop, link-in-bio and short links, and drop the rest."""
    from gift_finder.crawler import reusable_links

    links = [
        ("/shop", "Shop"),
        ("/blog/2024/recipe", "Read more"),
        ("https://linktr.ee/maker", "Links"),
        ("https://bit.ly/abc", "Tickets"),
        ("https://twitter.com/maker", "Twitter"),
    ]
    assert reusable_links("https://a.org/", links) == [links[0], links[2], links[3]]


def test_database_rows(tmp_path: Path):
    """Every saved link gets a row; finds carry their saved link; nothing is ranked."""
    gift = SiteResult(
        key="g.org",
        source="web",
        signals=[Signal(KIND_GIFT, "Gift card", "https://g.org/", giftable=True, price="$25")],
    )
    member = SiteResult(key="m.org", source="web", signals=[Signal(KIND_MEMBERSHIP, "Membership", "u")])
    sites = {
        "g.org": Site("g.org", "https://g.org", [Bookmark("https://g.org", "G", "Shops", ("x",), "2026-01-02")]),
        "m.org": Site("m.org", "https://m.org", [Bookmark("https://m.org", "M")]),
        "p.org": Site("p.org", "https://p.org", [Bookmark("https://p.org", "Pending")]),
    }
    paths = write_reports(tmp_path, {"g.org": gift, "m.org": member}, sites)
    finds = read_rows(paths["database"], "finds")
    assert {f["title"] for f in finds} == {"Gift card: g.org", "Membership: m.org"}  # a bare label names its site
    card = next(f for f in finds if f["title"] == "Gift card: g.org")
    assert (card["giftable"], card["physical"], card["price_band"], card["folder"], card["saved"]) == (
        "yes",
        "no",
        "25 to 50",
        "Shops",
        "2026-01-02",
    )
    assert "score" not in card
    assert (card["price_amount"], card["price_currency"], card["price_assumed"], card["price_usd"]) == (
        25.0,
        "USD",
        "yes",
        25.0,
    )
    assert {r["currency"] for r in read_rows(paths["database"], "rates")} >= {"USD", "GBP", "EUR"}
    links = {r["url"]: r for r in read_rows(paths["database"], "saved_links")}
    assert links["https://p.org"]["status"] == "not checked yet" and links["https://g.org"]["finds"] == 1
    meta = __import__("json").loads(paths["metadata"].read_text())
    assert "price_band" in meta["databases"]["gift_finds"]["tables"]["finds"]["facets"]


def test_price_bands():
    """Amounts, already in the chosen currency, fall into bands for filtering."""
    assert [price_band(v) for v in (0.0, 12.0, 25.0, 1425.0, None)] == [
        "Free",
        "under 25",
        "25 to 50",
        "250 and up",
        "unknown",
    ]


def test_home_page_variants_are_one_row():
    """Any spelling of a site's home page is the site-wide row, not a second crawl."""
    from gift_finder.plan import is_home_page

    for url in (
        "https://a.org",
        "https://a.org/",
        "http://www.a.org/index.html",
        "https://a.org/?utm_source=x&fbclid=1#top",
        "https://a.org/index.php",
    ):
        assert is_home_page(url), url
    for url in ("https://a.org/shop", "https://a.org/?lang=en", "https://a.org/about/index.html"):
        assert not is_home_page(url), url
    assert urls.canonical("http://www.A.org/About/index.html?utm_source=x") == "a.org/About"
    plan = build_plan(
        [Bookmark("http://www.a.org/index.html?utm_source=x"), Bookmark("https://a.org/shop")], [], CrawlSettings()
    )
    assert list(plan.sites) == ["a.org", "page:a.org/shop"]
    assert len(plan.sites["a.org"].bookmarks) == 1


def test_needs_browser():
    """Only near-empty pages that look like script apps are reopened in the browser."""
    assert detect.needs_browser('<div id="root"></div><script src=a.js></script>', "")
    assert detect.needs_browser("<noscript>You need to enable JavaScript to run this app.</noscript>", "x")
    assert not detect.needs_browser("<p>Make a donation.</p>", "Make a donation.")


def test_common_words_need_a_link_or_button():
    """Words like "workshop" or "gift cards" in prose are not findings; on a button they are."""
    prose = (
        "Our team retreats were great. Employees can earn gift cards. We ran workshops last year "
        "and you can donate your old bike to a neighbor. Pre-order seedlings now."
    )
    assert detect.signals_from_text("https://a.org/", prose) == []
    labels = {
        s.label
        for s in detect.signals_from_text("https://a.org/", prose, ["Gift Cards", "Workshops", "Donate", "Tickets"])
    }
    assert labels == {"Gift card", "Course / workshop", "Donation", "Tickets / event"}
    long_link = "A very long article title that happens to mention workshops " * 3
    assert detect.signals_from_text("https://a.org/", "", [long_link]) == []


def test_store_needs_products_and_is_reported_once():
    """WordPress with WooCommerce loaded but nothing for sale is not a store."""
    blog = '<link href="/wp-content/plugins/woocommerce/style.css"><article>News</article>'
    shop = blog + '<button class="add_to_cart_button">Add to cart</button>'
    assert detect.detect_store("https://a.org/blog/post", blog) is None
    store = detect.detect_store("https://a.org/shop/mug", shop)
    assert store.label == "WooCommerce store" and store.link == "https://a.org/"
    many = [Signal("App", "App Store", "u", link=f"https://apps.apple.com/app/id{i}") for i in range(50)]
    assert len(detect.cap_per_label(many)) == 10


def test_jsonld_offers_are_not_separate_findings():
    """A product's Offer is its price, not a second finding."""
    html = (
        '<script type="application/ld+json">{"@type":"Product","name":"Mug",'
        '"offers":{"@type":"Offer","price":"12","priceCurrency":"USD"}}</script>'
        '<script type="application/ld+json">{"@type":"AggregateOffer"}</script>'
    )
    found = detect.signals_from_jsonld("https://a.org/", html)
    assert [(s.label, s.price) for s in found] == [("Product: Mug", "12.00 USD")]


def test_jsonld_skips_what_cannot_be_bought():
    """Past or cancelled events, sold-out items, free apps and variants are left out."""

    def block(obj):
        """Wrap an object in a JSON-LD script tag."""
        import json as _json

        return f'<script type="application/ld+json">{_json.dumps(obj)}</script>'

    html = "".join(
        block(o)
        for o in [
            {"@type": "Event", "name": "Old Dance", "startDate": "2025-03-01"},
            {
                "@type": "Event",
                "name": "Spring Dance",
                "startDate": "2027-04-01T19:00",
                "offers": {"price": "0", "priceCurrency": "USD"},
            },
            {"@type": "Event", "name": "Gone", "startDate": "2027-05-01", "eventStatus": "EventCancelled"},
            {
                "@type": "Product",
                "name": "Mug",
                "offers": {"price": 12, "availability": "https://schema.org/OutOfStock"},
            },
            {"@type": "SoftwareApplication", "name": "Free tool", "offers": {"price": 0}},
            {"@type": "SoftwareApplication", "name": "Paid tool", "offers": {"price": 5, "priceCurrency": "USD"}},
            {"@type": "ProductGroup", "name": "Tee", "hasVariant": [{"@type": "Product", "name": "Tee - S"}]},
            {
                "@type": "Product",
                "name": "Tee",
                "offers": {"price": "20"},
                "brand": {"@type": "Product", "name": "Not this"},
            },
        ]
    )
    found = {s.label: s for s in detect.signals_from_jsonld("https://a.org/e", html, today="2026-12-05")}
    assert set(found) == {"Event: Spring Dance", "App: Paid tool", "Product: Tee"}
    assert found["Event: Spring Dance"].price == "Free" and found["Event: Spring Dance"].snippet == "Starts 2027-04-01"
    assert not found["Event: Spring Dance"].giftable


def test_shopify_gift_cards_addons_and_currency():
    """Only real gift cards count; add-ons, free and sold-out items are skipped; currency is shown."""
    payload = {
        "products": [
            {"title": "Pokemon Puzzle", "handle": "p", "tags": ["gift idea"], "variants": [{"price": "12.00"}]},
            {"title": "Shipping Protection", "handle": "s", "variants": [{"price": "3.50"}]},
            {"title": "Store Gift Card", "handle": "g", "product_type": "Gift Card", "variants": [{"price": "25.00"}]},
            {"title": "Freebie", "handle": "f", "variants": [{"price": "0.00"}]},
            {"title": "Sold out tee", "handle": "t", "variants": [{"price": "20", "available": False}]},
        ]
    }
    found = detect.signals_from_shopify_products("https://s.org", payload, currency="CAD")
    assert [(f.label, f.price, f.giftable) for f in found] == [
        ("Gift card: Store Gift Card", "25.00 CAD", True),
        ("Product: Pokemon Puzzle", "12.00 CAD", False),
    ]
    assert detect.shopify_currency('Shopify.currency = {"active":"CAD","rate":"1.0"};') == "CAD"


def test_citations_and_affiliate_links():
    """Links to other people's posts are not support options; affiliate wrappers are removed."""
    links = [
        ("https://someone.substack.com/p/an-essay", "a great essay"),
        ("https://mine.substack.com/subscribe", "Newsletter"),
        ("https://other.substack.com/p/x", "Subscribe to my newsletter"),
        ("https://go.skimresources.com?id=1&url=https%3A%2F%2Fwww.etsy.com%2Flisting%2F9", "Buy"),
    ]
    found = detect.signals_from_links("https://blog.org/", links, "blog.org")
    assert [s.link for s in found] == [
        "https://mine.substack.com/subscribe",
        "https://other.substack.com/p/x",
        "https://www.etsy.com/listing/9",
    ]


def test_phrase_findings_link_to_the_button():
    """A finding from a link points at that link, not just the page."""
    found = detect.signals_from_text("https://a.org/", "", [("Gift Cards", "/gift-cards")])
    assert found[0].link == "https://a.org/gift-cards"
    assert detect.signals_from_text("https://a.org/x", "Buy tickets now")[0].link == "https://a.org/x"


# -- found by reading saved sites by hand (December 2026) -------------------------------


def test_wishlists_fundraisers_and_merch_stores():
    """Wishlists are giftable; PayPal fundraisers and Spreadshop stores are recognized."""
    links = [
        ("https://www.amazon.com/hz/wishlist/ls/1VQS?ref_=wl_share", "Our Amazon Wishlist"),
        ("http://paypal.com/us/fundraiser/charity/3496012", "Fee Free Donation"),
        ("https://remnote.myspreadshop.com/", "Merchandise"),
    ]
    found = {s.label: s for s in detect.signals_from_links("https://x.org/", links, "x.org")}
    assert found["Amazon wishlist"].giftable and "PayPal fundraiser" in found and "Spreadshop" in found


def test_buttons_shops_and_honor_gifts():
    """Buy buttons, gift credit, subscriptions, commissions and honor gifts are found."""
    actions = [
        ("Buy Now", "/product/book"),
        ("Gift Credit", "/products/gift"),
        ("Subscriptions", "/subs"),
        ("Commissions", "/commissions"),
        ("Book an Appointment", "/book"),
        ("Swag", "https://store.x.org"),
    ]
    labels = {s.label for s in detect.signals_from_text("https://x.org/", "", actions)}
    assert labels == {"For sale", "Gift card", "Subscription", "Commissions", "Bookable service", "Merch / prints"}
    text = "Plans start at $4.50/month. Make a gift in honor of a loved one. Gift wrapping available."
    labels = {s.label for s in detect.signals_from_text("https://x.org/", text)}
    assert {"Paid plan", "Gift donation in someone's honor", "Gift wrapping available"} <= labels
    honor = next(s for s in detect.signals_from_text("https://x.org/", text) if "honor" in s.label)
    assert honor.giftable


def test_account_and_mailing_list_links_are_not_offers():
    """ "Register" to an account page and "Join" to a mailing list are not findings."""
    actions = [
        ("Register", "https://www.tacny.org/register/"),
        ("Join TACNY", "https://visitor.r20.constantcontact.com/manage/optin?v=1"),
        ("Donate", "mailto:info@x.org"),
    ]
    assert detect.signals_from_text("https://x.org/", "", actions) == []


def test_small_shop_pages_and_meta_descriptions():
    """A plain page listing priced items, and a pop-up shop named only in the description."""
    shop = "Pyrex Cup Set, set of 2, 1 available $35.00 Turtle Dish $18.00 Cornucopias $45.00"
    found = detect.items_for_sale("https://f.carrd.co/", shop, [], "")
    assert found[0].label == "Items for sale" and found[0].price == "$18 to $45"
    article = '<meta property="og:type" content="article">'
    assert detect.items_for_sale("https://n.com/a", shop, [], article) == []
    html = '<meta name="description" content="Pop-up fine art gallery featuring handmade and local art">'
    assert [s.label for s in detect.analyse_page("https://a.com/", "Hours", [], html, "a.com")] == ["Market / pop-up"]
    assert detect.monetization("https://h.net/", '<link rel="monetization" href="https://wallet.example/x">')


def test_careers_and_support_desks_are_not_followed():
    """Careers, logins and help desks are skipped even though they say "join" or "support"."""
    from gift_finder.crawler import follow_priority

    for url, text in [
        ("https://h.com/join-our-team/", "Join Our Team"),
        ("https://h.com/careers/", "Careers"),
        ("https://p.com/pages/contact-us", "Tech Support"),
        ("https://p.com/account/login", "Log in"),
    ]:
        assert follow_priority(url, text) is None, text
    assert follow_priority("https://r.com/commissions/", "Commissions") == 1
    assert follow_priority("https://x.org/subscriptions", "Subscriptions") == 1


def test_owner_stores_on_other_hosts_and_amp_links():
    """A site's store on another host is followed; AMP cache links point to the real site."""
    assert urls.same_owner("remnote.myspreadshop.com", "www.remnote.com")
    assert urls.same_owner("fluidkitchen-shop3.carrd.co", "fluidkitchen.carrd.co")
    assert not urls.same_owner("appleseed.org", "apple.com")
    assert not urls.same_owner("other.carrd.co", "fluidkitchen.carrd.co")
    assert (
        urls.unwrap_archive("https://www-moneyonthemind-org.cdn.ampproject.org/") == "https://www.moneyonthemind.org/"
    )
    assert (
        urls.unwrap_archive("https://www.google.com/amp/s/www.bbc.com/news/x.amp") == "https://www.bbc.com/news/x.amp"
    )


def test_format_duration_reads_like_speech():
    """Spans read as minutes, then hours and minutes, then days, hours, and minutes."""
    assert format_duration(0) == "0 min"
    assert format_duration(45 * 60) == "45 min"
    assert format_duration(60 * 60) == "1 hr"
    assert format_duration(65 * 60) == "1 hr, 5 min"
    assert format_duration(25 * 3600 + 12 * 60) == "1 day, 1 hr, 12 min"
    assert format_duration(2 * 86400 + 5 * 60) == "2 days, 5 min"
