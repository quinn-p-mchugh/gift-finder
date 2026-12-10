"""Read bookmarks straight from installed browsers.

Supported: Chromium-family browsers (Chrome, Chromium, Brave, Edge, Vivaldi,
Opera) through their ``Bookmarks`` JSON file, Firefox (and forks that keep
Firefox's layout) through ``places.sqlite``, and Safari through
``Bookmarks.plist``. Files are only read; databases are copied first so a
running browser's lock is never touched.
"""

from __future__ import annotations

import json
import logging
import os
import plistlib
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from .models import Bookmark

LOG = logging.getLogger(__name__)

CHROMIUM_ROOT_NAMES = {"bookmark_bar": "Bookmarks bar", "other": "Other bookmarks", "synced": "Mobile bookmarks"}
"""Folder names for the top-level folders of a Chromium bookmark file."""
FIREFOX_ROOT_NAMES = {
    "menu________": "Bookmarks Menu",
    "toolbar_____": "Bookmarks Toolbar",
    "unfiled_____": "Other Bookmarks",
    "mobile______": "Mobile Bookmarks",
}
"""Folder names for Firefox's built-in top-level folders, by their fixed ids."""
FIREFOX_TAGS_ROOT = "tags________"
"""Id of Firefox's tags folder, whose entries are tags, not bookmarks."""

BROWSER_LOCATIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], str]] = {
    "chrome": (
        (".config/google-chrome",),
        ("Library/Application Support/Google/Chrome",),
        ("%LOCALAPPDATA%/Google/Chrome/User Data",),
        "*/Bookmarks",
    ),
    "chromium": (
        (".config/chromium", "snap/chromium/common/chromium"),
        ("Library/Application Support/Chromium",),
        ("%LOCALAPPDATA%/Chromium/User Data",),
        "*/Bookmarks",
    ),
    "brave": (
        (".config/BraveSoftware/Brave-Browser",),
        ("Library/Application Support/BraveSoftware/Brave-Browser",),
        ("%LOCALAPPDATA%/BraveSoftware/Brave-Browser/User Data",),
        "*/Bookmarks",
    ),
    "edge": (
        (".config/microsoft-edge",),
        ("Library/Application Support/Microsoft Edge",),
        ("%LOCALAPPDATA%/Microsoft/Edge/User Data",),
        "*/Bookmarks",
    ),
    "vivaldi": (
        (".config/vivaldi",),
        ("Library/Application Support/Vivaldi",),
        ("%LOCALAPPDATA%/Vivaldi/User Data",),
        "*/Bookmarks",
    ),
    "opera": (
        (".config/opera",),
        ("Library/Application Support/com.operasoftware.Opera",),
        ("%APPDATA%/Opera Software/Opera Stable",),
        "Bookmarks",
    ),
    "firefox": (
        (".mozilla/firefox", "snap/firefox/common/.mozilla/firefox", ".var/app/org.mozilla.firefox/.mozilla/firefox"),
        ("Library/Application Support/Firefox/Profiles",),
        ("%APPDATA%/Mozilla/Firefox/Profiles",),
        "*/places.sqlite",
    ),
    "librewolf": (
        (".librewolf",),
        ("Library/Application Support/librewolf/Profiles",),
        ("%APPDATA%/librewolf/Profiles",),
        "*/places.sqlite",
    ),
    "safari": ((), ("Library/Safari",), (), "Bookmarks.plist"),
}
"""Where each browser keeps its bookmarks: (Linux dirs, macOS dirs, Windows dirs, file pattern
inside). Paths are relative to home (Linux, macOS) or to %LOCALAPPDATA% or %APPDATA% (Windows)."""
BROWSER_NAMES = tuple(BROWSER_LOCATIONS)
"""Browser names accepted by ``--browser``."""


# ---------------------------------------------------------------------------
# Finding profiles
# ---------------------------------------------------------------------------


def _platform_dirs(browser: str, platform: str) -> tuple[str, ...]:
    """Pick the directory list for the running operating system.

    Args:
        browser: Key of ``BROWSER_LOCATIONS``.
        platform: ``sys.platform`` value.

    Returns:
        Candidate directories, unexpanded.
    """
    linux, mac, windows, _ = BROWSER_LOCATIONS[browser]
    if platform.startswith("win"):
        return windows
    if platform == "darwin":
        return mac
    return linux


def _expand(directory: str, home: Path) -> Path:
    """Expand ``%VAR%`` placeholders or make a path relative to home.

    Args:
        directory: Directory from ``BROWSER_LOCATIONS``.
        home: The user's home folder.

    Returns:
        An absolute path.
    """
    if directory.startswith("%"):
        return Path(os.path.expandvars(directory))
    return home / directory


