"""Turn command-line inputs into one de-duplicated list of bookmarks."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TextIO

from .browsers import read_browser
from .inputs import keep_web_links, parse_text, read_bookmarks
from .models import Bookmark
from .raindrop_api import ALL_EXCEPT_TRASH, RaindropClient, find_collection
from .urls import canonical, is_web_url

LOG = logging.getLogger(__name__)

FILE_SUFFIXES = frozenset({".csv", ".html", ".htm", ".json", ".txt", ".sqlite", ".plist", ".xml", ".tsv", ".md"})
"""Extensions that mark an input as a file rather than an address."""
BARE_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(/\S*)?$", re.IGNORECASE)
"""A domain without ``https://`` (``example.org/shop``)."""


def from_argument(item: str, stdin: TextIO | None = None) -> list[Bookmark]:
    """Read one positional input: a URL, a bare domain, a file, or ``-`` for stdin.

    Args:
        item: The argument as typed.
        stdin: Stream used for ``-``; defaults to ``sys.stdin``.

    Returns:
        Bookmarks from that input.

    Raises:
        ValueError: When the input is none of these.
    """
    if item == "-":
        return keep_web_links(parse_text((stdin or sys.stdin).read()), "standard input")
    if is_web_url(item):
        return [Bookmark(url=item)]
    path = Path(item).expanduser()
    if path.is_file():
        return read_bookmarks(path)
    if path.suffix.lower() in FILE_SUFFIXES or "\\" in item or item.startswith((".", "/", "~")):
        raise ValueError(
            f"File not found: {item} (looked in {Path.cwd()}). "
            "Give the full path, or run gift-finder from the file's folder."
        )
    if BARE_DOMAIN.match(item):
        return [Bookmark(url=f"https://{item}")]
    raise ValueError(f"{item!r} is not a URL, a domain or an existing file")


def from_raindrop(token: str, collections: Sequence[str] = ()) -> list[Bookmark]:
    """Read bookmarks from the Raindrop.io API.

    Args:
        token: API token.
        collections: Collection ids, paths or names; empty means everything
            except Trash.

    Returns:
        Bookmarks.

    Raises:
        ValueError: When a named collection does not exist.
    """
    client = RaindropClient(token)
    paths = client.collection_paths()
    if not collections:
        return client.bookmarks(ALL_EXCEPT_TRASH, paths)
    out: list[Bookmark] = []
    for name in collections:
        cid = find_collection(paths, name)
        if cid is None:
            raise ValueError(f"No Raindrop collection named {name!r}")
        out.extend(client.bookmarks(cid, paths))
    return out


def dedupe_bookmarks(items: Iterable[Bookmark]) -> list[Bookmark]:
    """Keep the first bookmark for each page, however its address is spelled.

    ``http://www.a.org/x/`` and ``https://a.org/x?utm_source=y`` are the same
    page, so only the first is kept.

    Args:
        items: Bookmarks from all inputs.

    Returns:
        Unique bookmarks in first-seen order.
    """
    seen, out = set(), []
    for bookmark in items:
        key = canonical(bookmark.url).lower()
        if key not in seen:
            seen.add(key)
            out.append(bookmark)
    return out


def collect(
    inputs: Sequence[str],
    browsers: Sequence[str] = (),
    browser_file: Path | None = None,
    raindrop_token: str = "",
    raindrop_collections: Sequence[str] = (),
    stdin: TextIO | None = None,
) -> list[Bookmark]:
    """Gather bookmarks from every requested source.

    Args:
        inputs: Positional arguments (URLs, domains, files, ``-``).
        browsers: Browser names to read (``chrome``, ``firefox``, ``all`` ...).
        browser_file: A browser bookmark file to read directly.
        raindrop_token: Raindrop API token; empty skips the API.
        raindrop_collections: Raindrop collections to read.
        stdin: Stream for ``-``.

    Returns:
        Unique web bookmarks.

    Raises:
        ValueError: When nothing usable was given.
    """
    items: list[Bookmark] = []
    for item in inputs:
        items.extend(from_argument(item, stdin))
    for browser in browsers:
        items.extend(keep_web_links(read_browser(browser), browser))
    if browser_file:
        items.extend(read_bookmarks(browser_file))
    if raindrop_token:
        items.extend(keep_web_links(from_raindrop(raindrop_token, raindrop_collections), "Raindrop"))
    unique = dedupe_bookmarks(items)
    if not unique:
        raise ValueError("No bookmarks to check. Give URLs, a file, --browser or --raindrop.")
    LOG.info("Collected %d unique links", len(unique))
    return unique
