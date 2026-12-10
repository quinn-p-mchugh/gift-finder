"""Resumable results storage as JSON Lines."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable
from pathlib import Path

from .models import SiteResult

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
