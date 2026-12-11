"""Tests for filing finds into groups below their kind (``categories``)."""

import os
import tomllib
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from gift_finder import categories
from gift_finder.categories import (
    GROUP_RULES,
    OTHER,
    PRODUCT_RULES,
    SEPARATOR,
    STORE,
    candidates,
    categorize,
    group_of,
    load_model,
    nearest_categories,
    rule_category,
    shown,
    taxonomy,
    taxonomy_version,
)
from gift_finder.config import KIND_BY_NAME, KIND_DIGITAL, KIND_DONATION, KIND_SHOP, KIND_TIP

EXAMPLES = tomllib.loads((Path(__file__).parent / "category_examples.toml").read_text())["example"]
"""Real products from a crawl, with the Shopify categories they belong to."""


# -- the taxonomy and the rules file ---------------------------------------------------


def test_the_bundled_taxonomy_is_a_shopify_release():
    """The data file is Shopify's categories.en.txt, with its version line."""
    assert taxonomy_version()[:2] == "20"
    assert len(taxonomy()) > 10_000
    assert "Apparel & Accessories > Clothing > Clothing Tops" in taxonomy()


def test_excluded_branches_are_never_candidates():
    """Gift cards and services are kinds of their own, not product categories."""
    assert not any(c.startswith(("Gift Cards", "Services", "Software")) for c in candidates())
    assert "Media > Books" in candidates()


def test_every_product_rule_names_a_real_category():
    """A typo in rules/categories.toml would file products nowhere."""
    known = set(taxonomy())
    assert [r.category for r in PRODUCT_RULES if r.category not in known] == []


def test_every_group_rule_names_a_kind():
    """Group rules use the kind names users see in the report."""
    assert {r.kind for r in GROUP_RULES} <= set(KIND_BY_NAME.values())


def test_shown_keeps_two_levels_in_sentence_case():
    """Long Shopify paths are cut to the two levels the filter shows."""
    assert shown("Apparel & Accessories > Clothing > Clothing Tops") == "Apparel & accessories > Clothing"
    assert shown("Electronics > GPS Accessories") == "Electronics > GPS accessories"


# -- product rules, from real product names --------------------------------------------


@pytest.mark.parametrize(
    ("title", "site", "expected"),
    [
        (
            "Where the Wild Moms Are Foam Trucker Hat",
            "mothership-collective.com",
            "Apparel & Accessories > Clothing Accessories > Hats",
        ),
        (
            "Our Mental Health is Everything Pin",
            "mhanational.org",
            "Apparel & Accessories > Jewelry > Brooches & Lapel Pins",
        ),
        (
            "Peanuts® x Best Friends Boxy Muscle Tank",
            "bestfriends.org",
            "Apparel & Accessories > Clothing > Clothing Tops",
        ),
        ("Catharsis \u2014 Hope Against Hope LP", "crimethinc.com", "Media > Music & Sound Recordings > Vinyl"),
        (
            "Earth Pathways Diary 2027",
            "resurgence.org",
            "Office Supplies > Filing & Organization > Calendars, Organizers & Planners",
        ),
    ],
)
def test_product_rules_file_real_products(title, site, expected):
    """Names from the crawl that the model filed badly or not at all."""
    assert rule_category(title, "") == expected, site


@pytest.mark.parametrize(
    "title",
    [
        # batteryhookup.com: a connector's pin count, not a badge.
        "Anderson Power Products Anderson SB50 Gray 50A Battery Connector Harness with 10 AWG Leads, "
        "Ring Terminals and 2-Pin Sen",
        # lifestraw.com: bottle caps, not hats.
        "LifeStraw Go | Replacement caps",
        # groworganic.com: a bulk bag of soil, not a tote bag.
        "Redi-Gro Organic Potting Soil (2 Cubic Yard Tote)",
    ],
)
def test_product_rules_skip_look_alikes(title):
    """Words that look like a rule's but mean something else."""
    assert rule_category(title, "") == ""


# -- filing with a stand-in model ------------------------------------------------------


def _fake_embed(texts: Sequence[str]) -> np.ndarray:
    """Embed texts as letter counts: enough to tell "tea" from "bicycle".

    Args:
        texts: The texts.

    Returns:
        One 26-dimension vector per text.
    """
    out = np.zeros((len(texts), 26))
    for i, text in enumerate(texts):
        for ch in text.lower():
            if "a" <= ch <= "z":
                out[i, ord(ch) - 97] += 1
    return out


def test_nearest_category_needs_a_close_match(monkeypatch):
    """Below the minimum score a product is left unfiled."""
    monkeypatch.setattr(categories, "MIN_SCORE", 1.01)
    assert nearest_categories(["anything"], _fake_embed) == [""]


def test_categorize_files_products_stores_and_other_kinds(monkeypatch):
    """Every row gets a group; products get a full Shopify path too."""
    rows = [
        {"kind": KIND_SHOP, "label": "Product: Logo Sticker", "title": "Logo Sticker"},
        {"kind": KIND_SHOP, "label": "Product: Mystery thing", "title": "Mystery thing"},
        {"kind": KIND_SHOP, "label": "Shop", "title": "Shop"},
        {"kind": KIND_DONATION, "label": "ActBlue", "title": "ActBlue"},
    ]
    monkeypatch.setattr(categories, "MIN_SCORE", 1.01)
    categorize(rows, embed=_fake_embed)
    assert rows[0]["shopify_category"].endswith("Decorative Stickers")
    assert rows[0]["category"] == "Arts & entertainment > Hobbies & creative arts"
    assert (rows[1]["category"], rows[2]["category"]) == (OTHER, STORE)
    assert rows[3] == rows[3] | {"category": "Political campaigns", "shopify_category": ""}


