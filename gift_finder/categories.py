"""Say what each find is, one level below its kind, for the "What it is" filter.

Physical products are filed in Shopify's Standard Product Taxonomy
(``data/shopify_categories.txt``), shown two levels deep ("Apparel &
accessories > Clothing"). A product is filed by the first matching rule in
``rules/categories.toml``, otherwise by the Shopify category closest in
meaning to its name, found with a small static embedding model (model2vec).
A product close to nothing is "Other item"; a shop find that is a whole store
is "Whole shop or store". Finds of other kinds get the groups listed in the
rules file ("Apps & software", "Creator memberships").

The kind is decided earlier (``detect`` and ``tidy``); filing never changes
it. Shopify's taxonomy is used for shop items only: it has no categories
for donations, memberships or tips, and those finds have no product name to
compare with it. README.md, "How finds are grouped", explains the approach.

This runs when the reports are written, so ``--report-only`` files old
results too. The model is downloaded once, at a pinned revision, and cached
by Hugging Face; without it, rules still apply and other products are
"Other item".
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from re import Pattern
from typing import Any

import numpy as np

from .config import KIND_SHOP, compile_rule, kind_named, load_rules

SEPARATOR = " > "
"""Joins the levels of a category ("Home & Garden > Decor")."""
SHOWN_LEVELS = 2
"""Levels of a Shopify category shown in the report."""
PRODUCT_LABEL = "Product: "
"""Label prefix of a find that is one product (see ``detect``)."""

Embed = Callable[[Sequence[str]], Any]
"""Turns texts into one vector each (a 2-D array)."""


@dataclass(frozen=True)
class ProductRule:
    """A product name pattern and the Shopify category it means.

    Attributes:
        pattern: Compiled, case-insensitive pattern for "title | product type".
        category: Full Shopify path.
    """

    pattern: Pattern[str]
    category: str


@dataclass(frozen=True)
class GroupRule:
    """A group of finds of one kind that are not physical products.

    Attributes:
        kind: One of the ``config.KIND_*`` constants.
        name: The group's name in the report.
        pattern: Compiled pattern for "label | title".
    """

    kind: str
    name: str
    pattern: Pattern[str]


_RULES = load_rules("categories")
MODEL_NAME: str = _RULES["model"]["name"]
"""Hugging Face name of the embedding model."""
MODEL_REVISION: str = _RULES["model"]["revision"]
"""The model's pinned revision (a commit of its repository)."""
MODEL_MB: int = _RULES["model"]["download_mb"]
"""Rough size of the model's download in MB, said before it starts."""
MODEL_SKIP: list[str] = _RULES["model"]["skip_files"]
"""Patterns of the model's files not downloaded, because model2vec does not read them."""
MIN_SCORE: float = _RULES["model"]["min_score"]
"""Similarity below which a product is "Other item"."""
EXCLUDED: tuple[str, ...] = tuple(_RULES["model"]["exclude"])
"""Shopify categories (and everything below them) never used for products."""
STORE: str = _RULES["model"]["store"]
"""Group of a shop find that is a whole store."""
OTHER: str = _RULES["model"]["other"]
"""Group of a product nothing could file."""
PRODUCT_RULES: tuple[ProductRule, ...] = tuple(
    ProductRule(compile_rule(r["pattern"]), r["category"]) for r in _RULES["product"]
)
"""Product rules, first match wins."""
GROUP_RULES: tuple[GroupRule, ...] = tuple(
    GroupRule(kind_named(r["kind"]), r["name"], compile_rule(r["pattern"])) for r in _RULES["group"]
)
"""Groups of finds that are not products, first match per kind wins."""


@lru_cache(maxsize=1)
def taxonomy() -> tuple[str, ...]:
    """Read the Shopify categories bundled with the package.

    Returns:
        Every category's full path ("Home & Garden > Decor"), in file order.
    """
    text = resources.files("gift_finder").joinpath("data/shopify_categories.txt").read_text("utf-8")
    return tuple(line.split(" : ", 1)[1].strip() for line in text.splitlines() if " : " in line)


