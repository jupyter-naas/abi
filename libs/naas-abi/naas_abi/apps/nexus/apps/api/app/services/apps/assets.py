"""Which files of a module app are browser files.

``/app-html/`` and ``/app-module/`` serve these and nothing else, and importing
an app into a project copies these alone (#904 C7): an app folder also holds
server code and configuration (``*.py``, ``*.yaml``, ``*.toml``) that no
browser is meant to read.
"""

from __future__ import annotations

from pathlib import PurePosixPath

BROWSER_ASSET_SUFFIXES = frozenset(
    {
        ".css",
        ".gif",
        ".html",
        ".ico",
        ".jpeg",
        ".jpg",
        ".js",
        ".json",
        ".mjs",
        ".png",
        ".svg",
        ".webp",
        ".woff",
        ".woff2",
    }
)


def is_browser_asset(path: str) -> bool:
    """Whether the app file at ``path`` (relative to the app's folder) is one."""
    return PurePosixPath(path).suffix.lower() in BROWSER_ASSET_SUFFIXES
