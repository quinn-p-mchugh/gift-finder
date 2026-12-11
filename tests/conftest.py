"""Shared test settings."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from gift_finder import owners

ROOT = Path(__file__).resolve().parents[1]
"""The project folder."""


@pytest.fixture(autouse=True)
def no_learned_owners() -> Iterator[None]:
    """Start and end every test with no owners learned, since build_plan learns them for the whole process.

    Yields:
        Nothing; the test runs here.
    """
    owners.OWNERS.clear()
    yield
    owners.OWNERS.clear()
