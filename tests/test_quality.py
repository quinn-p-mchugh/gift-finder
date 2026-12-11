"""Find quality and currency: each case comes from a real run's results.

The run checked 200 saved links (December 2026). Snippets and links below
are copied from its results.jsonl.
"""

import zipfile
from pathlib import Path

import pytest

from gift_finder import detect
from gift_finder.config import (
    KIND_BOOK,
    KIND_COURSE,
    KIND_DIGITAL,
    KIND_DONATION,
    KIND_EVENT,
    KIND_GIFT,
    KIND_MEMBERSHIP,
    KIND_SERVICE,
    KIND_SHOP,
    PHRASE_RULES,
)
from gift_finder.models import Signal
from gift_finder.prices import parse_price
from gift_finder.rates import SOURCE_BUNDLED, SOURCE_DOWNLOADED, load_rates
from gift_finder.tidy import tidy
from gift_finder.titles import display_title, slug_title, trim_snippet


def phrase(label, snippet, link="https://a.org/", page="https://a.org/", kind="Tickets / event", price=""):
    return Signal(kind, label, page, link=link, snippet=snippet, method="phrase", price=price)


def rule_matches(label, text):
    return any(r.pattern.search(text) for r in PHRASE_RULES if r.label == label)


# -- phrase rules ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "text"),
    [
        ("Trip / tour / retreat", "Product Tour Explore at your own pace"),  # helpscout.com menu
        ("Trip / tour / retreat", "Inside a Utility-Scale Solar Plant: A 3D Tour"),  # heatspring.com
        ("Trip / tour / retreat", "Retreat Program Supervisor"),  # a job on aee.org
        ("Trip / tour / retreat", "Trip and Tuition-Related Insurance"),  # outwardbound.org
        ("Trip / tour / retreat", "Virtual Tours"),  # farmtransparency.org
        ("Registration open", "Forum Registration"),  # stepmania.com
        ("Registration open", "LOGIN / REGISTRATION"),  # thecynefin.co
        ("Registration open", "registration@skoll.org"),  # skoll.org
        ("Merch / prints", "Remove poster image"),  # an image button on earthaven.org
        ("Paid plan / upgrade", "LSU Ag Center GH and Storage Plan (pdf)"),  # builditsolar.com
        ("Course / workshop", "Garage/Workshop Sunspace"),  # builditsolar.com
        ("Course / workshop", "Course Creators"),  # senja.io
        ("Tip / support", "Support us in demanding affordable, renewable energy"),  # 350.org campaign text
    ],
)
def test_narrowed_rules_skip_what_sells_nothing(label, text):
    """Words that looked like offers in a real run but were menus, jobs or tools."""
    assert not rule_matches(label, text)


@pytest.mark.parametrize(
    ("label", "text"),
    [
        ("Trip / tour / retreat", "Tours"),  # crmpi.org
        ("Trip / tour / retreat", "Tours and Camping"),  # earthaven.org
        ("Registration open", "REGISTER NOW"),  # caribbeanagroforestry.org
        ("Merch / prints", "Merchandise Store"),  # citizensclimate.org
        ("Course / workshop", "Online Courses"),  # solarenergy.org
        ("Course / workshop", "Mood Management Course"),  # cci.health.wa.gov.au
        ("Course / workshop", "Course Offerings"),  # iirp.edu
        ("Tip / support", "Support us on Patreon Wishlist us on Steam"),  # projectoutfox.com
    ],
)
def test_narrowed_rules_keep_real_offers(label, text):
    """The same rules still find the offers people would want."""
    assert rule_matches(label, text)


# -- detectors ------------------------------------------------------------------


def test_platform_footer_links_are_not_finds():
    """A Substack custom domain's footer links to substack.com's own pages, not the writer's."""
    links = [
        ("https://substack.com/tos", "Terms of Use"),
        ("https://substack.com/app/app-store-redirect?utm_campaign=app-marketing", ""),
        ("https://substack.com/", ""),
        ("https://www.beehiiv.com/?via=carrd-templates/", ""),
        ("https://gumroad.com/signup?referrer=deadcash/", ""),
        ("https://www.udemy.com/terms/privacy/", "View Privacy Policy"),
        ("https://visualframeworks.substack.com/", "Subscribe for updates"),
        ("https://markbowley.gumroad.com/l/carrd-testimonials", ""),
        ("https://github.com/sponsors/elearningplugins", "Keep This Site Free"),
    ]
    found = detect.signals_from_links("https://news.fairerfields.org/", links, "news.fairerfields.org")
    assert [s.link for s in found] == [
        "https://visualframeworks.substack.com/",
        "https://markbowley.gumroad.com/l/carrd-testimonials",
        "https://github.com/sponsors/elearningplugins",
    ]