def find_bookmark_files(browser: str, home: Path | None = None, platform: str | None = None) -> list[Path]:
    """Find every profile's bookmark file for a browser.

    Args:
        browser: One of ``BROWSER_NAMES``.
        home: Home folder; defaults to the current user's.
        platform: Operating system name; defaults to ``sys.platform``.

    Returns:
        Existing bookmark files, sorted.

    Raises:
        ValueError: For an unknown browser name.
    """
    if browser not in BROWSER_LOCATIONS:
        raise ValueError(f"Unknown browser {browser!r}; choose from {', '.join(BROWSER_NAMES)}")
    home = home or Path.home()
    pattern = BROWSER_LOCATIONS[browser][3]
    found: list[Path] = []
    for directory in _platform_dirs(browser, platform or sys.platform):
        base = _expand(directory, home)
        if base.is_dir():
            found.extend(p for p in base.glob(pattern) if p.is_file())
    return sorted(set(found))


# ---------------------------------------------------------------------------
# Chromium family
# ---------------------------------------------------------------------------


def _walk_chromium(node: dict, path: list[str]) -> Iterable[Bookmark]:
    """Yield bookmarks below a Chromium bookmark node.

    Args:
        node: A ``folder`` or ``url`` node.
        path: Folder names from the root down to ``node``'s parent.

    Yields:
        Bookmarks with their folder path.
    """
    if node.get("type") == "url":
        yield Bookmark(url=str(node.get("url", "")), title=str(node.get("name", "")), folder=" / ".join(path))
        return
    child_path = [*path, str(node.get("name", ""))]
    for child in node.get("children", []) or []:
        yield from _walk_chromium(child, child_path)


def parse_chromium_json(text: str) -> list[Bookmark]:
    """Parse a Chromium-family ``Bookmarks`` file.

    Args:
        text: File contents.

    Returns:
        Bookmarks; folders start with the root ("Bookmarks bar", ...).
    """
    roots = json.loads(text).get("roots", {})
    out: list[Bookmark] = []
    for key, node in roots.items():
        if not isinstance(node, dict):
            continue
        root_name = CHROMIUM_ROOT_NAMES.get(key, str(node.get("name", key)))
        for child in node.get("children", []) or []:
            out.extend(_walk_chromium(child, [root_name]))
    return out


def is_chromium_json(text: str) -> bool:
    """Check whether text looks like a Chromium ``Bookmarks`` file.

    Args:
        text: File contents.

    Returns:
        True when the JSON has a ``roots`` object.
    """
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return isinstance(data, dict) and isinstance(data.get("roots"), dict)


# ---------------------------------------------------------------------------
# Firefox
# ---------------------------------------------------------------------------


def _copy_to_temp(path: Path) -> Path:
    """Copy a database (and its write-ahead log) so a running browser is not disturbed.

    Args:
        path: The ``places.sqlite`` file.

    Returns:
        Path of the copy, inside a new temporary folder.
    """
    folder = Path(tempfile.mkdtemp(prefix="gift-finder-"))
    for suffix in ("", "-wal"):
        source = Path(str(path) + suffix)
        if source.exists():
            shutil.copy2(source, folder / (path.name + suffix))
    return folder / path.name


def _firefox_rows(db_path: Path) -> tuple[dict[int, tuple[int, str, str]], list[tuple[int, int, str, str]]]:
    """Read folders and bookmarks from a copy of ``places.sqlite``.

    Args:
        db_path: Path to the copied database.

    Returns:
        ``(folders, bookmarks)``: folders map id to ``(parent, title, guid)``;
        bookmarks are ``(parent, place_id, title, url)``.
    """
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as db:
        folders = {
            row[0]: (row[1], row[2] or "", row[3] or "")
            for row in db.execute("SELECT id, parent, title, guid FROM moz_bookmarks WHERE type = 2")
        }
        marks = list(
            db.execute(
                "SELECT b.parent, b.fk, COALESCE(b.title, p.title, ''), p.url "
                "FROM moz_bookmarks b JOIN moz_places p ON p.id = b.fk WHERE b.type = 1"
            )
        )
    return folders, marks


def _firefox_path(folder_id: int, folders: dict[int, tuple[int, str, str]]) -> tuple[list[str], bool]:
    """Build a folder path and tell whether it lies under the tags root.

    Args:
        folder_id: Folder holding the bookmark.
        folders: Map from ``_firefox_rows``.

    Returns:
        ``(names from the root down, is_tag)``.
    """
    names: list[str] = []
    seen = set()
    while folder_id in folders and folder_id not in seen:
        seen.add(folder_id)
        parent, title, guid = folders[folder_id]
        if guid == FIREFOX_TAGS_ROOT:
            return names, True
        if guid == "root________":
            break
        names.insert(0, FIREFOX_ROOT_NAMES.get(guid, title))
        folder_id = parent
    return names, False


