"""Name finds so they can be recognized at a glance.

A find's detector label ("Donation", "Course / workshop", "Product: Mug")
says how it was found, not what it is. The report shows a specific title
instead: the product or event name, the words on the page that matched, or
the link's text, and keeps the label as the find's platform or rule.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .config import PHRASE_RULES
from .detect import squash
from .models import Signal

GENERIC_LINK_TEXT = re.compile(
    r"^(buy( it)?( now)?|get( it| template| this)?|purchase|puchase|shop( now)?|order( now)?|donate( now)?|"
    r"give|subscribe|support|join|learn more|read more|more|visit|view|open|here|click here|this link|"
    r"link|download|go|start)[.!]?$",
    re.IGNORECASE,
)
"""Link texts that do not say what the link is ("Buy now", "Visit")."""
NAMED_LABEL = re.compile(r"^(?P<type>[^:]{2,20}): (?P<name>.+)$")
"""Detector labels that carry a name ("Product: Mug", "Event: Spring dance")."""
SLUG_WORD = re.compile(r"[a-z]{3,}", re.IGNORECASE)
"""A real word inside an address."""
SNIPPET_LIMIT = 220
"""Longest snippet shown before it is cut at a word."""


def sentence_case(text: str) -> str:
    """Tame text written in capitals ("BUY THE BOOK" becomes "Buy the book").

    Args:
        text: Short text.

    Returns:
        The text, with all-capital text in sentence case and other text unchanged.
    """
    text = squash(text)
    letters = [c for c in text if c.isalpha()]
    if letters and all(c.isupper() for c in letters) and len(letters) > 3:
        return text[:1].upper() + text[1:].lower()
    return text[:1].upper() + text[1:]


def slug_title(url: str) -> str:
    """Make a title from a link's last path part ("/l/carrd-testimonials" gives "Carrd testimonials").

    Args:
        url: The link.

    Returns:
        The title, or an empty string when the path is an id ("/b/zsavY") or empty.
    """
    parts = [p for p in urlparse(url).path.split("/") if p]
    if not parts:
        return ""
    words = re.split(r"[-_+.]+", parts[-1])
    if len(words) < 2 or not all(SLUG_WORD.fullmatch(w) or w.isdigit() for w in words):
        return ""
    return sentence_case(" ".join(words))


def _first_rule_match(signal: Signal) -> tuple[bool, str]:
    """Find the first phrase rule of a find's label that matches its snippet.

    Args:
        signal: A phrase find.

    Returns:
        ``(links_only, matched words)``; the words are empty when no rule matches.
    """
    for rule in PHRASE_RULES:
        if rule.label != signal.label:
            continue
        match = rule.pattern.search(signal.snippet)
        if match and match.group(0).strip():
            return rule.action_only, squash(match.group(0))
    return False, ""


def matched_text(signal: Signal) -> str:
    """Find the words a phrase rule matched in a find's snippet.

    Args:
        signal: A phrase find.

    Returns:
        The matched words, or an empty string.
    """
    return _first_rule_match(signal)[1]


def _link_title(signal: Signal) -> str:
    """Name a link to a platform by its text, or by its address when the text is generic.

    Args:
        signal: A link find.

    Returns:
        The title.
    """
    text = squash(signal.snippet)
    readable = (
        text
        and "->" not in text
        and not text.lower().startswith(("http://", "https://"))
        and len(text) <= 90
        and not GENERIC_LINK_TEXT.match(text)
    )
    if readable and text.lower() != signal.label.lower():
        return f"{signal.label}: {sentence_case(text)}"
    slug = slug_title(signal.link or "")
    return f"{signal.label}: {slug}" if slug else signal.label


def _phrase_title(signal: Signal) -> str:
    """Name a phrase find by its link or button text, or by the words that matched in body text.

    Args:
        signal: A phrase find.

    Returns:
        The title.
    """
    links_only, words = _first_rule_match(signal)
    text = squash(signal.snippet)
    if links_only and text and len(text) <= 80:
        return sentence_case(text)  # a link or button: its whole text names it
    return sentence_case(words) or signal.label


def display_title(signal: Signal) -> str:
    """Name a find for the report.

    Args:
        signal: A find.

    Returns:
        The title.
    """
    named = NAMED_LABEL.match(signal.label)
    if signal.method in ("jsonld", "meta", "shopify") and named:
        return named.group("name")
    if signal.method in ("link", "short-link"):
        return _link_title(signal)
    if signal.method == "phrase":
        return _phrase_title(signal)
    return signal.label


def platform_of(signal: Signal) -> str:
    """Name the platform a find is on, for the report's Platform filter.

    Args:
        signal: A find.

    Returns:
        The platform ("Patreon", "Shopify store"), or an empty string for page text.
    """
    if signal.method in ("link", "short-link", "bookmark"):
        return signal.label
    if signal.method == "meta" and signal.label.endswith(" store"):
        return signal.label
    if signal.method == "shopify":
        return "Shopify store"
    return ""


def trim_snippet(text: str, limit: int = SNIPPET_LIMIT) -> str:
    """Cut a snippet at whole words, marking cuts with an ellipsis.

    Snippets are windows of page text and often start or end mid-word
    ("nd the same belief").

    Args:
        text: The snippet.
        limit: Longest result before the ellipsis.

    Returns:
        The snippet without broken words at either end.
    """
    text = squash(text).lstrip(",.;:!?)-– ")
    if len(text) < 60:
        return text
    words = text.split(" ")
    if words[0][:1].islower() and len(words) > 1:
        words = words[1:]
        words[0] = "…" + words[0]
    out = " ".join(words)
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "…"
    elif not out.endswith((".", "!", "?", "…")) and len(text) >= 150:
        out = out.rsplit(" ", 1)[0] + "…"
    return out
