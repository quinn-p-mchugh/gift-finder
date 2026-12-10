r"""Optional JSON settings file for adding platforms, phrases and site rules.

Example::

    {
      "platforms": [{"match": "example-tips.com", "name": "Example Tips",
                     "kind": "tip", "giftable": false}],
      "phrases": [{"pattern": "\\\\bgift (a|an) adoption\\\\b", "kind": "gift",
                   "label": "Gift adoption", "links_only": false}],
      "skip_hosts": ["intranet.example.org"],
      "no_crawl": [{"hosts": ["example-social.com"], "owner": "Example Social",
                    "terms_url": "https://example-social.com/terms"}]
    }

Kinds: gift, membership, digital, course, event, shop, book, tip, donation,
sponsor, crowdfund, newsletter, service. Entries take the same fields as
the built-in rule files in ``gift_finder/rules/``.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import NO_CRAWL_RULES, PHRASE_RULES, PLATFORMS, no_crawl_from, phrase_from, platform_from

ALLOWED_KEYS = {"platforms", "phrases", "skip_hosts", "no_crawl"}
"""Top-level keys a settings file may have."""


def load_user_config(path: Path) -> frozenset[str]:
    """Read a settings file and add its rules to the built-in ones.

    Platforms and phrases added here are checked before the built-in ones.

    Args:
        path: JSON settings file.

    Returns:
        Extra hosts to skip.

    Raises:
        ValueError: When the file is malformed.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) - ALLOWED_KEYS:
        raise ValueError(f"Settings file keys must be among {sorted(ALLOWED_KEYS)}")
    PLATFORMS[:0] = [platform_from(item) for item in data.get("platforms", [])]
    PHRASE_RULES[:0] = [phrase_from(item) for item in data.get("phrases", [])]
    NO_CRAWL_RULES.extend(no_crawl_from(item) for item in data.get("no_crawl", []))
    return frozenset(h.lower() for h in data.get("skip_hosts", []))
