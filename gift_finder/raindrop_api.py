"""Read bookmarks directly from Raindrop.io with an API token.

Uses the documented REST API (https://developer.raindrop.io): collections
from ``/collections`` and ``/collections/childrens``, bookmarks from
``/raindrops/{collectionId}`` (0 = everything except Trash), 50 per page.
Only the standard library is used.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence

from .models import Bookmark

LOG = logging.getLogger(__name__)

API = "https://api.raindrop.io/rest/v1"
"""Raindrop.io REST API base address."""
PER_PAGE = 50
"""Bookmarks per API page (the most Raindrop allows)."""
ALL_EXCEPT_TRASH = 0
"""Raindrop's collection id meaning every bookmark except the trash."""
UNSORTED = -1
"""Raindrop's collection id for unsorted bookmarks."""
MIN_INTERVAL_S = 0.5  # 120 requests per minute
"""Seconds between API requests: Raindrop allows 120 requests per minute."""

Opener = Callable[[urllib.request.Request, float], bytes]


def _default_opener(request: urllib.request.Request, timeout: float) -> bytes:
    """Send a request with urllib.

    Args:
        request: Prepared request.
        timeout: Seconds allowed.

    Returns:
        Response body.
    """
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


class RaindropClient:
    """Minimal read-only Raindrop.io API client.

    Attributes:
        token: Test token or OAuth access token.
    """

    def __init__(self, token: str, opener: Opener | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        """Create a client.

        Args:
            token: Test token from https://app.raindrop.io/settings/integrations.
            opener: Function that sends a request; replaceable for tests.
            sleep: Sleep function; replaceable for tests.
        """
        self.token = token
        self._open = opener or _default_opener
        self._sleep = sleep
        self._last = 0.0

    def get(self, path: str, retries: int = 3) -> dict:
        """GET a JSON endpoint, pacing requests and retrying on 429 and 5xx.

        Args:
            path: Path after ``/rest/v1``, with any query string.
            retries: Extra attempts after a rate-limit or server error.

        Returns:
            Parsed JSON.

        Raises:
            PermissionError: When the token is rejected.
            urllib.error.URLError: When the API stays unreachable.
        """
        wait = MIN_INTERVAL_S - (time.monotonic() - self._last)
        if wait > 0:
            self._sleep(wait)
        request = urllib.request.Request(
            API + path, headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        )
        for attempt in range(retries + 1):
            try:
                self._last = time.monotonic()
                return json.loads(self._open(request, 30))
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    raise PermissionError("Raindrop rejected the token (HTTP 401)") from exc
                if exc.code not in (429, 500, 502, 503, 504) or attempt == retries:
                    raise
                self._sleep(_retry_delay(exc, attempt))
        raise RuntimeError("unreachable")

    def collection_paths(self) -> dict[int, str]:
        """Map every collection id to its full path ("Parent/Child").

        Returns:
            Paths keyed by id, including Unsorted (-1).
        """
        items = self.get("/collections").get("items", []) + self.get("/collections/childrens").get("items", [])
        return collection_paths(items)

    def bookmarks(self, collection_id: int = ALL_EXCEPT_TRASH, paths: dict[int, str] | None = None) -> list[Bookmark]:
        """Fetch every bookmark in a collection, including nested collections.

        Args:
            collection_id: Collection id; 0 means all except Trash.
            paths: Collection paths, when already fetched.

        Returns:
            Bookmarks with collection paths as folders.
        """
        paths = paths if paths is not None else self.collection_paths()
        nested = "&nested=true" if collection_id != ALL_EXCEPT_TRASH else ""
        out: list[Bookmark] = []
        page = 0
        while True:
            data = self.get(f"/raindrops/{collection_id}?perpage={PER_PAGE}&page={page}{nested}")
            items = data.get("items", []) or []
            out.extend(raindrop_to_bookmark(item, paths) for item in items)
            if len(items) < PER_PAGE:
                break
            page += 1
        LOG.info("Read %d bookmarks from the Raindrop API", len(out))
        return out


def _retry_delay(exc: urllib.error.HTTPError, attempt: int) -> float:
    """Seconds to wait before retrying, honouring ``X-RateLimit-Reset``.

    Args:
        exc: The error response.
        attempt: Zero-based attempt number.

    Returns:
        Seconds to sleep (1 to 60).
    """
    reset = exc.headers.get("X-RateLimit-Reset") if exc.headers else None
    if reset and reset.isdigit():
        return float(min(60, max(1, int(reset) - int(time.time()))))
    return float(min(60, 2 ** (attempt + 1)))


def collection_paths(items: Sequence[dict]) -> dict[int, str]:
    """Build "Parent / Child" paths (as in Raindrop's CSV export) from collections.

    Args:
        items: Collection objects with ``_id``, ``title`` and optional
            ``parent.$id``.

    Returns:
        Paths keyed by id, plus -1 for Unsorted.
    """
    by_id: dict[int, dict] = {item["_id"]: item for item in items if isinstance(item.get("_id"), int)}
    paths: dict[int, str] = {UNSORTED: "Unsorted"}
    for cid in by_id:
        names: list[str] = []
        seen: set[int] = set()
        current: int | None = cid
        while current is not None and current in by_id and current not in seen:
            seen.add(current)
            names.insert(0, str(by_id[current].get("title", "")))
            current = (by_id[current].get("parent") or {}).get("$id")
        paths[cid] = " / ".join(names)
    return paths


def raindrop_to_bookmark(item: dict, paths: dict[int, str]) -> Bookmark:
    """Convert one raindrop object into a bookmark.

    Args:
        item: Raindrop object (``link``, ``title``, ``tags``, ``collection.$id``).
        paths: Collection paths from ``collection_paths``.

    Returns:
        The bookmark.
    """
    cid = (item.get("collection") or {}).get("$id", item.get("collectionId"))
    return Bookmark(
        url=str(item.get("link", "")).strip(),
        title=str(item.get("title", "")).strip(),
        folder=paths.get(cid, "") if isinstance(cid, int) else "",
        tags=tuple(item.get("tags") or ()),
        created=str(item.get("created", "")),
    )


def find_collection(paths: dict[int, str], name: str) -> int | None:
    """Find a collection id by id, full path or name (case-insensitive).

    Args:
        paths: Collection paths.
        name: ``"12345"``, ``"Parent/Child"`` or ``"Child"``.

    Returns:
        The id, or None.
    """
    if name.lstrip("-").isdigit():
        return int(name)
    wanted = name.strip().lower()
    for cid, path in paths.items():
        if path.lower().replace(" / ", "/") == wanted.replace(" / ", "/"):
            return cid
    for cid, path in paths.items():
        if path.lower().rsplit(" / ", 1)[-1] == wanted:
            return cid
    return None