def test_discounts_are_not_prices():
    """outwardbound.org: "Save up to $2,000 on select upcoming courses"."""
    assert detect.find_price("Save up to $2,000 on select upcoming courses for a limited time.") == ""
    assert detect.find_price("Get $10 off your first box") == ""
    assert detect.find_price("Gift Card from $10.00 Give the gift") == "$10.00"


def test_shopify_products_are_filed_by_type():
    """forestschools.com sells trainings and betterfarming.co.uk booklets through Shopify."""
    payload = {
        "products": [
            {
                "title": "Level 3 Forest Schools Leader Training",
                "handle": "l3",
                "product_type": "In Person Training",
                "variants": [{"price": "1397.00", "available": True}],
            },
            {
                "title": "No. 18 Bananas",
                "handle": "b",
                "product_type": "Booklet",
                "variants": [{"price": "10.00", "available": True}],
            },
            {
                "title": "Logo Mug",
                "handle": "m",
                "product_type": "Mug",
                "variants": [{"price": "18.50", "available": True}],
            },
            {
                "title": "Digital Gift Card",
                "handle": "g",
                "product_type": "gift_card",
                "variants": [{"price": "10.00", "available": True}, {"price": "50.00", "available": True}],
            },
        ]
    }
    found = {s.label: s for s in detect.signals_from_shopify_products("https://s.org", payload, currency="GBP")}
    assert found["Product: Level 3 Forest Schools Leader Training"].kind == KIND_COURSE
    assert found["Product: No. 18 Bananas"].kind == KIND_BOOK
    assert found["Product: Logo Mug"].kind == KIND_SHOP
    assert found["Gift card: Digital Gift Card"].price == "from 10.00 GBP"


def _product(name: str, link: str, method: str = "jsonld", product_type: str = "") -> Signal:
    """Build a product find as a store's page or catalogue gives it.

    Args:
        name: The product's name.
        link: The link to the product.
        method: How it was found.
        product_type: The Shopify product type, if any.

    Returns:
        A physical shop find.
    """
    return Signal(KIND_SHOP, f"Product: {name}", link, link, "$10.00", product_type, False, method)


@pytest.mark.parametrize(
    ("name", "link", "kind"),
    [
        ("STA Associate Membership Gift", "https://sandplay.org/product/sta-gift", KIND_GIFT),
        ("Sponsor Rusty", "https://bestfriends.org/products/sponsor-rusty", KIND_DONATION),
        ("Choose the Amount", "https://exitinternational.net/store/product/donations/", KIND_DONATION),
        ("Digital Project Wake Up Film Screening (Campus)", "https://activeminds.org/shop/screening", KIND_EVENT),
        ("Turnkey Installation Service", "https://us.ecoflow.com/products/turnkey-installation", KIND_SERVICE),
        ("Solar Installer Carrd Template", "https://templatery.carrd.co/#solar", KIND_DIGITAL),
        ("Coupon Popup", "https://www.commoninja.com/widgets/coupon-popup", KIND_DIGITAL),
        ("Monthly Print & Digital", "https://strangematters.coop/products/monthly", KIND_MEMBERSHIP),
        ("SpendScan", "https://spendscan.app/pricing", KIND_MEMBERSHIP),
        ("Without Sanctuary: Lynching Photography in America (Signed)", "https://withoutsanctuary.com/p/1", KIND_BOOK),
        ("Gift Box! 20 Books for only $100!", "https://pmpress.org/products/gift-box-20-books", KIND_BOOK),
        ("My Mom: An Interview Journal", "https://www.thriftbooks.com/w/my-mom/", KIND_BOOK),
        (
            "The Precipice: Existential Risk and the Future of Humanity",
            "https://impactbooks.store/products/p",
            KIND_BOOK,
        ),
    ],
)
def test_products_that_are_not_physical_items_move_kind(name, link, kind):
    """Real product names and links from a crawl, filed by ``product_kind`` in rules/crawl.toml."""
    assert tidy([_product(name, link)])[0].kind == kind


@pytest.mark.parametrize(
    ("name", "link"),
    [
        ("Sorry, I\u2019m Booked Crewneck", "https://silentbook.club/products/booked-crewneck"),
        ("THE GREAT GATSBY Tote Bag | Banned Books Collection", "https://silentbook.club/products/the-great-gatsby"),
        ("Book Tote", "https://store.emergencemagazine.org/products/tote-bag-black"),
        # Not seen yet: emergencemagazine.org's tote, as if a bookshop sold it.
        ("Book Tote", "https://impactbooks.store/products/tote-bag-black"),
        ("LifeStraw Home Replacement Filters", "https://lifestraw.com/products/lifestraw-home-replacement-filters"),
    ],
)
def test_physical_products_stay_in_the_shop(name, link):
    """Merch that mentions books, and a store's ordinary products, stay physical items."""
    assert tidy([_product(name, link)])[0].kind == KIND_SHOP


