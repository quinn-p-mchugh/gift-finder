"""robots.txt handling with a per-origin cache."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from protego import Protego

from .urls import origin_of

LOG = logging.getLogger(__name__)

# Fetches a URL and returns (status, body) or None on failure.
Fetcher = Callable[[str], Awaitable[tuple | None]]


def parse_robots(body: str) -> Protego:
    """Build a parser from robots.txt text.

    Protego follows RFC 9309, including ``*`` and ``$`` in paths and the
    longest-match rule, which Python's ``urllib.robotparser`` does not.

    Args:
        body: robots.txt contents; empty means everything is allowed.

    Returns:
        A ready parser.
    """
    return Protego.parse(body or "")


def _looks_like_html(body: str) -> bool:
    """Tell whether a "robots.txt" answer is really an HTML page.

    Some sites answer every address with their home page; reading that as
    robots rules could block or allow things by accident.

    Args:
        body: Response text.

    Returns:
        True for HTML.
    """
    return (body or "").lstrip()[:200].lower().startswith(("<!doctype html", "<html"))


class RobotsCache:
    """Answer "may I fetch this URL?" with one robots.txt request per origin.

    Attributes:
        user_agent: Agent name matched against robots.txt groups.
    """

    def __init__(self, fetch: Fetcher, user_agent: str = "*") -> None:
        """Create the cache.

        Args:
            fetch: Coroutine that downloads a URL.
            user_agent: Agent name matched against robots.txt groups.
        """
        self._fetch = fetch
        self.user_agent = user_agent
        self._parsers: dict[str, Protego] = {}

    async def _parser_for(self, url: str) -> Protego:
        """Return the cached parser for a URL's origin, fetching it if needed.

        Args:
            url: Any URL on the origin.

        Returns:
            The parser. Following RFC 9309, any 4xx answer (including 401
            and 403, which bot shields often send) means there are no rules,
            so everything is allowed; so does an unreachable robots.txt.
        """
        origin = origin_of(url)
        if origin not in self._parsers:
            result = await self._fetch(origin + "/robots.txt")
            if result and 200 <= result[0] < 300 and not _looks_like_html(result[1]):
                parser = parse_robots(result[1])
            else:
                parser = parse_robots("")
            self._parsers[origin] = parser
        return self._parsers[origin]

    async def allowed(self, url: str) -> bool:
        """Check whether robots.txt allows fetching a URL.

        Args:
            url: Absolute URL.

        Returns:
            True when allowed or when robots.txt cannot be read.
        """
        parser = await self._parser_for(url)
        try:
            return parser.can_fetch(url, self.user_agent)
        except Exception:  # a parser can raise on odd input
            LOG.debug("robots parse problem for %s", url)
            return True

    async def sitemaps(self, url: str) -> list:
        """List sitemap URLs declared in robots.txt.

        Args:
            url: Any URL on the origin.

        Returns:
            Sitemap URLs, possibly empty.
        """
        parser = await self._parser_for(url)
        return list(parser.sitemaps)
