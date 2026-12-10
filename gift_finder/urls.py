"""URL helpers. Every function here is pure and has no network access."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import parse_qs, unquote, urljoin, urlparse, urlunparse

import tldextract

from .config import (
    MULTI_TENANT_HOSTS,
    NO_CRAWL_RULES,
    OWNER_CONTAINER_SEGMENTS,
    SHARED_SUFFIXES,
    SHORTENER_HOSTS,
    WIKIPEDIA_SUFFIX,
    YOUTUBE_HOSTS,
    NoCrawlRule,
)

TRACKING_PARAMS = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "ref=", "_hs")
"""Query parameters that only track visitors; removed when comparing addresses."""


def host_of(url: str) -> str:
    """Return the lower-case host of a URL without a leading ``www.``.

    Args:
        url: Any URL.

    Returns:
        The host, or an empty string when the URL has none.
    """
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def path_segments(url: str) -> list:
    """Split a URL path into its non-empty segments.

    Args:
        url: Any URL.

    Returns:
        A list of path segments.
    """
    return [seg for seg in urlparse(url).path.split("/") if seg]


def origin_of(url: str) -> str:
    """Return ``scheme://host[:port]`` for a URL.

    Args:
        url: Any absolute URL.

    Returns:
        The origin.
    """
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def host_matches(host: str, candidates: Iterable[str]) -> bool:
    """Check whether a host equals or is a subdomain of any candidate.

    Args:
        host: Host to test, already lower-case.
        candidates: Hosts to compare against.

    Returns:
        True on a match.
    """
    return any(host == c or host.endswith("." + c) for c in candidates)


def normalize(url: str) -> str:
    """Drop fragments, tracking parameters and trailing slashes.

    Args:
        url: Any absolute URL.

    Returns:
        A URL suitable for de-duplication.
    """
    parsed = urlparse(url)
    query = "&".join(part for part in parsed.query.split("&") if part and not part.lower().startswith(TRACKING_PARAMS))
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", query, ""))


INDEX_FILES = re.compile(r"/(?:index|default|home)\.(?:html?|php|aspx?|jsp)$", re.IGNORECASE)
"""Index file names that mean the folder itself (``/index.html`` is ``/``)."""


def canonical(url: str) -> str:
    """Reduce a URL to the form used to tell whether two links are the same page.

    Scheme, ``www.``, fragments, tracking parameters, trailing slashes and
    index files (``/index.html``) are ignored, so ``http://www.a.org/`` and
    ``https://a.org/index.html?utm_source=x`` are the same page.

    Args:
        url: Any absolute URL.

    Returns:
        ``host/path?query`` in lower-case host form.
    """
    bare = normalize(url).split("://", 1)[-1]
    bare = bare[4:] if bare.startswith("www.") else bare
    path, sep, query = bare.partition("?")
    path = INDEX_FILES.sub("", path).rstrip("/")
    return path + (sep + query if query else "")


REDIRECT_KEYS = (
    "q",
    "u",
    "url",
    "target",
    "dest",
    "destination",
    "murl",
    "ued",
    "urllink",
    "redirect",
    "redirect_url",
    "goto",
    "out",
    "to",
    "link",
)
"""Query keys that redirect and affiliate services (YouTube, Google, Skimlinks, Sovrn, Rakuten,
ShareASale, Awin and others) use for the real destination."""


CONTENT_QUERY_KEYS = frozenset({"id", "p", "page_id", "product_id", "item", "v", "event", "post"})
"""Query keys that pick a page's content, so the query is kept when comparing pages."""


def crawl_key(url: str) -> str:
    """Key used to avoid opening the "same" page twice while crawling one site.

    Query strings that only sort, filter or paginate a page
    (``/collections/gifts?sort=price``) are ignored; queries that pick the
    content (``/?p=123``, ``item.php?id=4``) are kept.

    Args:
        url: Absolute URL.

    Returns:
        A canonical key.
    """
    key = canonical(url)
    path, _, query = key.partition("?")
    if not query:
        return key
    keys = {part.split("=", 1)[0].lower() for part in query.split("&")}
    if "/" not in path or re.search(r"\.(php|aspx?|cgi|jsp)$", path) or keys & CONTENT_QUERY_KEYS:
        return key
    return path


