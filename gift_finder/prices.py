"""Read a find's price text as an amount in a known currency.

Prices arrive as text in many forms ("$15 per class", "£8/month",
"25.00 USD", "from 10.00 USD", "$10.00; $25.00"). price-parser reads the
amount and the currency sign or code; this module turns the sign into an ISO
code. A bare "$" is US dollars unless the site's address says otherwise
(``.ca`` is Canadian dollars), and is marked as assumed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from price_parser import Price

SIGNS = {
    "$": "USD",
    "US$": "USD",
    "USD$": "USD",
    "CA$": "CAD",
    "C$": "CAD",
    "CAD$": "CAD",
    "A$": "AUD",
    "AU$": "AUD",
    "NZ$": "NZD",
    "S$": "SGD",
    "HK$": "HKD",
    "MX$": "MXN",
    "R$": "BRL",
    "£": "GBP",
    "€": "EUR",
    "¥": "JPY",
    "₹": "INR",
    "₩": "KRW",
    "₺": "TRY",
    "zł": "PLN",
    "kr": "SEK",
}
"""Currency signs and the ISO code each means."""
DOLLAR_BY_TLD = {"ca": "CAD", "au": "AUD", "nz": "NZD", "sg": "SGD", "hk": "HKD"}
"""Country domains where a bare "$" means that country's dollar."""
ISO_CODE = re.compile(r"^[A-Z]{3}$")
"""A three-letter currency code."""


@dataclass(frozen=True)
class Amount:
    """A price as a number.

    Attributes:
        value: The lowest amount in the text; 0 for "Free".
        currency: ISO code, or empty when unknown or free.
        assumed: True when the currency was guessed from a bare "$".
    """

    value: float
    currency: str
    assumed: bool = False


def dollar_for(site: str) -> str:
    """Say which dollar a bare "$" means on a site.

    Args:
        site: The site's host or key, such as ``shop.example.ca``.

    Returns:
        An ISO code; US dollars unless the domain is Canadian, Australian and so on.
    """
    host = site.split("/", 1)[0].lower()
    return DOLLAR_BY_TLD.get(host.rsplit(".", 1)[-1], "USD")


def _currency(sign: str | None, site: str) -> tuple[str, bool]:
    """Turn a currency sign or code into an ISO code.

    Args:
        sign: What price-parser found ("$", "£", "GBP", "CA$").
        site: The site's host, for a bare "$".

    Returns:
        ``(code, assumed)``; the code is empty when unknown.
    """
    text = (sign or "").strip()
    if text == "$":
        return dollar_for(site), True
    if ISO_CODE.match(text.upper()):
        return text.upper(), False
    return SIGNS.get(text, SIGNS.get(text.upper(), "")), False


def parse_price(text: str, site: str = "") -> Amount | None:
    """Read the lowest price in a find's price text.

    Args:
        text: The price as shown, possibly several joined with "; ".
        site: The site's host, for a bare "$".

    Returns:
        The amount, or None when the text holds no number.
    """
    if not text:
        return None
    if text.strip().lower() == "free":
        return Amount(0.0, "")
    best: Amount | None = None
    for part in text.split(";"):
        price = Price.fromstring(part)
        if price.amount_float is None:
            continue
        code, assumed = _currency(price.currency, site)
        if best is None or price.amount_float < best.value:
            best = Amount(price.amount_float, code, assumed)
    return best