def test_a_shopify_donation_type_is_a_donation():
    """lifestraw.com sells "Give safe water" with the product type "donations"."""
    found = tidy([_product("Give safe water", "https://lifestraw.com/products/donation", "shopify", "donations")])
    assert found[0].kind == KIND_DONATION


def test_body_text_rules_read_the_main_text_only():
    """r4d.org's footer ("Support Us ... Individual Membership") is on every page; the article is not."""
    page = (
        "<html><body><nav><a href='/'>Home</a> Support Us Donate Now Merchandise Store</nav><main>"
        "<h1>The coaching approach</h1><p>Our team works with governments to strengthen health systems in many "
        "countries. We publish research and run programs with partners.</p></main>"
        "<footer>Individual Membership Become a member today</footer></body></html>"
    )
    text = "Home Support Us Donate Now Merchandise Store The coaching approach Our team ... Become a member today"
    labels = {s.label for s in detect.analyse_page("https://r4d.org/x", text, [], page, "r4d.org")}
    assert "Membership" not in labels


# -- clean-up when reporting ------------------------------------------------------


def test_menu_text_found_on_every_page_is_one_find():
    """r4d.org: the same "Make a Donation" footer text on five pages."""
    text = "Subscribe Make a Donation Facebook Twitter Linkedin Subscribe Sign up for our monthly newsletter"
    pages = [f"https://r4d.org/p{i}" for i in range(5)]
    found = tidy(phrase("Donation", text, link=p, page=p, kind="Donation") for p in pages)
    assert len(found) == 1


def test_old_results_are_cleaned_when_reporting():
    """Results saved before the rules were narrowed lose the finds the new rules would not make."""
    old = [
        phrase("Trip / tour / retreat", "Product Tour Explore at your own pace"),
        phrase("Registration open", "Forum Registration"),
        phrase("Tickets / event", "BUY TICKETS"),
        Signal(
            "Newsletter (may be free)", "Substack", "https://x.org/", link="https://substack.com/tos", method="link"
        ),
        Signal(
            "Shop / merch (physical)",
            "Product: 90+ Website Widgets",
            "https://elfsight.com/",
            link="https://elfsight.com/",
            method="jsonld",
        ),
    ]
    assert [s.snippet for s in tidy(old)] == ["BUY TICKETS"]


def test_one_product_found_three_ways_is_one_find():
    """shop.pbs.org: the gift card in the catalogue, the page tags and a gift phrase."""
    link = "https://shop.pbs.org/products/pbs-digital-gift-card"
    found = tidy(
        [
            Signal(
                KIND_GIFT,
                "Gift card: PBS Shop Digital Gift Card",
                "https://shop.pbs.org/products.json",
                link=link,
                price="10.00 USD",
                giftable=True,
                method="shopify",
            ),
            phrase(
                "Gift subscription / membership", "I want to send this as a gift", link=link, page=link, kind=KIND_GIFT
            ),
            Signal(KIND_GIFT, "Product: PBS Shop Digital Gift Card", link, link=link, price="10.00 USD", method="meta"),
        ]
    )
    assert [s.method for s in found] == ["shopify"]


def test_course_beats_product_for_the_same_page():
    """forestschools.com/products/OL3 is described as both a Product and a Course."""
    link = "https://www.forestschools.com/products/OL3"
    found = tidy(
        [
            Signal(KIND_SHOP, "Product: Level 3 Online", link, link=link.lower(), price="997.0 GBP", method="jsonld"),
            Signal(KIND_COURSE, "Course: Level 3 Online", link, link=link.lower(), method="jsonld"),
        ]
    )
    assert [(s.kind, s.price) for s in found] == [(KIND_COURSE, "997.00 GBP")]


def test_link_text_can_give_a_price():
    """pnpparadise.com: "Support PnP Paradise ($5)"."""
    found = tidy(
        [
            Signal(
                "Donation",
                "PayPal donate",
                "https://p.com/",
                link="https://www.paypal.com/donate/?id=1",
                snippet="Support PnP Paradise ($5)",
                method="link",
            )
        ]
    )
    assert found[0].price == "$5"


# -- titles -------------------------------------------------------------------------