def taxonomy_version() -> str:
    """Name the bundled taxonomy's release, from the file's first line.

    Returns:
        The version ("2026-08"), or an empty string.
    """
    text = resources.files("gift_finder").joinpath("data/shopify_categories.txt").read_text("utf-8")
    match = re.search(r"Categories: (\S+)", text.split("\n", 1)[0])
    return match.group(1) if match else ""


def candidates() -> tuple[str, ...]:
    """List the categories a physical product can be filed in.

    Returns:
        Full paths, without the excluded groups.
    """
    return tuple(c for c in taxonomy() if not any(c == e or c.startswith(e + SEPARATOR) for e in EXCLUDED))


def shown(category: str) -> str:
    """Shorten a Shopify path to the levels shown, in sentence case.

    Args:
        category: Full path ("Apparel & Accessories > Clothing > Clothing Tops").

    Returns:
        "Apparel & accessories > Clothing".
    """
    return SEPARATOR.join(_sentence(part) for part in category.split(SEPARATOR)[:SHOWN_LEVELS])


def _sentence(name: str) -> str:
    """Lower-case a Shopify name's later words, keeping acronyms ("GPS").

    Args:
        name: One level's name ("Handbags, Wallets & Cases").

    Returns:
        "Handbags, wallets & cases".
    """
    words = name.split(" ")
    rest = [w.lower() if w[:1].isupper() and w[1:].islower() else w for w in words[1:]]
    return " ".join([words[0], *rest])


def _product_text(title: str, product_type: str) -> str:
    """Join a product's name and type for matching.

    Args:
        title: The product's name.
        product_type: The store's product type, or empty.

    Returns:
        "Name (type)", or the name alone.
    """
    return f"{title} ({product_type})" if product_type else title


def rule_category(title: str, product_type: str) -> str:
    """File a product by the first matching rule.

    Args:
        title: The product's name.
        product_type: The store's product type, or empty.

    Returns:
        The rule's full Shopify path, or an empty string.
    """
    text = f"{title} | {product_type}"
    return next((r.category for r in PRODUCT_RULES if r.pattern.search(text)), "")


def _model_path() -> str:
    """Find the model in the Hugging Face cache, downloading it quietly if it is not there.

    Hugging Face's progress bars, its warnings (a note to log in, a Windows
    note about symlinks) and its request lines are turned off unless the user
    set them; one line says a download is starting.

    Returns:
        The folder holding the model's files.
    """
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")  # its own logger, reset when it is imported
    from huggingface_hub import snapshot_download  # imported after the settings above: it reads them on import
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        return str(
            snapshot_download(MODEL_NAME, revision=MODEL_REVISION, ignore_patterns=MODEL_SKIP, local_files_only=True)
        )
    except LocalEntryNotFoundError:
        print(f"Downloading the product category model (about {MODEL_MB} MB, first run only).", file=sys.stderr)
        return str(snapshot_download(MODEL_NAME, revision=MODEL_REVISION, ignore_patterns=MODEL_SKIP))


@lru_cache(maxsize=1)
def load_model() -> Embed | None:
    """Load the embedding model at its pinned revision, downloading it once.

    Returns:
        A function that embeds texts, or None when the model cannot be had
        (no network on first use); a note is printed then.
    """
    try:
        from model2vec import StaticModel  # imported here: slow, and only needed when filing

        model = StaticModel.from_pretrained(_model_path(), force_download=False)
    except Exception as error:  # any failure means: file by rules only
        print(
            f"Could not load {MODEL_NAME} ({error}); products not matched by a rule are 'Other item'.", file=sys.stderr
        )
        return None
    return model.encode


def _unit(vectors: Any) -> np.ndarray:
    """Scale vectors to length 1, so a dot product is cosine similarity.

    Args:
        vectors: A 2-D array.

    Returns:
        The scaled array.
    """
    array = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    return array / np.where(norms == 0, 1, norms)


