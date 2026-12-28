"""The repository's images that run the Nexus API carry the Chromium the Slides render
check needs (#2205, #2201): Playwright's headless shell, installed by the playwright
version uv.lock pins, so the venv's playwright drives the browser it was built for.

- `.deploy/docker/images/Dockerfile`, which the root docker-compose.yml builds for
  `abi stack start`, runs the API as root: Chromium runs as the user ``chromium``,
  through naas-abi's ``slides-chromium``.
- `docker/images/Dockerfile.linux.x86_64` (`make build`, `build_abi_container.yml`,
  the published ghcr.io/jupyter-naas/abi/abi) runs it as ``abi``.

They follow the CLI's templates line for line (one recipe, one version pin, one
wrapper; libs/naas-abi-cli/naas_abi_cli/cli/slides_chromium_test.py)."""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOT_IMAGE = REPO / ".deploy/docker/images/Dockerfile"
ABI_IMAGE = REPO / "docker/images/Dockerfile.linux.x86_64"
API_IMAGES = (ROOT_IMAGE, ABI_IMAGE)
TEMPLATES = REPO / "libs/naas-abi-cli/naas_abi_cli/cli"
LOCAL_TEMPLATE = TEMPLATES / "deploy/templates/local/docker/images/Dockerfile"
X86_TEMPLATE = TEMPLATES / "deploy/templates/local/docker/images/Dockerfile.linux.x86_64"
PROJECT_TEMPLATE = TEMPLATES / "new/templates/project/Dockerfile"
# The one copy, shipped with naas-abi: this image, `abi new project`'s and `abi deploy
# local`'s install it.
WRAPPER = REPO / "libs/naas-abi/naas_abi/apps/nexus/slides/slides-chromium"


def _locked(lock: Path, name: str) -> str:
    packages = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    return next(p["version"] for p in packages if p["name"] == name)


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin : text.index(end, begin) + len(end)]


@pytest.mark.parametrize("dockerfile", API_IMAGES, ids=lambda p: p.name)
def test_every_api_image_installs_playwrights_headless_shell(dockerfile: Path) -> None:
    text = dockerfile.read_text(encoding="utf-8")
    assert "ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright" in text
    assert "playwright install --with-deps --only-shell chromium" in text
    assert text.index("ENV PLAYWRIGHT_BROWSERS_PATH") < text.index("playwright install")


def test_the_root_image_installs_the_playwright_uv_lock_pins() -> None:
    """Built before the mounted repository's venv is synced, it reads the version
    from uv.lock, as `abi deploy local`'s image does: no second pin to keep equal."""
    text = ROOT_IMAGE.read_text(encoding="utf-8")
    assert "ARG PLAYWRIGHT_VERSION" not in text
    install = _between(text, "ENV PLAYWRIGHT_BROWSERS_PATH", "rm -rf /var/lib/apt/lists/*")
    template = LOCAL_TEMPLATE.read_text(encoding="utf-8")
    assert install == _between(
        template, "ENV PLAYWRIGHT_BROWSERS_PATH", "rm -rf /var/lib/apt/lists/*"
    )
    assert "RUN --mount=type=bind,source=uv.lock,target=/tmp/uv.lock" in install

    reader = re.search(r"python -c '([^']+)' (\S+uv\.lock)", install)
    assert reader, "the image reads no playwright version from uv.lock"
    read = subprocess.run(
        [sys.executable, "-c", reader.group(1), str(REPO / "uv.lock")],
        check=True,
        capture_output=True,
        text=True,
    )
    assert read.stdout.strip() == _locked(REPO / "uv.lock", "playwright")


def test_the_abi_image_installs_the_browser_of_its_venvs_playwright() -> None:
    """The published image syncs the repository's uv.lock in its builder: its venv's
    playwright installs the shell, as root, once the venv is copied in, then the
    image goes back to abi. The same lines as the CLI's x86_64 template."""
    text = ABI_IMAGE.read_text(encoding="utf-8")
    block = _between(text, "# Headless Chromium", "USER abi\n")
    assert block == _between(
        X86_TEMPLATE.read_text(encoding="utf-8"), "# Headless Chromium", "USER abi\n"
    )
    assert "RUN /app/.venv/bin/playwright install" in block
    assert block.index("USER root") < block.index("playwright install")
    assert text.index("COPY --from=builder --chown=abi:abi /app/.venv") < text.index(
        "playwright install"
    )
    # The API runs as abi: no user to drop to, no wrapper.
    assert "slides-chromium" not in text
    assert re.findall(r"^USER (\S+)$", text, re.MULTILINE)[-1] == "abi"


