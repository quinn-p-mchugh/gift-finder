"""Keep the crawler off the user's own network.

A crawled page is written by someone else. Without a guard, a link on it
to ``http://192.168.1.1/`` or ``http://localhost:8080/``, or a redirect to
one, would make the user's browser send a request to their router or to a
program on their computer. Only hosts the user saved themselves may be on
a local network.

Two places are guarded:

- everything the browser asks for: ``browser.py`` pauses each request,
  redirects included, through the Chrome DevTools Protocol and asks
  ``is_blocked`` (pages and frames, with a DNS lookup) or
  ``is_local_quick`` (pictures, scripts and the rest). Playwright's own
  routes cannot do this: they never see a redirect;
- downloads without the browser (robots.txt, sitemaps, short links), whose
  redirects are followed one hop at a time (``get_safely``).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlparse

if TYPE_CHECKING:
    from playwright.async_api import APIRequestContext, APIResponse

MAX_HOPS = 10
"""Most redirects followed for one address."""
BLOCKED_ERROR = "Local network address, not opened (only saved links may be local)"
"""The error a refused address gets; ``browser.PERMANENT_ERRORS`` stops retries on it."""
LOCAL_NAMES = ("localhost", ".localhost", ".local", ".internal", ".home.arpa", ".lan")
"""Host names that always mean the local network."""

ALLOWED_HOSTS: set[str] = set()
"""Hosts of the user's own saved links, which may be local (an intranet bookmark)."""
ALLOW_ALL_LOCAL = False
"""Turn the guard off. Only the end-to-end tests do, because their sites run on 127.0.0.x."""
_resolved: dict[str, bool] = {}
"""Whether each host name looked up so far resolved to a local address."""


def allow_hosts(hosts: Iterable[str]) -> None:
    """Let the user's own saved hosts be local.

    Args:
        hosts: Lower-case hosts of the saved links.
    """
    ALLOWED_HOSTS.update(h.lower() for h in hosts if h)


def _literal_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Read a host written as an IP address, including forms browsers accept (``2130706433``).

    Args:
        host: A host.

    Returns:
        The address, or None for a name.
    """
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        if not host or not all(c in "0123456789abcdefx." for c in host):
            return None
        try:
            address = ipaddress.IPv4Address(socket.inet_aton(host))  # "0x7f.1" is 127.0.0.1 too
        except OSError:
            return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _is_local_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Check whether an address is on a private, loopback or other non-public network.

    Args:
        address: An IP address.

    Returns:
        True when it is not a public internet address.
    """
    return not address.is_global


def _host(url: str) -> str:
    """Return a URL's lower-case host, without ``www.`` stripping.

    Args:
        url: Any URL.

    Returns:
        The host, or an empty string.
    """
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def _allowed(host: str) -> bool:
    """Check whether a host may be local anyway.

    Args:
        host: A lower-case host.

    Returns:
        True for a saved host, or when the guard is off.
    """
    return ALLOW_ALL_LOCAL or host in ALLOWED_HOSTS or host.removeprefix("www.") in ALLOWED_HOSTS


def is_local_quick(url: str) -> bool:
    """Check, without a DNS lookup, whether a URL names a local address the user did not save.

    Args:
        url: Any URL.

    Returns:
        True for a local IP address or local name that is not allowed.
    """
    host = _host(url)
    if not host or _allowed(host):
        return False
    address = _literal_ip(host)
    if address is not None:
        return _is_local_ip(address)
    return host == "localhost" or host.endswith(LOCAL_NAMES)


def _resolves_local(host: str) -> bool:
    """Look a host name up and check whether any of its addresses is local.

    Args:
        host: A host name.

    Returns:
        True when one of its addresses is local; False when it is public or cannot be looked up
        (the browser then fails on its own).
    """
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return False
    return any(_is_local_ip(ipaddress.ip_address(str(info[4][0]).split("%")[0])) for info in infos)


async def is_blocked(url: str) -> bool:
    """Check whether a URL leads to a local address the user did not save, looking its name up.

    Args:
        url: Any URL.

    Returns:
        True when it must not be opened.
    """
    if is_local_quick(url):
        return True
    host = _host(url)
    if not host or _allowed(host) or _literal_ip(host) is not None:
        return False
    if host not in _resolved:
        _resolved[host] = await asyncio.to_thread(_resolves_local, host)
    return _resolved[host]


async def get_safely(request: APIRequestContext, method: str, url: str, timeout_s: int) -> APIResponse | None:
    """Make a request without the browser, following redirects only to addresses that are not local.

    Args:
        request: Playwright ``APIRequestContext``.
        method: ``get`` or ``head``.
        url: Address to request.
        timeout_s: Seconds allowed per hop.

    Returns:
        The last response (its ``url`` is the last hop), or None when an
        address on the way is local.
    """
    for _ in range(MAX_HOPS + 1):
        if await is_blocked(url):
            return None
        response = await getattr(request, method)(url, timeout=timeout_s * 1000, max_redirects=0)
        location = response.headers.get("location")
        if not (300 <= response.status < 400 and location):
            return response
        url = urljoin(url, location)
    return response
