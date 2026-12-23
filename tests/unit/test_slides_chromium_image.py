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


# The one copy, shipped with naas-abi: this image, `abi new project`'s and `abi deploy
# local`'s install it (libs/naas-abi-cli/naas_abi_cli/cli/slides_chromium_test.py).
WRAPPER = REPO / "libs/naas-abi/naas_abi/apps/nexus/slides/slides-chromium"


def test_the_image_runs_chromium_as_its_own_user_through_slides_chromium() -> None:
    """The API runs as root, its browser does not (#2201): the image makes a system
    user with no home and no login, installs the script Playwright starts in the
    browser's place, and links the headless shell where the script runs it."""
    from naas_abi.apps.nexus.slides import browser

    text = DOCKERFILE.read_text(encoding="utf-8")
    useradd = re.search(r"useradd ([^&]*)", text)
    assert useradd, "docker/images/Dockerfile creates no user for Chromium"
    flags = [flag for flag in useradd.group(1).split() if flag != "\\"]
    assert flags[-1] == browser.BROWSER_USER
    assert {"--system", "--no-create-home", "--user-group"} <= set(flags)
    assert flags[flags.index("--shell") + 1] == "/usr/sbin/nologin"
    assert f"COPY {WRAPPER.relative_to(REPO)} {browser.AS_USER}" in text
    assert f"chmod 0755 {browser.AS_USER}" in text
    assert 'ln -s "$shell" /usr/local/bin/chrome-headless-shell' in text
    # Installed after the headless shell it links.
    assert text.index("playwright install") < text.index("useradd")


def test_slides_chromium_drops_to_that_user_and_runs_the_linked_shell() -> None:
    from naas_abi.apps.nexus.slides import browser

    assert browser.AS_USER_SOURCE == WRAPPER
    script = WRAPPER.read_text(encoding="utf-8")
    assert WRAPPER.stat().st_mode & 0o111, "slides-chromium is not executable in git"
    assert f'user="${{SLIDES_CHROMIUM_USER:-{browser.BROWSER_USER}}}"' in script
    assert (
        f'target="${{{browser.TARGET_ENV}:-/usr/local/bin/chrome-headless-shell}}"'
        in script
    )
    # setpriv execs in place (Playwright's pipes stay), never with no_new_privs
    # forced by us, and refuses a uid of 0.
    assert "exec setpriv --reuid=" in script and "--clear-groups" in script
    assert '[ "$uid" != 0 ]' in script
    assert script.startswith("#!/bin/sh\n") and "set -eu" in script
    # The profile it gives away is resolved, right in the resolved temporary folder.
    assert "realpath -e" in script and "chown -R -P" in script
