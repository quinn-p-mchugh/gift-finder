"""The crawler never opens a local address the user did not save, even through a redirect.

Real Chromium against two local servers: 127.0.0.20 stands for a saved
site, 127.0.0.21 for a router or program on the user's network. The
attacks are the ones a crawled page could make: link to the local address,
redirect to it (in one hop or two), or embed it as a picture or frame.
"""

import asyncio
import threading
from collections import Counter
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

from gift_finder import netguard
from gift_finder.browser import fetch_raw, head_once, load_with_retries, resolve_redirect
from gift_finder.config import CrawlSettings

SAVED, LOCAL = "127.0.0.20", "127.0.0.21"
"""The saved site's address and the local address nothing may reach."""


class _Server(BaseHTTPRequestHandler):
    """Serves the saved site's pages and counts every request to the local one."""

    hits: ClassVar[Counter[str]] = Counter()
    """Requests received, by host and path."""
    ports: ClassVar[dict[str, int]] = {}
    """Each address's port, filled in when the servers start."""

    def do_GET(self) -> None:  # noqa: N802 (the name http.server calls)
        """Answer a page, a redirect, or the local address's secret."""
        host = self.headers["Host"].split(":")[0]
        self.hits[f"{host}{self.path}"] += 1
        local = f"http://{LOCAL}:{self.ports[LOCAL]}"
        saved = f"http://{SAVED}:{self.ports[SAVED]}"
        redirects = {"/to-local": f"{local}/secret", "/two-hops": f"{saved}/to-local", "/to-saved": f"{saved}/ok"}
        if self.path in redirects:
            self.send_response(302)
            self.send_header("Location", redirects[self.path])
            self.end_headers()
            return
        body = f'<h1>ok</h1><img src="{local}/img"><iframe src="{local}/frame"></iframe>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    do_HEAD = do_GET  # noqa: N815 (the name http.server calls)

    def log_message(self, *args: object) -> None:
        """Keep the test output quiet.

        Args:
            *args: Ignored.
        """


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    """Start both servers, with only the saved site allowed to be local.

    Args:
        monkeypatch: Restores the guard's state afterwards.

    Yields:
        The two base addresses.
    """
    monkeypatch.setattr(netguard, "ALLOWED_HOSTS", {SAVED})
    monkeypatch.setattr(netguard, "_resolved", {})
    running = []
    for host in (SAVED, LOCAL):
        server = ThreadingHTTPServer((host, 0), _Server)
        _Server.ports[host] = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        running.append(server)
    _Server.hits.clear()
    yield {name: f"http://{name}:{_Server.ports[name]}" for name in (SAVED, LOCAL)}
    for server in running:
        server.shutdown()


def _local_hits() -> int:
    """Count the requests that reached the local address.

    Returns:
        The number of requests.
    """
    return sum(n for key, n in _Server.hits.items() if key.startswith(LOCAL))


def test_local_addresses_are_never_reached(servers: dict[str, str]):
    """Links, redirects, pictures, frames and raw downloads never reach the local address."""
    from playwright.async_api import async_playwright

    saved, local = servers[SAVED], servers[LOCAL]
    settings = CrawlSettings(retries=0, page_timeout_s=10)

    async def run() -> dict[str, object]:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context()
            pages = {
                path: await load_with_retries(context, f"{saved}{path}", settings)
                for path in ("/", "/to-local", "/two-hops", "/to-saved")
            }
            pages["direct"] = await load_with_retries(context, f"{local}/secret", settings)
            raw = (
                await fetch_raw(context.request, f"{saved}/to-local"),
                await resolve_redirect(context.request, f"{saved}/two-hops"),
                await head_once(context.request, f"{local}/secret"),
            )
            await browser.close()
            return {"pages": pages, "raw": raw}

    result = asyncio.run(run())
    pages = result["pages"]
    assert isinstance(pages, dict)
    assert not pages["/"].error and "ok" in pages["/"].text  # the saved page itself loads
    assert pages["/to-saved"].final_url == f"{saved}/ok"  # redirects within the saved site still work
    for name in ("/to-local", "/two-hops"):
        assert "ERR_BLOCKED_BY_CLIENT" in pages[name].error, name
    assert pages["direct"].error == netguard.BLOCKED_ERROR
    assert result["raw"] == (None, None, None)
    assert _local_hits() == 0, _Server.hits


def test_local_address_forms():
    """Every way of writing a local address is caught; saved hosts and public ones are not."""
    for url in (
        "http://192.168.1.1/",
        "http://10.0.0.5:8080/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://localhost:3000/",
        "http://printer.local/",
        "http://2130706433/",  # 127.0.0.1 written as one number
        "http://0x7f.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
    ):
        assert netguard.is_local_quick(url), url
    assert not netguard.is_local_quick("http://8.8.8.8/")
    assert not netguard.is_local_quick("https://example.org/")
    netguard.allow_hosts(["printer.local"])
    try:
        assert not netguard.is_local_quick("http://printer.local/")  # the user saved it
    finally:
        netguard.ALLOWED_HOSTS.discard("printer.local")
