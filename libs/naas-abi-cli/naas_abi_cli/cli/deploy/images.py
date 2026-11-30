"""The images the deployed stacks run, and the release of the web image.

Third-party images are pinned by version and digest in
``templates/images/docker-compose.yml``, which Dependabot updates; the stack
templates take them from there when they render. Nexus's web image is this
project's own: its tag is the ``naas-abi`` release installed with the CLI, the
version the release workflow publishes it under.
"""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import click
import yaml

IMAGES_FILE = (
    Path(__file__).resolve().parent / "templates" / "images" / "docker-compose.yml"
)
# Tags that move to another release over time: never a pin.
MOVING_TAGS = frozenset({"latest", "stable"})


def stack_images() -> dict[str, str]:
    """{name: image@digest} of every third-party image the templates use."""
    services = yaml.safe_load(IMAGES_FILE.read_text(encoding="utf-8"))["services"]
    return {name: service["image"] for name, service in services.items()}


# PEP 440 pre-release letters, and the names semantic-release gives them in
# a git tag (`naas-abi-v2.0.0-rc.1`).
_PRERELEASE_NAMES = {"a": "alpha", "b": "beta", "rc": "rc"}
_PEP440 = re.compile(
    r"^(?P<release>\d+(?:\.\d+)*)"
    r"(?:(?P<pre>a|b|rc)(?P<pre_n>\d+))?"
    r"(?:\.dev(?P<dev>\d+))?$"
)


def release_tag(installed: str) -> str:
    """The version of a git tag (``naas-abi-v<version>``) from the package's
    PEP 440 version: ``1.0.6.dev1`` is the release ``1.0.6-dev.1``.

    The release workflow tags the web image with the git tag's version
    (``build_nexus_web_container.yml``), and semantic-release writes a
    pre-release as ``-<token>.<n>``; the package metadata normalizes it.
    """
    found = _PEP440.match(installed)
    if found is None:
        return installed
    tag = found["release"]
    if found["pre"]:
        tag += f"-{_PRERELEASE_NAMES[found['pre']]}.{found['pre_n']}"
    if found["dev"]:
        tag += f"-dev.{found['dev']}"
    return tag


def nexus_web_tag() -> str:
    """The web image's tag: the ``naas-abi`` release next to this CLI, as the
    release workflow publishes it. Read when a deploy needs it."""
    try:
        installed = version("naas-abi")
    except PackageNotFoundError:
        raise click.ClickException(
            "naas-abi is not installed: the CLI cannot tell which Nexus web "
            "release to run. Reinstall naas-abi-cli, or set NEXUS_WEB_TAG in .env."
        ) from None
    return release_tag(installed)


def pinned_web_tag(current: str | None) -> str:
    """The tag to keep: ``current`` unless it is empty or moves."""
    if current is None or not current.strip() or current.strip() in MOVING_TAGS:
        return nexus_web_tag()
    return current
