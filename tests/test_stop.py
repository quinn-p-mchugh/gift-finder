"""Ctrl+C stops a real crawl cleanly: reports written, no driver errors."""

import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright")
pytestmark = pytest.mark.skipif(sys.platform.startswith("win"), reason="sends SIGINT")


class SlowHandler(BaseHTTPRequestHandler):
    """Serve every page after a delay, so a crawl is in progress when stopped."""

    def do_GET(self):  # noqa: N802 - name required by BaseHTTPRequestHandler
        """Answer slowly with a small page."""
        time.sleep(1.5)
        body = b"<html><body>Become a member today.</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        """Keep test output quiet."""


def test_ctrl_c_finishes_cleanly(tmp_path: Path):
    """One Ctrl+C: sites in progress finish, reports are written, exit is clean."""
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    urls = [f"http://127.0.0.{i}:{port}/" for i in range(20, 40)]
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "gift_finder",
            *urls,
            "--out",
            str(tmp_path),
            "--delay",
            "0",
            "--no-probe",
            "--no-sitemap",
            "--max-pages",
            "1",
            "--offline-rates",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    time.sleep(8)
    proc.send_signal(signal.SIGINT)
    output, _ = proc.communicate(timeout=120)
    httpd.shutdown()
    assert proc.returncode == 0, output
    assert "Stopping: finishing the sites in progress" in output
    assert "Traceback" not in output and "Future exception" not in output, output
    assert (tmp_path / "gift_finds.db").exists()
    done = (tmp_path / "results.jsonl").read_text().count("\n")
    assert 0 < done < len(urls)
