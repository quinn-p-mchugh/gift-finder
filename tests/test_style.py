"""House style that no linter checks: no em dashes anywhere people read.

Em dashes read as machine-written to many people, and the maintainer does
not use them. Commas, colons, parentheses or a new sentence work instead.
See CONTRIBUTING.md, "Code style".
"""

from conftest import ROOT

CHECKED = (".py", ".md", ".toml", ".js", ".css", ".yml", ".txt", ".cfg")
"""File types checked: code, docs, rules, the report page's script and styles, CI."""
SKIPPED = {".venv", ".git", "build", "dist", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "vendor"}
"""Folders that hold tools, generated files or other projects' code, not the project's own text."""
EM_DASH = chr(0x2014)
"""The character the test looks for (written as an escape so this file passes)."""


def project_files():
    """Every checked text file in the project.

    Returns:
        Paths, sorted.
    """
    return sorted(
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and path.suffix in CHECKED
        and not SKIPPED & set(path.relative_to(ROOT).parts)
        and not path.name.endswith(".egg-info")
    )


def test_no_em_dashes():
    found = [
        f"{path.relative_to(ROOT)}:{number}"
        for path in project_files()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if EM_DASH in line
    ]
    assert not found, "Replace the em dash with a comma, colon, parentheses or a new sentence:\n" + "\n".join(found)


def test_report_page_has_no_em_dashes(tmp_path):
    """The page people browse is built from code; check what it actually shows."""
    from test_integration import _sample_report

    page = _sample_report(tmp_path)["report"].read_text(encoding="utf-8")
    assert EM_DASH not in page


def test_vendored_files_match_their_checksums():
    """static/vendor/README.md records each library's SHA-256; an edit by hand is caught."""
    import hashlib
    import re

    vendor = ROOT / "gift_finder" / "static" / "vendor"
    recorded = dict(re.findall(r"\| `([\w.-]+\.js)` \|.*\| `([0-9a-f]{64})` \|", (vendor / "README.md").read_text()))
    assert set(recorded) == {p.name for p in vendor.glob("*.js")}
    for name, digest in recorded.items():
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == digest, name