def unwrap_redirect(href: str) -> str:
    """Undo redirect and affiliate wrappers (YouTube, Google, Skimlinks and others).

    Args:
        href: A link as found on a page.

    Returns:
        The wrapped destination, or ``href`` unchanged.
    """
    try:
        query = parse_qs(urlparse(href).query)
    except ValueError:
        return href
    for key in REDIRECT_KEYS:
        values = query.get(key)
        if values and values[0].startswith(("http://", "https://")):
            return unquote(values[0])
    return href


def absolute(base: str, href: str) -> str | None:
    """Resolve a link against a page address and keep only web links.

    Args:
        base: Address of the page the link was on.
        href: Link as written.

    Returns:
        An absolute http(s) URL, or None for mailto:, javascript: and similar.
    """
    try:
        full = urljoin(base, href.strip())
    except ValueError:
        return None
    return full if full.startswith(("http://", "https://")) else None


def is_web_url(url: str) -> bool:
    """Check that a string is an http(s) URL with a host.

    Args:
        url: Candidate string.

    Returns:
        True for a usable web address.
    """
    return url.startswith(("http://", "https://")) and bool(host_of(url))


LOCALE_SEGMENT = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$", re.IGNORECASE)
"""A language path segment (``/en/``, ``/fr-ca/``)."""


def owner_segments(url: str) -> list[str]:
    """Return the path segments that name the owner or item on a shared host.

    Locale prefixes (``/en/``, ``/en-US/``) are skipped. The first container
    segment (``c``, ``shop``, ``dp``, ``r``, ``addon`` ...) within the next
    three segments is kept with the name after it, so
    ``patreon.com/c/ana/posts`` gives ``["c", "ana"]`` and
    ``amazon.com/Some-Title/dp/B0ABC`` gives ``["dp", "B0ABC"]``. An ``id``
    query parameter wins over the path
    (``play.google.com/store/apps/details?id=org.app``). Without a container
    the first segment is the owner (``x.com/ana/status/1``).

    Args:
        url: A URL on a multi-tenant host.

    Returns:
        Zero, one or two segments.
    """
    query_id = parse_qs(urlparse(url).query).get("id")
    if query_id:
        return ["id", query_id[0]]
    segments = path_segments(url)
    while len(segments) > 1 and LOCALE_SEGMENT.match(segments[0]):
        segments = segments[1:]
    if not segments:
        return []
    for index, segment in enumerate(segments[:3]):
        if segment.lower() not in OWNER_CONTAINER_SEGMENTS:
            continue
        if index + 1 < len(segments):
            return [segment, segments[index + 1]]
    return segments[:1]


def site_key(url: str) -> str:
    """Return the key that groups bookmarks belonging to the same owner.

    Multi-tenant hosts (exact host, not their subdomains) are keyed by the
    owner part of the path, ignoring a container segment (``patreon.com/c/ana`` and ``patreon.com/ana`` are
    both ``patreon.com/ana``). Every other host is keyed by itself.

    Args:
        url: A bookmark URL.

    Returns:
        The site key, lower-case.
    """
    host = host_of(url)
    if host not in MULTI_TENANT_HOSTS:
        return host
    owner = owner_segments(url)
    return f"{host}/{owner[-1].lower()}" if owner else host


def site_root(url: str) -> str:
    """Return the page that best represents a site's owner.

    Args:
        url: A bookmark URL.

    Returns:
        The origin for ordinary sites, or origin plus the owner path for
        multi-tenant hosts.
    """
    if host_of(url) in MULTI_TENANT_HOSTS:
        owner = owner_segments(url)
        if owner:
            return f"{origin_of(url)}/{'/'.join(owner)}"
    return origin_of(url) + "/"


ARCHIVE_PREFIX = re.compile(r"^https?://web\.archive\.org/web/[^/]+/(?P<url>https?://.+)$", re.IGNORECASE)
"""A Wayback Machine copy of another address."""
AMP_CACHE = re.compile(
    r"^https?://(?P<sub>[^/]+)\.cdn\.ampproject\.org(?:/[a-z]+(?:/s)?/(?P<rest>[^?#]+))?", re.IGNORECASE
)
"""A Google AMP cache copy of another address."""
GOOGLE_AMP = re.compile(r"^https?://(?:www\.)?google\.[a-z.]+/amp/(?:s/)?(?P<rest>.+)$", re.IGNORECASE)
"""A google.com/amp copy of another address."""