@lru_cache(maxsize=2)
def _category_vectors(embed: Embed) -> np.ndarray:
    """Embed every candidate category once per model.

    Each is written leaf first ("Mugs. Home & Garden > ... > Mugs") so its
    own name counts most.

    Args:
        embed: The embedding function.

    Returns:
        One unit vector per candidate category.
    """
    return _unit(embed([f"{c.split(SEPARATOR)[-1]}. {c}" for c in candidates()]))


def nearest_categories(texts: Sequence[str], embed: Embed) -> list[str]:
    """File products by the Shopify category closest in meaning.

    Args:
        texts: Product texts ("Name (type)").
        embed: The embedding function.

    Returns:
        A full Shopify path for each text, or an empty string when none is
        close enough.
    """
    if not texts:
        return []
    scores = _unit(embed(list(texts))) @ _category_vectors(embed).T
    best = scores.argmax(axis=1)
    names = candidates()
    return [names[i] if scores[row, i] >= MIN_SCORE else "" for row, i in enumerate(best)]


def group_of(kind: str, label: str, title: str) -> str:
    """Name the group of a find that is not a physical product.

    Args:
        kind: The find's kind.
        label: Its detector label ("Patreon", "Paid plan").
        title: Its title.

    Returns:
        The group, or an empty string when the kind has none.
    """
    text = f"{label} | {title}"
    return next((r.name for r in GROUP_RULES if r.kind == kind and r.pattern.search(text)), "")


def _is_product(row: dict[str, object]) -> bool:
    """Tell whether a shop row is one product rather than a whole store.

    Args:
        row: A row of the ``finds`` table.

    Returns:
        True for a product.
    """
    return str(row.get("label", "")).startswith(PRODUCT_LABEL)


def file_products(rows: Sequence[dict[str, object]], embed: Embed | None) -> dict[int, str]:
    """File shop products: by rule, then by the model.

    Args:
        rows: Rows of the ``finds`` table.
        embed: The embedding function, or None to use rules only.

    Returns:
        A full Shopify path, or an empty string, for each product row's index.
    """
    filed: dict[int, str] = {}
    pending: list[int] = []
    for i, row in enumerate(rows):
        if row.get("kind") != KIND_SHOP or not _is_product(row):
            continue
        filed[i] = rule_category(str(row["title"]), _product_type(row))
        if not filed[i]:
            pending.append(i)
    if pending and embed is not None:
        texts = [_product_text(str(rows[i]["title"]), _product_type(rows[i])) for i in pending]
        filed.update(zip(pending, nearest_categories(texts, embed), strict=True))
    return filed


def _product_type(row: dict[str, object]) -> str:
    """Read a product's type, which store catalogue finds carry as their snippet.

    Args:
        row: A row of the ``finds`` table.

    Returns:
        The type, or an empty string.
    """
    return str(row.get("snippet", "")) if row.get("how_found") == "store catalogue" else ""


def categorize(rows: Sequence[dict[str, object]], embed: Embed | None = None, use_model: bool = True) -> None:
    """Add ``category`` (shown) and ``shopify_category`` (full path) to every row.

    Args:
        rows: Rows of the ``finds`` table, changed in place.
        embed: The embedding function; the pinned model when not given.
        use_model: False to file products by rules only.
    """
    if embed is None and use_model and any(r.get("kind") == KIND_SHOP and _is_product(r) for r in rows):
        embed = load_model()
    products = file_products(rows, embed if use_model else None)
    for i, row in enumerate(rows):
        full = products.get(i, "")
        row["shopify_category"] = full
        row["category"] = _shown_group(row, i in products, full)


def _shown_group(row: dict[str, object], is_product: bool, full: str) -> str:
    """Name the group a row is shown under.

    Args:
        row: A row of the ``finds`` table.
        is_product: Whether it is a shop product.
        full: Its Shopify path, when filed.

    Returns:
        The group ("Apparel & accessories > Clothing", "Apps & software"), or
        an empty string.
    """
    if row.get("kind") == KIND_SHOP:
        return shown(full) if full else (OTHER if is_product else STORE)
    return group_of(str(row.get("kind", "")), str(row.get("label", "")), str(row.get("title", "")))
