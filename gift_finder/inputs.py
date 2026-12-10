"""Read bookmark files: Raindrop CSV, browser HTML/JSON/SQLite/plist, JSON, URL lists."""

from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Iterable, Sequence
from html.parser import HTMLParser
from pathlib import Path

from .models import Bookmark
from .urls import is_web_url

LOG = logging.getLogger(__name__)


def parse_text(text: str, suffix: str = "") -> list[Bookmark]:
    """Parse bookmark text in any supported text format.

    Args:
        text: File or stdin contents.
        suffix: File extension (``.csv``), or empty to sniff the content.

    Returns:
        Bookmarks, unfiltered.
    """
    from .browsers import is_chromium_json, parse_chromium_json

    stripped = text.lstrip()
    if suffix == ".csv" or (not suffix and _looks_like_csv(text)):
        return parse_csv(text)
    if suffix in {".html", ".htm"} or "<DT><A" in text.upper():
        return parse_netscape_html(text)
    if suffix == ".json" or stripped.startswith(("[", "{")):
        return parse_chromium_json(text) if is_chromium_json(text) else parse_json(text)
    return parse_url_list(text)


def _looks_like_csv(text: str) -> bool:
    """Check whether text starts with a CSV header that has a URL column.

    Args:
        text: Text to test.

    Returns:
        True for CSV exports such as Raindrop's.
    """
    header = text.lstrip().split("\n", 1)[0].lower()
    return "," in header and any(name in header.split(",") for name in ("url", "link", "href", '"url"'))


def keep_web_links(items: Iterable[Bookmark], source: str) -> list[Bookmark]:
    """Drop entries that are not http(s) links, saying how many were dropped.

    Args:
        items: Parsed bookmarks.
        source: Where they came from, for the log.

    Returns:
        Web bookmarks only.
    """
    items = list(items)
    kept = [b for b in items if is_web_url(b.url)]
    if len(kept) < len(items):
        LOG.info("Ignored %d entries in %s that are not web links", len(items) - len(kept), source)
    return kept


def read_bookmarks(path: Path) -> list[Bookmark]:
    """Read bookmarks from any supported file.

    Text exports (Raindrop CSV, browser HTML, JSON, URL lists) are chosen
    by extension, falling back to content sniffing. A browser's own
    bookmark file (Chromium ``Bookmarks``, Firefox ``places.sqlite``,
    Safari ``Bookmarks.plist``) is recognized by its content.

    Args:
        path: The file.

    Returns:
        Bookmarks in file order, keeping only http(s) links.

    Raises:
        ValueError: When the file holds no web links.
    """
    from .browsers import read_bookmark_file_bytes

    head = path.read_bytes()[:16]
    if head.startswith((b"SQLite format 3", b"bplist")) or path.suffix.lower() == ".plist":
        items = read_bookmark_file_bytes(path)
    else:
        items = parse_text(path.read_text(encoding="utf-8-sig", errors="replace"), path.suffix.lower())
    bookmarks = keep_web_links(items, str(path))
    if not bookmarks:
        raise ValueError(f"No web links found in {path}")
    LOG.info("Read %d bookmarks from %s", len(bookmarks), path)
    return bookmarks


def _pick_column(columns: Sequence[str], *names: str) -> str | None:
    """Find a column by any of several case-insensitive names.

    Args:
        columns: Column headers as they appear in the file.
        *names: Accepted names, most preferred first.

    Returns:
        The matching header, or None.
    """
    lookup = {c.strip().lower(): c for c in columns}
    for name in names:
        if name in lookup:
            return lookup[name]
    return None


def _split_tags(raw: str) -> tuple:
    """Split a tag cell on commas.

    Args:
        raw: Tag text such as ``"a, b, c"``.

    Returns:
        A tuple of stripped, non-empty tags.
    """
    return tuple(t.strip() for t in (raw or "").split(",") if t.strip())


def parse_csv(text: str) -> list[Bookmark]:
    """Parse a Raindrop.io (or similar) CSV export.

    Args:
        text: File contents.

    Returns:
        Bookmarks, possibly including non-web links.

    Raises:
        ValueError: When no URL column exists.
    """
    reader = csv.DictReader(io.StringIO(text, newline=""))
    columns = reader.fieldnames or []
    url_col = _pick_column(columns, "url", "link", "href")
    if not url_col:
        raise ValueError(f"No url column. Columns are: {columns}")
    title_col = _pick_column(columns, "title", "name")
    folder_col = _pick_column(columns, "folder", "collection", "path")
    tags_col = _pick_column(columns, "tags", "labels")
    created_col = _pick_column(columns, "created", "date_added", "added", "date")
    return [
        Bookmark(
            url=(row.get(url_col) or "").strip(),
            title=(row.get(title_col) or "").strip() if title_col else "",
            folder=(row.get(folder_col) or "").strip() if folder_col else "",
            tags=_split_tags(row.get(tags_col, "")) if tags_col else (),
            created=(row.get(created_col) or "").strip() if created_col else "",
        )
        for row in reader
    ]


