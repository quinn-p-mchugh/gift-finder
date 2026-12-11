"""Exchange rates for showing every price in one currency.

Rates are the European Central Bank's daily reference rates, through the
CurrencyConverter package. It ships a copy, so conversion works offline;
by default gift-finder downloads the day's file from the ECB first. These
are reference rates published once a working day, not live market quotes,
so converted prices are shown as approximate.
"""

from __future__ import annotations

import logging
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from currency_converter import SINGLE_DAY_CURRENCY_FILE, SINGLE_DAY_ECB_URL, CurrencyConverter

from . import __version__

LOG = logging.getLogger(__name__)

DOWNLOAD_TIMEOUT_S = 15
"""Seconds allowed for downloading the day's rates before using the bundled copy."""
SOURCE_DOWNLOADED = "European Central Bank reference rates, downloaded"
"""How rates fetched during this run are described."""
SOURCE_BUNDLED = "European Central Bank reference rates bundled with CurrencyConverter"
"""How the offline copy is described."""


@dataclass(frozen=True)
class Rates:
    """Exchange rates, as units of each currency per euro.

    Attributes:
        per_eur: Units of each currency for one euro; EUR itself is 1.
        date: The day the rates are for (YYYY-MM-DD).
        source: Where they came from, for the report's footnote.
    """

    per_eur: dict[str, float]
    date: str
    source: str

    def convert(self, amount: float, from_currency: str, to_currency: str) -> float | None:
        """Convert an amount between two currencies.

        Args:
            amount: The amount.
            from_currency: Its ISO code.
            to_currency: The ISO code wanted.

        Returns:
            The converted amount, or None when either currency has no rate.
        """
        if from_currency not in self.per_eur or to_currency not in self.per_eur:
            return None
        return amount * self.per_eur[to_currency] / self.per_eur[from_currency]


def _download(url: str, folder: Path) -> Path | None:
    """Download the ECB's daily rates file.

    Args:
        url: Address of the zip file.
        folder: Where to save it.

    Returns:
        The saved file, or None when it could not be downloaded.
    """
    target = folder / "eurofxref.zip"
    request = urllib.request.Request(url, headers={"User-Agent": f"gift-finder/{__version__}"})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_S) as response:
            target.write_bytes(response.read())
    except OSError as exc:
        LOG.info("Could not download today's exchange rates (%s); using the bundled copy.", exc)
        return None
    return target


NA_VALUES = frozenset({"", "N/A", " N/A"})
"""Missing rates. The daily file puts a space after each comma, which CurrencyConverter's default misses."""


def _from_file(path: str, source: str) -> Rates:
    """Read rates from an ECB file (CSV or zip).

    Args:
        path: The file.
        source: How to describe it.

    Returns:
        The rates for the latest day in the file.
    """
    converter = CurrencyConverter(path, na_values=NA_VALUES)
    per_eur = {"EUR": 1.0}
    for code in sorted(converter.currencies - {"EUR"}):
        try:
            per_eur[code] = float(converter.convert(1, "EUR", code))
        except Exception:  # the ECB sometimes publishes "N/A" for one currency; keep the others
            LOG.debug("No rate for %s in %s", code, path)
    date = max(bounds.last_date for bounds in converter.bounds.values()).isoformat()
    return Rates(per_eur=per_eur, date=date, source=source)


def load_rates(offline: bool = False, url: str = SINGLE_DAY_ECB_URL) -> Rates:
    """Get the latest exchange rates.

    Args:
        offline: Use the copy bundled with CurrencyConverter without trying the network.
        url: Where to download the day's rates from.

    Returns:
        The rates. The bundled copy is used when the download fails or the
        file cannot be read.
    """
    if not offline:
        with tempfile.TemporaryDirectory() as folder:
            downloaded = _download(url, Path(folder))
            if downloaded:
                try:
                    return _from_file(str(downloaded), SOURCE_DOWNLOADED)
                except Exception as exc:  # a broken download must not stop the report
                    LOG.info("Could not read the downloaded rates (%s); using the bundled copy.", exc)
    return _from_file(SINGLE_DAY_CURRENCY_FILE, SOURCE_BUNDLED)
