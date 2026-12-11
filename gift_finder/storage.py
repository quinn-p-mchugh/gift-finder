"""Resumable results storage as JSON Lines."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Iterable
from dataclasses import asdict
from pathlib import Path

from .memory import RunMemory
from .models import Signal, SiteResult
from .urls import canonical

LOG = logging.getLogger(__name__)

RETRYABLE_STATUSES = frozenset({"error", "timeout", "blocked", "rate-limited"})
"""Statuses crawled again with ``--retry-failed``."""


class ResultStore:
    """Append-only store of site results; the latest line per site wins.

    Attributes:
        path: The ``.jsonl`` file.
    """

    def __init__(self, path: Path) -> None:
        """Open (or prepare to create) a store.

        Args:
            path: The ``.jsonl`` file.
        """
        self.path = path
        self._results: dict[str, SiteResult] = self._load()

    def _load(self) -> dict[str, SiteResult]:
        """Read existing results, skipping damaged lines.

        Returns:
            Results keyed by site key.
        """
        results: dict[str, SiteResult] = {}
        if not self.path.exists():
            return results
        with self.path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    result = SiteResult.from_json(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    LOG.warning("Skipping damaged line %d in %s", number, self.path)
                    continue
                results[result.key] = result
        return results

    def done_keys(self, retry_statuses: Iterable[str] = ()) -> set:
        """Return keys that need no further crawling.

        Args:
            retry_statuses: Statuses that should be crawled again.

        Returns:
            Site keys already finished.
        """
        retry = set(retry_statuses)
        return {k for k, r in self._results.items() if r.status not in retry}

    def save(self, result: SiteResult) -> None:
        """Append one result and flush it to disk immediately.

        Args:
            result: Result to store.
        """
        self._results[result.key] = result
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result.to_json(), ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def all(self) -> dict[str, SiteResult]:
        """Return every stored result.

        Returns:
            Results keyed by site key.
        """
        return dict(self._results)


class PageStore:
    """Append-only store of the pages finished rows read, so a later run reuses them.

    Each line holds one page: the row that read it, every address it was
    read under, who read it (see ``RunMemory.pages``), its findings and the
    links a reusing row can act on. A resumed run then opens no page that
    the rows already finished have read, just as an unbroken run would not.

    Attributes:
        path: The ``.jsonl`` file.
    """

    def __init__(self, path: Path) -> None:
        """Prepare a store; nothing is read until ``load_into``.

        Args:
            path: The ``.jsonl`` file.
        """
        self.path = path
        self._written: set[str] = set()

    def load_into(self, memory: RunMemory, skip_rows: Iterable[str] = ()) -> int:
        """Add saved pages to a run's memory, skipping damaged lines.

        Args:
            memory: The run's memory.
            skip_rows: Rows about to be crawled again, whose pages must be read afresh.

        Returns:
            Number of pages added.
        """
        if not self.path.exists():
            return 0
        skip, added = set(skip_rows), 0
        with self.path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                added += self._load_line(memory, line, number, skip)
        return added

    def _load_line(self, memory: RunMemory, line: str, number: int, skip: set[str]) -> int:
        """Add one saved page to memory.

        Args:
            memory: The run's memory.
            line: One line of the file.
            number: Its line number, for the warning.
            skip: Rows whose pages are left out.

        Returns:
            1 when a new page was added, else 0.
        """
        if not line.strip():
            return 0
        try:
            data = json.loads(line)
            if data["row"] in skip:
                return 0
            addresses = [str(a) for a in data["addresses"]]
            new = canonical(addresses[0]) not in memory.pages
            signals = [Signal(**s) for s in data.get("signals", [])]
            memory.remember(addresses, str(data["owner"]), signals, [tuple(pair) for pair in data.get("links", [])])
        except (ValueError, KeyError, TypeError, IndexError):
            LOG.warning("Skipping damaged line %d in %s", number, self.path)
            return 0
        self._written.add(canonical(addresses[0]))
        return int(new)

    def save_row(self, result: SiteResult, memory: RunMemory, keep_links: Callable[[str, list], list]) -> None:
        """Append the pages a finished row read, and flush them to disk.

        Args:
            result: The finished row.
            memory: The run's memory, which holds each page's findings and links.
            keep_links: Picks the links worth saving for a page.
        """
        lines = []
        for url in result.pages_visited:
            key = canonical(url)
            if key in self._written or key not in memory.pages:
                continue
            owner, signals, links = memory.pages[key]
            addresses = memory.addresses.get(key, (url,))
            self._written.update(canonical(a) for a in addresses)
            page: dict[str, object] = {"row": result.key, "addresses": list(addresses), "owner": owner}
            page.update(signals=[asdict(s) for s in signals], links=keep_links(addresses[0], links))
            lines.append(json.dumps(page, ensure_ascii=False))
        if not lines:
            return
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
