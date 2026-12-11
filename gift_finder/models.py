"""Plain data types shared across modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class Bookmark:
    """One saved link from the user's bookmark export.

    Attributes:
        url: The saved address.
        title: The saved title, possibly empty.
        folder: Collection path such as ``Resources/GitHub Stars``.
        tags: Tags attached to the bookmark.
        created: When it was saved (ISO 8601), when the source says.
    """

    url: str
    title: str = ""
    folder: str = ""
    tags: tuple = ()
    created: str = ""


@dataclass
class Site:
    """A unit of crawling: one website, channel or account.

    Attributes:
        key: Stable identifier, e.g. ``example.org`` or ``medium.com/@ana``.
        start_url: First page to open.
        bookmarks: Every bookmark that belongs to this site.
        source: How the site was derived: ``web``, ``youtube``, ``github``.
    """

    key: str
    start_url: str
    bookmarks: list[Bookmark] = field(default_factory=list)
    source: str = "web"


@dataclass
class Signal:
    """Evidence of one way to support or gift a site's owner.

    Attributes:
        kind: One of the ``config.KIND_*`` constants.
        label: Short description, e.g. ``Patreon`` or ``Gift card``.
        page_url: Page where the evidence was found.
        link: Address to act on, when there is one.
        price: Price text seen near the evidence.
        snippet: Surrounding text, trimmed.
        giftable: True when the evidence itself says it can be given.
        method: How it was found: ``link``, ``phrase``, ``jsonld``,
            ``meta``, ``shopify``, ``funding``, ``youtube``, ``bookmark``.
        page_title: Title of the page where it was found; empty in results
            saved by older versions.
    """

    kind: str
    label: str
    page_url: str
    link: str = ""
    price: str = ""
    snippet: str = ""
    giftable: bool = False
    method: str = ""
    page_title: str = ""

    def dedupe_key(self) -> tuple:
        """Return the tuple used to drop repeated evidence.

        Returns:
            A tuple of kind, label and link (or snippet when no link).
        """
        return (self.kind, self.label, self.link or self.snippet[:60])


@dataclass
class PageResult:
    """What one page load produced.

    Attributes:
        requested_url: Address that was requested.
        final_url: Address after redirects.
        status: HTTP status, or 0 when the load failed.
        title: Document title.
        text: Visible text.
        links: ``(href, anchor_text)`` pairs.
        html: Full HTML, used for embedded data.
        error: Error message when the load failed.
    """

    requested_url: str
    final_url: str = ""
    status: int = 0
    title: str = ""
    text: str = ""
    links: list[tuple] = field(default_factory=list)
    html: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        """Whether the page loaded with a non-error status.

        Returns:
            True for a loaded page with status below 400.
        """
        return not self.error and 0 < self.status < 400


@dataclass
class SiteResult:
    """Everything learned about one site.

    Attributes:
        key: The site's key.
        source: How the site was derived.
        status: ``ok``, ``dead``, ``blocked``, ``robots``, ``error`` or ``timeout``.
        pages_visited: Addresses opened.
        signals: Evidence found.
        note: Extra detail about the status.
    """

    key: str
    source: str
    status: str = "ok"
    pages_visited: list[str] = field(default_factory=list)
    signals: list[Signal] = field(default_factory=list)
    note: str = ""

    def to_json(self) -> dict:
        """Serialize for the results file.

        Returns:
            A JSON-safe dictionary.
        """
        return asdict(self)

    @staticmethod
    def from_json(data: dict) -> SiteResult:
        """Rebuild a result read from the results file.

        Args:
            data: Dictionary produced by :meth:`to_json`.

        Returns:
            The reconstructed result.
        """
        signals = [Signal(**s) for s in data.get("signals", [])]
        return SiteResult(
            key=data["key"],
            source=data.get("source", "web"),
            status=data.get("status", "ok"),
            pages_visited=list(data.get("pages_visited", [])),
            signals=signals,
            note=data.get("note", ""),
        )


def first_or_none(items: list) -> object | None:
    """Return the first element of a list, or None when it is empty.

    Args:
        items: Any list.

    Returns:
        The first element or None.
    """
    return items[0] if items else None