class _NetscapeParser(HTMLParser):
    """Collect links and their folder path from a Netscape bookmark file."""

    def __init__(self) -> None:
        """Initialize empty state."""
        super().__init__()
        self.folders: list[str] = []
        self.pending_folder: str | None = None
        self.in_heading = False
        self.current: dict[str, str] | None = None
        self.items: list[Bookmark] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        """Track folder headings, list nesting and link starts.

        Args:
            tag: Tag name.
            attrs: Attribute pairs.
        """
        tag = tag.lower()
        if tag == "h3":
            self.in_heading = True
            self.pending_folder = ""
        elif tag == "dl" and self.pending_folder is not None:
            self.folders.append(self.pending_folder)
            self.pending_folder = None
        elif tag == "a":
            attr = dict(attrs)
            self.current = {"url": attr.get("href", ""), "title": "", "tags": attr.get("tags", "")}

    def handle_endtag(self, tag: str) -> None:
        """Close headings, lists and links.

        Args:
            tag: Tag name.
        """
        tag = tag.lower()
        if tag == "h3":
            self.in_heading = False
        elif tag == "dl" and self.folders:
            self.folders.pop()
        elif tag == "a" and self.current is not None:
            self.items.append(
                Bookmark(
                    url=self.current["url"].strip(),
                    title=self.current["title"].strip(),
                    folder="/".join(self.folders),
                    tags=_split_tags(self.current["tags"]),
                )
            )
            self.current = None

    def handle_data(self, data: str) -> None:
        """Collect heading and link text.

        Args:
            data: Text between tags.
        """
        if self.in_heading and self.pending_folder is not None:
            self.pending_folder += data
        elif self.current is not None:
            self.current["title"] += data


def parse_netscape_html(text: str) -> list[Bookmark]:
    """Parse a browser or Raindrop HTML bookmark export.

    Args:
        text: File contents.

    Returns:
        Bookmarks with folder paths joined by ``/``.
    """
    parser = _NetscapeParser()
    parser.feed(text)
    return parser.items


def _json_items(data: object) -> Iterable[dict]:
    """Yield bookmark-like dictionaries from common JSON export shapes.

    Args:
        data: Parsed JSON.

    Yields:
        Dictionaries that contain a link.
    """
    if isinstance(data, dict):
        for key in ("items", "bookmarks", "raindrops", "links"):
            if isinstance(data.get(key), list):
                yield from _json_items(data[key])
                return
        if "link" in data or "url" in data:
            yield data
    elif isinstance(data, list):
        for item in data:
            yield from _json_items(item)


def parse_json(text: str) -> list[Bookmark]:
    """Parse a JSON export (Raindrop API dump or a list of objects).

    Args:
        text: File contents.

    Returns:
        Bookmarks.
    """
    out = []
    for item in _json_items(json.loads(text)):
        folder = item.get("folder") or item.get("collection") or ""
        if isinstance(folder, dict):
            folder = folder.get("title", "")
        tags = item.get("tags") or ()
        out.append(
            Bookmark(
                url=str(item.get("link") or item.get("url") or "").strip(),
                title=str(item.get("title") or "").strip(),
                folder=str(folder),
                tags=tuple(tags) if isinstance(tags, list) else _split_tags(str(tags)),
            )
        )
    return out


def parse_url_list(text: str) -> list[Bookmark]:
    """Parse a plain text list: one URL per line, ``#`` comments allowed.

    A line may hold other words around the URL ("Title https://...").

    Args:
        text: File contents.

    Returns:
        Bookmarks with only the URL filled in.
    """
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        url = next((word for word in line.split() if word.startswith(("http://", "https://"))), line)
        out.append(Bookmark(url=url))
    return out


def in_folder(bookmark: Bookmark, folders: Sequence[str]) -> bool:
    """Check whether a bookmark sits in one of the folders or below it.

    "Folder" means a browser folder or a Raindrop collection. A name with a
    slash ("Wishlist/Books") matches that path and everything under it; a
    plain name ("Gifts") matches a folder of that name at any depth.

    Args:
        bookmark: Bookmark to test.
        folders: Folder names or paths, case-insensitive.

    Returns:
        True on a match.
    """
    folder = bookmark.folder.strip().lower().replace(" / ", "/")
    for wanted in folders:
        name = wanted.strip().lower().replace(" / ", "/")
        if not name:
            continue
        if folder == name or folder.startswith(name + "/"):
            return True
        if "/" not in name and name in folder.split("/"):
            return True
    return False


def is_excluded(bookmark: Bookmark, excluded: Sequence[str], only: Sequence[str] = ()) -> bool:
    """Apply --exclude-folder and --only-folder.

    Args:
        bookmark: Bookmark to test.
        excluded: Folders to leave out.
        only: When given, folders to keep; everything else is left out.

    Returns:
        True when the bookmark should be left out.
    """
    if only and not in_folder(bookmark, only):
        return True
    return in_folder(bookmark, excluded)
