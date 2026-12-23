"""The image carries the Chromium the Slides render check needs (#2205): Playwright's
headless shell, installed by the playwright version uv.lock pins, so the venv's
playwright drives the browser it was built for."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO / "docker/images/Dockerfile"


def _locked(lock: Path, name: str) -> str:
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    return next(p["version"] for p in packages if p["name"] == name)


def test_the_image_installs_the_locked_playwright_browser() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    pinned = re.search(r"^ARG PLAYWRIGHT_VERSION=(\S+)$", text, re.MULTILINE)
    assert pinned, "docker/images/Dockerfile pins no PLAYWRIGHT_VERSION"
    assert pinned.group(1) == _locked(REPO / "uv.lock", "playwright")
    assert pinned.group(1) == _locked(REPO / "libs/naas-abi/uv.lock", "playwright")
    assert "playwright install --with-deps --only-shell chromium" in text
    assert "ENV PLAYWRIGHT_BROWSERS_PATH=" in text


def test_playwright_is_a_runtime_dependency_of_naas_abi() -> None:
    project = tomllib.loads((REPO / "libs/naas-abi/pyproject.toml").read_text())
    assert any(d.startswith("playwright") for d in project["project"]["dependencies"])