def unwrap_archive(url: str) -> str:
    """Return the original address of a Wayback Machine snapshot or AMP cache copy.

    Args:
        url: Any URL.

    Returns:
        ``https://site.org/page`` for
        ``https://web.archive.org/web/2020/https://site.org/page``;
        other URLs unchanged.
    """
    match = ARCHIVE_PREFIX.match(url or "")
    if match:
        return match.group("url")
    match = GOOGLE_AMP.match(url or "")
    if match:
        return "https://" + match.group("rest")
    match = AMP_CACHE.match(url or "")
    if match:
        if match.group("rest"):
            return "https://" + match.group("rest")
        host = match.group("sub").replace("--", "\0").replace("-", ".").replace("\0", "-")
        return f"https://{host}/"
    return url


_PSL = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)
"""Public Suffix List lookup using tldextract's bundled copy, never the network."""


def registrable_domain(host: str) -> str:
    """Return the registrable domain of a host, from the Public Suffix List.

    The list (bundled with tldextract, so nothing is downloaded) knows
    country suffixes such as ``co.uk`` and shared hosts such as
    ``github.io``. Hosts in ``shared_suffixes`` (rules/hosts.toml), such as
    ``substack.com``, also keep one more label, so ``ana.substack.com``
    stays whole. IP addresses are returned unchanged.

    Args:
        host: Lower-case host.

    Returns:
        The domain that identifies one owner.
    """
    if re.fullmatch(r"[\d.]+|\[[0-9a-f:]+\]", host):
        return host
    labels = host.split(".")
    for size in (3, 2):
        suffix = ".".join(labels[-size:])
        if len(labels) > size and suffix in SHARED_SUFFIXES:
            return ".".join(labels[-(size + 1) :])
    parts = _PSL(host)
    if parts.suffix and parts.domain:
        return f"{parts.domain}.{parts.suffix}"
    return ".".join(labels[-2:])


def same_site(host_a: str, host_b: str) -> bool:
    """Check whether two hosts belong to the same owner.

    ``join.wildones.org`` and ``hgcny.wildones.org`` match;
    ``ana.substack.com`` and ``bo.substack.com`` do not.

    Args:
        host_a: Lower-case host.
        host_b: Lower-case host.

    Returns:
        True when both hosts share a registrable domain.
    """
    if not host_a or not host_b:
        return False
    return host_a == host_b or registrable_domain(host_a) == registrable_domain(host_b)


GENERIC_NAME_TOKENS = frozenset(
    {
        "shop",
        "store",
        "online",
        "media",
        "world",
        "group",
        "studio",
        "books",
        "music",
        "design",
        "digital",
        "global",
        "network",
        "official",
        "home",
    }
)
"""Words too common to show that two sites have the same owner ("shop", "store", "official")."""


def brand_token(host: str) -> str:
    """Return the name a site is known by: the main label of its domain.

    Args:
        host: Lower-case host.

    Returns:
        ``remnote`` for ``www.remnote.com``, ``fluidkitchen`` for
        ``fluidkitchen.carrd.co``; empty when too short or too generic.
    """
    domain = registrable_domain(host)
    label = domain.split(".")[0]
    return label if len(label) >= 5 and label not in GENERIC_NAME_TOKENS and not label.isdigit() else ""


def same_owner(host_a: str, host_b: str) -> bool:
    """Check whether a host belongs to the same owner, including stores on other platforms.

    Besides subdomains (``same_site``), a host whose name contains the site's
    name as a separate word counts: ``remnote.myspreadshop.com`` for
    ``remnote.com``, ``fluidkitchen-shop.carrd.co`` for ``fluidkitchen.carrd.co``.

    Args:
        host_a: A linked host.
        host_b: The site's host.

    Returns:
        True when both belong to one owner.
    """
    if same_site(host_a, host_b):
        return True
    token = brand_token(host_b)
    if not token or not host_a:
        return False
    words = set(re.split(r"[.-]", host_a))
    return token in words or any(w.startswith(token) and w[len(token) :].isdigit() for w in words)