def test_categorize_without_the_model_uses_rules_only():
    """With no model, products no rule knows are "Other item"."""
    rows = [{"kind": KIND_SHOP, "label": "Product: Mystery thing", "title": "Mystery thing"}]
    categorize(rows, use_model=False)
    assert rows[0]["category"] == OTHER


# -- groups of finds that are not products ---------------------------------------------


@pytest.mark.parametrize(
    ("kind", "label", "title", "expected"),
    [
        (KIND_DIGITAL, "Google Play", "Google Play: Get it on Google Play", "Apps & software"),  # ai.meta.com
        (KIND_DIGITAL, "3D designer profile", "3D designer profile", "3D models"),  # crawler's model3d rows
        (KIND_DIGITAL, "Thangs (3D models)", "Thangs (3D models): Upgrade", "3D models"),  # multibuild.io
        (KIND_DIGITAL, "Bandcamp", "Bandcamp", "Music & audio"),  # activistjourneys.wordpress.com
        (KIND_DIGITAL, "Digital download for sale", "Template", "Downloads, templates & tools"),  # 21st.dev
        (KIND_DONATION, "PayPal fundraiser", "PayPal fundraiser: PayPal.", "Personal fundraisers"),
        (KIND_DONATION, "Donation", "Donate", "Nonprofits & causes"),  # 19thnews.org
        (KIND_TIP, "PayPal.me", "PayPal.me: Paypal.me/CRMPI", "Payment apps"),  # crmpi.org
        (KIND_TIP, "Tip / support", "Support us with", ""),  # abolitionistapproach.com
    ],
)
def test_group_of_real_finds(kind, label, title, expected):
    """Labels and titles from the crawl land in the right group."""
    assert group_of(kind, label, title) == expected


# -- the real model on real products ---------------------------------------------------


def _top(category: str) -> str:
    """Keep the two levels the examples are written at.

    Args:
        category: A full Shopify path.

    Returns:
        Its first two levels.
    """
    return SEPARATOR.join(category.split(SEPARATOR)[:2])


def test_the_model_files_most_real_products_right():
    """Of 107 real products, at least 90% land in an expected group and at most 3 in a wrong one.

    The rules were tuned on these same examples, so this guards against
    regressions rather than measuring accuracy on new data.
    """
    embed = load_model()
    assert embed is not None, "the model could not be downloaded"
    rows = [
        {"kind": KIND_SHOP, "label": f"Product: {e['title']}", "title": e["title"], "snippet": e["type"]}
        | ({"how_found": "store catalogue"} if e["type"] else {})
        for e in EXAMPLES
    ]
    categorize(rows, embed=embed)
    right = sum(_top(r["shopify_category"]) in e["expect"] for r, e in zip(rows, EXAMPLES, strict=True))
    wrong = sum(bool(r["shopify_category"]) for r in rows) - right
    assert right >= 0.9 * len(EXAMPLES)
    assert wrong <= 3


HF_QUIET = {
    "HF_HUB_DISABLE_PROGRESS_BARS": "1",
    "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
    "HF_HUB_VERBOSITY": "error",
}
"""Hugging Face settings that keep a model download quiet."""


def _fake_hub(monkeypatch, cached: bool) -> list[bool]:
    """Replace Hugging Face's download with one that records each call.

    Args:
        monkeypatch: pytest's monkeypatch fixture.
        cached: Whether the model is already in the cache.

    Returns:
        The ``local_files_only`` value of each call, in order.
    """
    import huggingface_hub
    from huggingface_hub.errors import LocalEntryNotFoundError

    calls: list[bool] = []

    def fake_download(name: str, revision: str, ignore_patterns: list[str], local_files_only: bool = False) -> str:
        """Record the call; fail a cache-only lookup when nothing is cached.

        Args:
            name: Model name.
            revision: Pinned revision.
            ignore_patterns: Files not to download; must leave out the ONNX copy.
            local_files_only: Look in the cache only.

        Returns:
            A made-up model folder.

        Raises:
            LocalEntryNotFoundError: On a cache-only lookup with nothing cached.
        """
        assert "onnx/*" in ignore_patterns
        calls.append(local_files_only)
        if local_files_only and not cached:
            raise LocalEntryNotFoundError("not cached")
        return "/models/potion"

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_download)
    return calls


def test_a_cached_model_loads_without_a_note(monkeypatch, capsys):
    """A model already downloaded is used from the cache, with nothing printed.

    Hugging Face's progress bars and warnings are off. A first run on Windows
    printed "You are sending unauthenticated requests to the HF Hub" twice,
    a note about symlinks, and three progress bars.
    """
    for name in HF_QUIET:
        monkeypatch.delenv(name, raising=False)
    calls = _fake_hub(monkeypatch, cached=True)
    assert categories._model_path() == "/models/potion"
    assert calls == [True]
    assert capsys.readouterr().err == ""
    assert {name: os.environ[name] for name in HF_QUIET} == HF_QUIET


def test_a_first_download_says_one_line(monkeypatch, capsys):
    """The first download prints one line, in place of Hugging Face's progress bars."""
    calls = _fake_hub(monkeypatch, cached=False)
    assert categories._model_path() == "/models/potion"
    assert calls == [True, False]
    assert capsys.readouterr().err == "Downloading the product category model (about 30 MB, first run only).\n"
