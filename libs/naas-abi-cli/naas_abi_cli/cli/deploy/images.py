"""The images the deployed stacks run, and the release of the web image.

Third-party images are pinned by version and digest in
``templates/images/docker-compose.yml``, which Dependabot updates; the stack
templates take them from there when they render. Nexus's web image is this
project's own: its tag is the ``naas-abi`` release installed with the CLI, the
version the release workflow publishes it under.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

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


def nexus_web_tag() -> str:
    """The web image's tag: the ``naas-abi`` release next to this CLI."""
    try:
        return version("naas-abi")
    except PackageNotFoundError:  # pragma: no cover - a dependency of the CLI
        raise RuntimeError(
            "naas-abi is not installed: the CLI cannot tell which Nexus web "
            "release to run. Reinstall naas-abi-cli."
        ) from None


def pinned_web_tag(current: str | None) -> str:
    """The tag to keep: ``current`` unless it is empty or moves."""
    if current is None or not current.strip() or current.strip() in MOVING_TAGS:
        return nexus_web_tag()
    return current
