"""Name finds so they can be recognized at a glance.

A find's detector label ("Donation", "Course / workshop", "Product: Mug")
says how it was found, not what it is. The report shows a specific title
instead: the product or event name, the words on the page that matched, or
the link's text, and keeps the label as the find's platform or rule. When
none of those names the find ("Shopify store", "Donate"), the title adds
what does: the owner in the link's address, the page's title, or the
site's name ("Donate: Farm Transparency Project").
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from .config import MULTI_TENANT_HOSTS, PHRASE_RULES, SHARED_SUFFIXES
from .detect import match_platform, squash
from .models import Signal
from .owners import owner_path
from .urls import host_of

GENERIC_LINK_TEXT = re.compile(
    r"^(buy( it)?( now)?|get( it| template| this)?|purchase|puchase|shop( now)?|order( now)?|donate( now)?|"
    r"give|subscribe|support|join|learn more|read more|more|visit|view|open|here|click here|this link|"
    r"link|download|go|start|open in( the)? app|(get it|download|available) (on|from)\b.*|get the app)[.!]?$",
    re.IGNORECASE,
)
"""Link texts that do not say what the link is ("Buy now", "Visit")."""
NAMED_LABEL = re.compile(r"^(?P<type>[^:]{2,20}): (?P<name>.+)$")
"""Detector labels that carry a name ("Product: Mug", "Event: Spring dance")."""
SLUG_WORD = re.compile(r"[a-z]{3,}", re.IGNORECASE)
"""A real word inside an address."""
SNIPPET_LIMIT = 220
"""Longest snippet shown before it is cut at a word."""
GENERIC_TITLE = re.compile(
    r"^((our|all|view|the|online|upcoming) )?(courses|classes|workshops|merch|merchandise|tickets|membership|"
    r"memberships|donations?|events|store|shop|gifts?|support us|give now|donate now)[.!]?$",
    re.IGNORECASE,
)
"""Titles that name a kind of offer but not whose ("Courses", "Donate now")."""
TITLE_SEPARATORS = re.compile(r"\s+[|\u2013\u2014\u00b7:\u2022-]\s+")
"""Separators between a page's name and its site's name in a title ("Shop | Ana's Pottery")."""
OWNER_NAME = re.compile(r"^[a-z0-9][\w-]{1,60}$", re.IGNORECASE)
"""A readable owner name in an address (``projectoutfox``), not an id with dots or symbols."""
DANGLING_WORD = re.compile(r"\b(of|to|a|an|the|for|in|on|by|with|at|from|your|our|my)$", re.IGNORECASE)
"""Words a phrase cannot end on: matched words ending in one are finished from the snippet."""
TITLE_LIMIT = 80
"""Longest page or site name added to a title."""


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
    while parts and re.fullmatch(r"(id)?\d+", parts[-1], re.IGNORECASE):
        parts = parts[:-1]  # "/app/help-scout/id966327660" is named by "help-scout"
    if not parts:
        return ""
    words = re.split(r"[-_+.]+", re.sub(r"\.(html?|php|aspx?)$", "", parts[-1], flags=re.IGNORECASE))
    if len(words) < 2 or not all(SLUG_WORD.fullmatch(w) or w.isdigit() for w in words):
        return ""
    return sentence_case(" ".join(words))


def owner_name(url: str) -> str:
    """Name the creator a platform link belongs to, from its address.

    ``thegoodfoodinstitute.substack.com`` gives "Thegoodfoodinstitute" and
    ``patreon.com/projectoutfox`` gives "Projectoutfox".

    Args:
        url: A platform link.

    Returns:
        The name, or an empty string when the address names no one.
    """
    host = host_of(url)
    labels = host.split(".")
    platform = match_platform(url)
    parent = ".".join(labels[1:])
    on_subdomain = parent in SHARED_SUFFIXES or (platform is not None and parent == platform.match)
    if len(labels) > 2 and labels[0] != "www" and on_subdomain:
        name = labels[0]
    elif host in MULTI_TENANT_HOSTS and owner_path(url)[0]:
        segments, handle = owner_path(url)
        name = (segments[-1] if handle else segments[0]).lstrip("@")
    else:
        return ""
    return sentence_case(re.sub(r"[-_]+", " ", name)) if OWNER_NAME.match(name) else ""


def clean_page_title(title: str) -> str:
    """Pick the useful part of a page title ("Home | Farm Transparency" gives "Farm Transparency").

    Args:
        title: A page's title.

    Returns:
        Its first part that is not generic, at most 80 characters, or an
        empty string.
    """
    for raw in TITLE_SEPARATORS.split(squash(title)):
        part = raw.strip()
        if len(part) >= 3 and not GENERIC_TITLE.match(part) and part.lower() not in ("home", "welcome", "homepage"):
            return part if len(part) <= TITLE_LIMIT else part[:TITLE_LIMIT].rsplit(" ", 1)[0] + "…"
    return ""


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
            return rule.action_only, _finished(squash(match.group(0)), signal.snippet[match.end() :])
    return False, ""


def _finished(words: str, rest: str) -> str:
    """Finish matched words that stop mid-phrase ("Give the gift of" becomes "Give the gift of nature").

    Args:
        words: The matched words.
        rest: The snippet text after the match.

    Returns:
        The words, followed by up to five more from the snippet, to the end
        of the phrase, when they end in a word such as "of" or "a".
    """
    if not DANGLING_WORD.search(words):
        return words
    phrase = re.split(r"[.!?;:|•\n]", rest, maxsplit=1)[0].split()[:5]
    return f"{words} {' '.join(phrase)}".strip()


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
    name = slug_title(signal.link or "") or owner_name(signal.link or "")
    return f"{signal.label}: {name}" if name else signal.label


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


def display_title(signal: Signal, site_name: str = "") -> str:
    """Name a find for the report.

    Args:
        signal: A find.
        site_name: The site's name, used when nothing else names the find.

    Returns:
        The title.
    """
    named = NAMED_LABEL.match(signal.label)
    if signal.method in ("jsonld", "meta", "shopify") and named:
        return named.group("name")
    if signal.method in ("link", "short-link"):
        title = _link_title(signal)
    elif signal.method == "phrase":
        title = _phrase_title(signal)
    else:
        title = signal.label
    return _with_context(title, signal, site_name)


def _with_context(title: str, signal: Signal, site_name: str) -> str:
    """Add whose offer it is to a title that only names a kind ("Shopify store", "Donate").

    Args:
        title: The title so far.
        signal: The find.
        site_name: The site's name.

    Returns:
        A bare label followed by the page's title, the owner named in the
        link, the page's address words, or the site's name, whichever is
        known first; a menu word followed by the home page's title or the
        site's name.
    """
    bare = title == signal.label and not NAMED_LABEL.match(title)  # "Course: Pottery" names itself
    if not bare and not GENERIC_TITLE.match(title) and not GENERIC_LINK_TEXT.match(title):
        return title
    if bare:
        owner = owner_name(signal.link) if signal.link else ""
        context = clean_page_title(signal.page_title) or owner or slug_title(signal.page_url) or site_name
    else:  # a menu word ("Donate") is the site's, wherever it was seen
        on_home = urlparse(signal.page_url).path in ("", "/")
        context = (clean_page_title(signal.page_title) if on_home else "") or site_name
    return f"{title}: {context}" if context and context.lower() != title.lower() else title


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
    if len(words) > 1 and words[0][:1].islower():
        words = words[1:]
        words[0] = "…" + words[0]
    out = " ".join(words)
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0] + "…"
    elif not out.endswith((".", "!", "?", "…")) and len(text) >= 150:
        out = out.rsplit(" ", 1)[0] + "…"
    return out