def test_playwright_is_a_runtime_dependency_of_naas_abi() -> None:
    project = tomllib.loads((REPO / "libs/naas-abi/pyproject.toml").read_text())
    assert any(d.startswith("playwright") for d in project["project"]["dependencies"])


def test_the_root_image_runs_chromium_as_its_own_user_through_slides_chromium() -> None:
    """The API runs as root, its browser does not (#2201): the image makes a system
    user with no home and no login, installs the script Playwright starts in the
    browser's place, and links the headless shell where the script runs it."""
    from naas_abi.apps.nexus.slides import browser

    text = ROOT_IMAGE.read_text(encoding="utf-8")
    useradd = re.search(r"useradd ([^&]*)", text)
    assert useradd, f"{ROOT_IMAGE} creates no user for Chromium"
    flags = [flag for flag in useradd.group(1).split() if flag != "\\"]
    assert flags[-1] == browser.BROWSER_USER
    assert {"--system", "--no-create-home", "--user-group"} <= set(flags)
    assert flags[flags.index("--shell") + 1] == "/usr/sbin/nologin"
    assert f"COPY {WRAPPER.relative_to(REPO)} {browser.AS_USER}" in text
    assert f"chmod 0755 {browser.AS_USER}" in text
    assert 'ln -s "$shell" /usr/local/bin/chrome-headless-shell' in text
    # Installed after the headless shell it links.
    assert text.index("playwright install") < text.index("useradd")


def test_the_repository_builds_the_api_from_these_two_images() -> None:
    """docker/images/Dockerfile and .deploy/docker/images/Dockerfile.linux.x86_64, which
    nothing built, are gone: the compose file and `make build` name the two images
    above."""
    assert not (REPO / "docker/images/Dockerfile").exists()
    assert not (REPO / ".deploy/docker/images/Dockerfile.linux.x86_64").exists()
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    assert "dockerfile: ./.deploy/docker/images/Dockerfile\n" in compose
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "-f docker/images/Dockerfile.linux.x86_64" in makefile


# -- the headless shell's name ----------------------------------------------------

LOOKUP_START = 'shell="$(find /ms-playwright'
LOOKUP_END = "    fi \\\n"


def _lookup(dockerfile: Path) -> str:
    return _between(dockerfile.read_text(encoding="utf-8"), LOOKUP_START, LOOKUP_END)


def test_every_root_image_looks_the_shell_up_the_same_way() -> None:
    assert _lookup(ROOT_IMAGE) == _lookup(LOCAL_TEMPLATE) == _lookup(PROJECT_TEMPLATE)


def _run_lookup(root: Path) -> subprocess.CompletedProcess[str]:
    """The image's lookup, run on ``root`` instead of /ms-playwright."""
    script = "true \\\n    && " + _lookup(ROOT_IMAGE).replace("/ms-playwright", str(root))
    script += '    && printf "%s" "$shell"\n'
    return subprocess.run(
        ["sh", "-c", script], check=False, capture_output=True, text=True
    )


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize(
    "relative",
    [
        # Chrome for Testing builds (x64, and arm64 in recent Playwright).
        "chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell",
        # Older Playwright builds for arm64, which a project's lock may still pin.
        "chromium_headless_shell-1148/chrome-linux/headless_shell",
    ],
)
def test_the_lookup_finds_either_name(tmp_path: Path, relative: str) -> None:
    shell = _executable(tmp_path / relative)
    (tmp_path / "ffmpeg-1013").mkdir()
    found = _run_lookup(tmp_path)
    assert found.returncode == 0, found.stderr
    assert found.stdout == str(shell)


def test_the_lookup_fails_loudly_without_a_shell(tmp_path: Path) -> None:
    # Not executable: not a browser.
    (tmp_path / "chromium_headless_shell-1259").mkdir()
    (tmp_path / "chromium_headless_shell-1259/chrome-headless-shell").write_text("")
    found = _run_lookup(tmp_path)
    assert found.returncode != 0
    assert "expected one headless shell" in found.stderr
    assert "found: none" in found.stderr


def test_the_lookup_fails_loudly_with_two_shells(tmp_path: Path) -> None:
    _executable(tmp_path / "a/chrome-headless-shell")
    _executable(tmp_path / "b/chrome-linux/headless_shell")
    found = _run_lookup(tmp_path)
    assert found.returncode != 0
    assert "expected one headless shell" in found.stderr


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