def parse_firefox_places(path: Path) -> list[Bookmark]:
    """Read bookmarks, folders and tags from a Firefox ``places.sqlite``.

    In Firefox a tag is a folder under the tags root holding a second
    bookmark for the same page, so those entries become tags.

    Args:
        path: The ``places.sqlite`` file (left untouched; a copy is read).

    Returns:
        Bookmarks with folder paths and tags.
    """
    copy = _copy_to_temp(path)
    try:
        folders, marks = _firefox_rows(copy)
    finally:
        shutil.rmtree(copy.parent, ignore_errors=True)
    tags: dict[int, list[str]] = {}
    real: list[tuple[int, str, str, str]] = []
    for parent, place_id, title, url in marks:
        names, is_tag = _firefox_path(parent, folders)
        if is_tag:
            tags.setdefault(place_id, []).append(folders.get(parent, (0, "", ""))[1])
        else:
            real.append((place_id, title, url, " / ".join(names)))
    return [
        Bookmark(url=url, title=title, folder=folder, tags=tuple(tags.get(pid, ()))) for pid, title, url, folder in real
    ]


# ---------------------------------------------------------------------------
# Safari
# ---------------------------------------------------------------------------


def _walk_safari(node: dict, path: list[str]) -> Iterable[Bookmark]:
    """Yield bookmarks below a Safari plist node.

    Args:
        node: A ``WebBookmarkTypeList`` or ``WebBookmarkTypeLeaf`` node.
        path: Folder names above the node.

    Yields:
        Bookmarks with their folder path.
    """
    kind = node.get("WebBookmarkType")
    if kind == "WebBookmarkTypeLeaf":
        title = (node.get("URIDictionary") or {}).get("title", "")
        yield Bookmark(url=str(node.get("URLString", "")), title=str(title), folder=" / ".join(path))
    elif kind == "WebBookmarkTypeList":
        title = str(node.get("Title", ""))
        child_path = [*path, title] if title and title != "com.apple.ReadingList" else path
        if title == "com.apple.ReadingList":
            child_path = [*path, "Reading List"]
        for child in node.get("Children", []) or []:
            yield from _walk_safari(child, child_path)


def parse_safari_plist(data: bytes) -> list[Bookmark]:
    """Parse Safari's ``Bookmarks.plist`` (binary or XML).

    Args:
        data: File bytes.

    Returns:
        Bookmarks; the Reading List appears as a "Reading List" folder.
    """
    root = plistlib.loads(data)
    return [b for child in root.get("Children", []) or [] for b in _walk_safari(child, [])]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def read_browser(browser: str, profile: Path | None = None) -> list[Bookmark]:
    """Read bookmarks from every profile of an installed browser.

    Args:
        browser: One of ``BROWSER_NAMES``, or ``all``.
        profile: A specific bookmark file to read instead of searching.

    Returns:
        Bookmarks from all profiles found.

    Raises:
        ValueError: When no bookmark file is found.
    """
    names = BROWSER_NAMES if browser == "all" else (browser,)
    files = [profile] if profile else [f for name in names for f in find_bookmark_files(name)]
    if not files:
        raise ValueError(f"No bookmarks found for {browser}; pass the file with --browser-file")
    out: list[Bookmark] = []
    for path in files:
        try:
            out.extend(read_bookmark_file_bytes(path))
            LOG.info("Read browser bookmarks from %s", path)
        except (OSError, ValueError, sqlite3.Error, plistlib.InvalidFileException) as exc:
            LOG.warning("Could not read %s: %s", path, exc)
    return out


def read_bookmark_file_bytes(path: Path) -> list[Bookmark]:
    """Read a browser's own bookmark file, whatever the browser.

    Args:
        path: ``Bookmarks`` (Chromium), ``places.sqlite`` (Firefox) or
            ``Bookmarks.plist`` (Safari).

    Returns:
        Bookmarks.

    Raises:
        ValueError: When the file is none of these.
    """
    head = path.read_bytes()[:16]
    if head.startswith(b"SQLite format 3"):
        return parse_firefox_places(path)
    if head.startswith(b"bplist") or path.suffix.lower() == ".plist":
        return parse_safari_plist(path.read_bytes())
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if is_chromium_json(text):
        return parse_chromium_json(text)
    raise ValueError(f"{path} is not a browser bookmark file")