def test_titles_name_the_find():
    """Titles say what a find is, not which detector found it."""
    assert display_title(Signal(KIND_SHOP, "Product: Logo Mug", "u", method="shopify")) == "Logo Mug"
    assert display_title(phrase("Book", "BUY THE BOOK")) == "Buy the book"
    long_text = "Learn from the master with Jerome's one of a kind book! The Forest Garden Greenhouse BUY THE BOOK now"
    assert display_title(phrase("Book", long_text)) == "Buy the book"
    link = Signal(
        "Digital product",
        "Gumroad",
        "u",
        link="https://markbowley.gumroad.com/l/carrd-testimonials",
        snippet="",
        method="link",
    )
    assert display_title(link) == "Gumroad: Carrd testimonials"
    url_text = Signal(
        "Sponsorship",
        "Open Collective",
        "u",
        link="https://opencollective.com/gnu-octave",
        snippet="https://opencollective.com/gnu-octave",
        method="link",
    )
    assert display_title(url_text) == "Open Collective: Gnu octave"
    assert slug_title("https://payhip.com/b/zsavY/") == ""


def test_snippets_are_cut_at_whole_words():
    """gregoryheller.com's snippet started "nd the same belief"."""
    text = "nd the same belief: clear communication is the most underused professional advantage. " * 3
    trimmed = trim_snippet(text)
    assert trimmed.startswith("…the same belief") and trimmed.endswith("…")


def test_one_word_snippet_is_kept():
    """A snippet that is one long lowercase word, such as a link's address, crashed the report.

    The run that showed it ended on interfaithamerica.org.
    """
    url = "https://interfaithamerica.org/support-interfaith-america-with-a-gift-today/"
    assert trim_snippet(url) == url


# -- prices and rates -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "site", "expected"),
    [
        ("£8/month", "a.co.uk", (8.0, "GBP", False)),
        ("25.00 USD", "", (25.0, "USD", False)),
        ("from 10.00 USD", "", (10.0, "USD", False)),
        ("$10.00; $25.00; $50.00", "strugglecare.com", (10.0, "USD", True)),
        ("$15", "shop.example.ca", (15.0, "CAD", True)),
        ("CA$20", "", (20.0, "CAD", False)),
        ("Free", "", (0.0, "", False)),
    ],
)
def test_prices_are_read_with_their_currency(text, site, expected):
    """A bare "$" is assumed: US dollars, or the dollar of the site's country domain."""
    amount = parse_price(text, site)
    assert (amount.value, amount.currency, amount.assumed) == expected


def test_rates_work_offline():
    """The bundled European Central Bank rates convert without a network."""
    rates = load_rates(offline=True)
    assert rates.source == SOURCE_BUNDLED and rates.per_eur["EUR"] == 1.0
    assert rates.convert(10, "GBP", "USD") == pytest.approx(10 * rates.per_eur["USD"] / rates.per_eur["GBP"])
    assert rates.convert(10, "XYZ", "USD") is None


def test_rates_are_downloaded_when_possible(tmp_path: Path):
    """The day's file is used when it downloads; a failed download falls back to the bundled copy."""
    csv = "Date, USD, GBP, \n9 December 2026, 1.2000, 0.8000, \n"
    archive = tmp_path / "eurofxref.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("eurofxref.csv", csv)
    rates = load_rates(url=archive.as_uri())
    assert (rates.source, rates.date, rates.per_eur["USD"]) == (SOURCE_DOWNLOADED, "2026-12-09", 1.2)
    assert load_rates(url=(tmp_path / "missing.zip").as_uri()).source == SOURCE_BUNDLED


def test_script_links_never_become_finds():
    """A page's structured data could name a platform inside a javascript: address."""
    html = (
        '<script type="application/ld+json">{"@type":"Organization","name":"X",'
        '"sameAs":["javascript://github.com/sponsors/x%0Aalert(1)","https://github.com/sponsors/real"]}</script>'
    )
    links = [s.link for s in detect.signals_from_jsonld("https://a.org/", html)]
    assert links == ["https://github.com/sponsors/real"]
    assert detect.match_platform("javascript://patreon.com/x") is None


def test_one_missing_rate_keeps_the_others(tmp_path: Path):
    """The European Central Bank sometimes writes N/A for one currency."""
    archive = tmp_path / "eurofxref.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("eurofxref.csv", "Date, USD, ISK, \n9 December 2026, 1.2000, N/A, \n")
    rates = load_rates(url=archive.as_uri())
    assert rates.source == SOURCE_DOWNLOADED and "USD" in rates.per_eur and "ISK" not in rates.per_eur