def is_wikipedia_article(url: str) -> bool:
    """Check whether a URL is a Wikipedia article.

    Args:
        url: Any URL.

    Returns:
        True for ``*.wikipedia.org/wiki/Title`` pages other than special pages.
    """
    if not host_matches(host_of(url), (WIKIPEDIA_SUFFIX,)):
        return False
    segments = path_segments(url)
    return len(segments) >= 2 and segments[0] == "wiki" and ":" not in unquote(segments[1])


def is_shortener(url: str) -> bool:
    """Check whether a URL is on a link-shortener host.

    Args:
        url: Any URL.

    Returns:
        True for bit.ly-style links.
    """
    return host_of(url) in SHORTENER_HOSTS


YOUTUBE_RESERVED = frozenset(
    {
        "watch",
        "playlist",
        "results",
        "feed",
        "shorts",
        "embed",
        "live",
        "channel",
        "c",
        "user",
        "redirect",
        "about",
        "premium",
        "gaming",
        "music",
        "kids",
        "t",
        "account",
        "hashtag",
        "post",
        "v",
        "attribution_link",
        "signin",
        "logout",
        "upload",
        "trending",
        "subscription_manager",
        "playlists",
        "howyoutubeworks",
        "creators",
        "ads",
        "jobs",
        "new",
        "s",
        "yt",
        "ytc",
    }
)
"""First path segments of YouTube pages that are not channels."""


def youtube_channel_url(url: str) -> str | None:
    """Return the channel URL for a YouTube channel link.

    Args:
        url: Any URL.

    Returns:
        ``https://www.youtube.com/@handle`` style URL for channel links,
        or None for videos, playlists and other pages.
    """
    if host_of(url) not in YOUTUBE_HOSTS:
        return None
    segments = path_segments(url)
    if not segments:
        return None
    if segments[0].startswith("@"):
        return f"https://www.youtube.com/{segments[0]}"
    if segments[0] in {"channel", "c", "user"} and len(segments) > 1:
        return f"https://www.youtube.com/{segments[0]}/{segments[1]}"
    if segments[0].lower() not in YOUTUBE_RESERVED and host_of(url) != "youtu.be":
        return f"https://www.youtube.com/{segments[0]}"  # legacy custom URL (/name)
    return None


def is_youtube_video(url: str) -> bool:
    """Check whether a URL points at a single YouTube video.

    Args:
        url: Any URL.

    Returns:
        True for watch, shorts, live, embed, playlist and youtu.be links:
        pages whose channel has to be read from the page itself.
    """
    host = host_of(url)
    if host == "youtu.be":
        return True
    if host not in YOUTUBE_HOSTS:
        return False
    segments = path_segments(url)
    return bool(segments) and segments[0] in {"watch", "shorts", "live", "playlist", "embed", "v"}


def github_owner(url: str) -> str | None:
    """Return the owner name from a GitHub URL.

    Args:
        url: Any URL.

    Returns:
        The user or organization name, or None.
    """
    if host_of(url) != "github.com":
        return None
    segments = path_segments(url)
    reserved = {"sponsors", "orgs", "topics", "explore", "marketplace", "settings", "about"}
    if not segments or segments[0] in reserved:
        return None
    return segments[0]


def github_repo(url: str) -> str | None:
    """Return ``owner/repo`` from a GitHub URL.

    Args:
        url: Any URL.

    Returns:
        ``owner/repo``, or None when the URL is not a repository.
    """
    owner = github_owner(url)
    segments = path_segments(url)
    if owner and len(segments) >= 2:
        return f"{owner}/{segments[1]}"
    return None


def no_crawl_rule(url: str) -> NoCrawlRule | None:
    """Return the terms-of-use rule that forbids crawling a URL, if any.

    Args:
        url: Any URL.

    Returns:
        The matching rule, or None when the URL may be crawled.
    """
    host = host_of(url)
    for rule in NO_CRAWL_RULES:
        if host_matches(host, rule.hosts):
            return rule
    return None
