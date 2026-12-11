"""Group saved links on shared hosts by owner, learned from the links themselves.

On a host many people share (patreon.com, old.reddit.com, docs.google.com)
the path says whose page it is, but every host spells that differently.
Rather than list each host's spelling, ``learn_owners`` reads the saved
links on one host as a tree of path segments:

- A **hub** is a folder whose saved links mostly lead to different places:
  ``/r/``, ``/contest/``, ``/d/``, ``/search?q=``.
- An **owner** is a child of a hub that has two or more saved links under
  it and is not a hub itself: ``/r/anki``, ``/ana``, one Google Doc under
  ``/d/``.
- Every other link stands alone.

An ``@handle`` segment is always the owner, and a leading language segment
(``/en/``) is skipped. Exceptions are ``[[owner_alias]]`` tables in
``rules/hosts.toml`` or a user's ``--rules`` file.

Owners depend on every saved link, so adding bookmarks can turn a link
that stood alone into part of an owner's row.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable

from .config import MULTI_TENANT_HOSTS, OWNER_ALIASES
from .urls import canonical, host_of, normalize, origin_of, path_segments

HUB_SHARE = 0.5
"""A folder is a hub when its saved links lead to at least this share of different children."""
PARENT_HUB_MIN = 2
"""Fewest different children for the folder above an owner to count as a hub."""
SELF_HUB_MIN = 3
"""Fewest different children for a folder to be a hub rather than an owner."""
LOCALE_SEGMENT = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$", re.IGNORECASE)
"""A language path segment (``/en/``, ``/fr-ca/``)."""

OWNERS: dict[str, set[tuple[str, ...]]] = {}
"""Owner paths learned from the saved links, by host, as lower-case segments."""


def owner_path(url: str) -> tuple[list[str], bool]:
    """Return the path segments that can name a link's owner.

    A leading language segment and an ``[[owner_alias]]`` prefix are
    dropped. A query that is not tracking is kept as a last segment
    (``?q=gifts``), so searches and ``?id=`` pages are told apart.

    Args:
        url: A link on a shared host.

    Returns:
        The segments, in their own case, and whether they end at an
        ``@handle``, which is always the owner.
    """
    segments = path_segments(url)
    while len(segments) > 1 and LOCALE_SEGMENT.match(segments[0]):
        segments = segments[1:]
    segments = _without_alias(host_of(url), segments)
    for index, segment in enumerate(segments):
        if segment.startswith("@"):
            return segments[: index + 1], True
    query = canonical(url).partition("?")[2]
    return segments + ([f"?{query}"] if query else []), False


def _without_alias(host: str, segments: list[str]) -> list[str]:
    """Drop an ``[[owner_alias]]`` prefix (``patreon.com/c/ana`` is ``/ana``).

    Args:
        host: The link's host.
        segments: Its path segments.

    Returns:
        The segments without the prefix.
    """
    lowered = [s.lower() for s in segments]
    for prefix in OWNER_ALIASES.get(host, []):
        if len(segments) > len(prefix) and lowered[: len(prefix)] == prefix:
            return segments[len(prefix) :]
    return segments


class _Tree:
    """The saved links on one host, counted by path prefix."""

    def __init__(self) -> None:
        """Start empty."""
        self.count: Counter[tuple[str, ...]] = Counter()
        self.children: defaultdict[tuple[str, ...], set[str]] = defaultdict(set)

    def add(self, tokens: list[str]) -> None:
        """Count one saved link.

        Args:
            tokens: Its lower-case path segments.
        """
        for length in range(len(tokens) + 1):
            prefix = tuple(tokens[:length])
            self.count[prefix] += 1
            self.children[prefix].add(tokens[length] if length < len(tokens) else "")

    def is_hub(self, prefix: tuple[str, ...], least: int) -> bool:
        """Check whether the saved links under a folder mostly lead to different places.

        Args:
            prefix: The folder.
            least: Fewest different children it needs.

        Returns:
            True for a hub.
        """
        children = len(self.children[prefix])
        return children >= least and children / self.count[prefix] >= HUB_SHARE

    def owners(self) -> set[tuple[str, ...]]:
        """Find every owner folder: a child of a hub, with two or more links, that is not a hub.

        The shortest such folder on a link's path wins, so an owner's own
        sub-folders are never owners too.

        Returns:
            The owner folders.
        """
        found = {
            prefix
            for prefix, count in self.count.items()
            if prefix
            and count >= 2
            and self.is_hub(prefix[:-1], PARENT_HUB_MIN)
            and not self.is_hub(prefix, SELF_HUB_MIN)
        }
        return {p for p in found if not any(p[:n] in found for n in range(1, len(p)))}


def learn_owners(urls: Iterable[str]) -> None:
    """Learn who owns the saved links on shared hosts, for ``site_key`` and ``site_root``.

    Replaces what an earlier call learned.

    Args:
        urls: Every saved link.
    """
    pages = {canonical(u).lower(): u for u in urls if host_of(u) in MULTI_TENANT_HOSTS}
    trees: defaultdict[str, _Tree] = defaultdict(_Tree)
    for url in pages.values():
        segments, _ = owner_path(url)
        trees[host_of(url)].add([s.lower() for s in segments])
    OWNERS.clear()
    OWNERS.update({host: tree.owners() for host, tree in trees.items()})


def _owner_length(url: str) -> int:
    """Return how many of a link's ``owner_path`` segments name its owner.

    Args:
        url: A link on a shared host.

    Returns:
        The number of segments, or 0 when the link stands alone.
    """
    segments, handle = owner_path(url)
    if handle:
        return len(segments)
    tokens = tuple(s.lower() for s in segments)
    owners = OWNERS.get(host_of(url), set())
    return next((n for n in range(1, len(tokens)) if tokens[:n] in owners), 0)


def has_owner(url: str) -> bool:
    """Check whether a link on a shared host was grouped under an owner.

    Args:
        url: A link on a shared host.

    Returns:
        False when the link stands alone.
    """
    return _owner_length(url) > 0


def site_key(url: str) -> str:
    """Return the key that groups bookmarks belonging to the same owner.

    On a shared host this is the owner's path (``old.reddit.com/r/anki``)
    when ``learn_owners`` found one, otherwise the link itself. Every other
    host is keyed by itself.

    Args:
        url: A bookmark URL.

    Returns:
        The site key, lower-case.
    """
    host = host_of(url)
    if host not in MULTI_TENANT_HOSTS:
        return host
    length = _owner_length(url)
    if not length:
        _, slash, rest = canonical(url).partition("/")  # the host without its port, then the rest
        return f"{host}{slash}{rest}".lower()
    return f"{host}/{'/'.join(owner_path(url)[0][:length])}".lower()


def site_root(url: str) -> str:
    """Return the page that best represents a site's owner.

    Args:
        url: A bookmark URL.

    Returns:
        The origin for ordinary sites; on a shared host, the owner's page
        (``https://old.reddit.com/r/Anki``) or the link itself.
    """
    if host_of(url) not in MULTI_TENANT_HOSTS:
        return origin_of(url) + "/"
    length = _owner_length(url)
    if not length:
        return normalize(url)
    return f"{origin_of(url)}/{'/'.join(owner_path(url)[0][:length])}"
