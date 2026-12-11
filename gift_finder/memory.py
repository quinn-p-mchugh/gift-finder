"""What one run has already done, shared by every row so nothing is repeated."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from .models import Signal
from .urls import canonical

# owner of a cached page
HOME, SITE, PAGE, OTHER = "home", "site", "page", "other"


@dataclass
class RunMemory:
    """Pages, redirects and site states already known in this run.

    Attributes:
        pages: Canonical URL to ``(owner, findings, links)`` for every page
            read. Owner is ``home`` (a site's home page), ``site`` (another
            page of a site-wide check), ``page`` (a saved page's crawl) or
            ``other`` (link-in-bio pages, creator sites, items).
        short_links: Short link to where it leads (None when unresolvable).
        shopify_checked: Origins whose Shopify product list was requested.
        site_status: Site key to ``(status, note)`` for sites found dead or
            blocked, so their other rows do not try again.
        addresses: Canonical URL to every address the same page was read
            under (requested and final), so a saved copy keeps them all.
    """

    pages: dict[str, tuple[str, list[Signal], list]] = field(default_factory=dict)
    short_links: dict[str, str | None] = field(default_factory=dict)
    shopify_checked: set[str] = field(default_factory=set)
    site_status: dict[str, tuple[str, str]] = field(default_factory=dict)
    addresses: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def page(self, url: str) -> tuple[str, list[Signal], list] | None:
        """Look up a page already read.

        Args:
            url: Any spelling of the page's address.

        Returns:
            ``(owner, findings, links)`` or None.
        """
        return self.pages.get(canonical(url))

    def remember(self, urls: Sequence[str], owner: str, signals: list[Signal], links: list) -> None:
        """Record a page read under each of its addresses (first record wins).

        Args:
            urls: The requested and final addresses.
            owner: Who read it (see ``pages``).
            signals: Its findings.
            links: Its ``(href, anchor)`` links.
        """
        record = (owner, signals, list(links))
        known = tuple(sorted({u for u in urls if u}))
        for url in known:
            key = canonical(url)
            if key not in self.pages:
                self.pages[key] = record
                self.addresses[key] = known
