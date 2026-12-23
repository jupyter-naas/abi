"""Chromium for the Nexus Slides render check (#2201) in the images the CLI's templates
build and in `abi dev up`: the headless shell of the project's locked playwright, the
user ``chromium`` and naas-abi's ``slides-chromium`` (one copy), as in the
repository's root API image, .deploy/docker/images/Dockerfile
(tests/unit/test_slides_chromium_image.py)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import click
import pytest
import yaml

import naas_abi_cli
from naas_abi_cli.cli import slides_chromium
from naas_abi_cli.cli.deploy.local import setup_local_deploy

CLI = Path(naas_abi_cli.__file__).parent / "cli"
PROJECT_DOCKERFILE = CLI / "new/templates/project/Dockerfile"
LOCAL_DOCKERFILE = CLI / "deploy/templates/local/docker/images/Dockerfile"
LOCAL_X86_DOCKERFILE = (
    CLI / "deploy/templates/local/docker/images/Dockerfile.linux.x86_64"
)
# The images whose API runs as root, and so starts Chromium through slides-chromium.
ROOT_IMAGES = (PROJECT_DOCKERFILE, LOCAL_DOCKERFILE)


def _naas_abi() -> Path:
    spec = importlib.util.find_spec("naas_abi")
    assert spec and spec.submodule_search_locations
    return Path(next(iter(spec.submodule_search_locations)))


def _browser_source() -> str:
    """naas_abi.apps.nexus.slides.browser, read (importing naas_abi loads Nexus)."""
    return (_naas_abi() / "apps/nexus/slides/browser.py").read_text(encoding="utf-8")


def _constant(name: str) -> str:
    found = re.search(rf'^{name} = "([^"]+)"$', _browser_source(), re.MULTILINE)
    assert found, name
    return found.group(1)


# -- the images ------------------------------------------------------------------


@pytest.mark.parametrize(
    "dockerfile", [PROJECT_DOCKERFILE, LOCAL_DOCKERFILE, LOCAL_X86_DOCKERFILE]
)
def test_every_api_image_installs_playwrights_headless_shell(dockerfile: Path) -> None:
    text = dockerfile.read_text(encoding="utf-8")
    assert "ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright" in text
    assert "playwright install --with-deps --only-shell chromium" in text
    assert text.index("ENV PLAYWRIGHT_BROWSERS_PATH") < text.index("playwright install")


def test_the_project_image_installs_the_browser_of_its_locked_playwright() -> None:
    """`abi new project`'s image (Dokploy's too) runs the venv's playwright, the
    version uv.lock pins, once the venv is synced."""
    text = PROJECT_DOCKERFILE.read_text(encoding="utf-8")
    assert "uv run --no-dev playwright install --with-deps" in text
    assert text.index("RUN uv sync --no-dev") < text.index("playwright install")
    x86 = LOCAL_X86_DOCKERFILE.read_text(encoding="utf-8")
    assert "/app/.venv/bin/playwright install" in x86
    assert x86.index("COPY --from=builder --chown=abi:abi /app/.venv") < x86.index(
        "playwright install"
    )


def _lock_reader(dockerfile: Path) -> str:
    found = re.search(r"python -c '([^']+)' (\S+uv\.lock)", dockerfile.read_text())
    assert found, "the image reads no playwright version from uv.lock"
    return found.group(1)


def test_the_local_image_pins_the_playwright_of_the_projects_lock(
    tmp_path: Path,
) -> None:
    """`abi deploy local`'s image is built before the venv is synced (the project
    is mounted): it reads the version from the project's uv.lock."""
    text = LOCAL_DOCKERFILE.read_text(encoding="utf-8")
    assert "RUN --mount=type=bind,source=uv.lock,target=/tmp/uv.lock" in text
    assert 'pip install --no-cache-dir "playwright==${version}"' in text
    code = _lock_reader(LOCAL_DOCKERFILE)

    lock = tmp_path / "uv.lock"
    lock.write_text(
        'version = 1\n\n[[package]]\nname = "playwrightish"\nversion = "9.9.9"\n\n'
        '[[package]]\nname = "playwright"\nversion = "1.66.0"\n',
        encoding="utf-8",
    )
    read = subprocess.run(
        [sys.executable, "-c", code, str(lock)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert read.returncode == 0, read.stderr
    assert read.stdout.strip() == "1.66.0"

    lock.write_text('version = 1\n\n[[package]]\nname = "x"\nversion = "1"\n')
    read = subprocess.run(
        [sys.executable, "-c", code, str(lock)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert read.stdout.strip() == ""  # and the image says what to upgrade
    assert "uv.lock pins no playwright" in text


@pytest.mark.parametrize("dockerfile", ROOT_IMAGES)
def test_a_root_api_image_runs_chromium_as_its_own_user(dockerfile: Path) -> None:
    """The user, the script at browser.AS_USER and the linked shell, as in
    docker/images/Dockerfile."""
    text = dockerfile.read_text(encoding="utf-8")
    user = _constant("BROWSER_USER")
    as_user = _constant("AS_USER")
    useradd = re.search(r"useradd ([^&]*)", text)
    assert useradd, f"{dockerfile.name} creates no user for Chromium"
    flags = [flag for flag in useradd.group(1).split() if flag != "\\"]
    assert flags[-1] == user
    assert {"--system", "--no-create-home", "--user-group"} <= set(flags)
    assert flags[flags.index("--shell") + 1] == "/usr/sbin/nologin"
    assert 'ln -s "$shell" /usr/local/bin/chrome-headless-shell' in text
    assert text.index("playwright install") < text.index("useradd")
    assert as_user in text
    assert re.search(rf"(install -m 0755 \S+|chmod 0755) {re.escape(as_user)}", text)


def _run_shell_lookup(dockerfile: Path, root: Path) -> subprocess.CompletedProcess:
    """The image's headless shell lookup, run on ``root`` instead of /ms-playwright."""
    text = dockerfile.read_text(encoding="utf-8")
    start = text.index('shell="$(find /ms-playwright')
    lookup = text[start : text.index("    fi \\\n", start) + len("    fi \\\n")]
    script = "true \\\n    && " + lookup.replace("/ms-playwright", str(root))
    script += '    && printf "%s" "$shell"\n'
    return subprocess.run(
        ["sh", "-c", script], check=False, capture_output=True, text=True
    )


@pytest.mark.parametrize("dockerfile", ROOT_IMAGES)
@pytest.mark.parametrize(
    "relative",
    [
        # Chrome for Testing builds.
        "chromium_headless_shell-1259/chrome-headless-shell-linux64/chrome-headless-shell",
        # Older Playwright builds for arm64: a project's lock allows playwright>=1.49.
        "chromium_headless_shell-1148/chrome-linux/headless_shell",
    ],
)
def test_a_root_image_finds_the_headless_shell_under_either_name(
    dockerfile: Path, relative: str, tmp_path: Path
) -> None:
    shell = tmp_path / relative
    shell.parent.mkdir(parents=True)
    shell.write_text("#!/bin/sh\n")
    shell.chmod(0o755)
    found = _run_shell_lookup(dockerfile, tmp_path)
    assert found.returncode == 0, found.stderr
    assert found.stdout == str(shell)


@pytest.mark.parametrize("dockerfile", ROOT_IMAGES)
def test_a_root_image_fails_loudly_without_one_headless_shell(
    dockerfile: Path, tmp_path: Path
) -> None:
    found = _run_shell_lookup(dockerfile, tmp_path)
    assert found.returncode != 0
    assert "expected one headless shell" in found.stderr and "none" in found.stderr

    for name in ("a/chrome-headless-shell", "b/headless_shell"):
        (tmp_path / name).parent.mkdir()
        (tmp_path / name).write_text("#!/bin/sh\n")
        (tmp_path / name).chmod(0o755)
    found = _run_shell_lookup(dockerfile, tmp_path)
    assert found.returncode != 0
    assert "expected one headless shell" in found.stderr


def test_the_project_image_installs_slides_chromium_from_its_naas_abi() -> None:
    text = PROJECT_DOCKERFILE.read_text(encoding="utf-8")
    assert f"/{slides_chromium.SCRIPT_IN_PACKAGE}" in text
    assert 'find_spec("naas_abi").submodule_search_locations[0]' in text


def test_the_local_image_copies_the_script_abi_deploy_local_ships(
    tmp_path: Path,
) -> None:
    text = LOCAL_DOCKERFILE.read_text(encoding="utf-8")
    assert f"COPY .deploy/docker/images/slides-chromium {_constant('AS_USER')}" in text
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    shipped = tmp_path / ".deploy/docker/images/slides-chromium"
    assert shipped.read_bytes() == slides_chromium.packaged_script().read_bytes()
    assert os.access(shipped, os.X_OK)


def test_the_script_is_naas_abis_one_copy() -> None:
    script = slides_chromium.packaged_script()
    assert script == _naas_abi() / "apps/nexus/slides/slides-chromium"
    assert script.read_text(encoding="utf-8").startswith("#!/bin/sh\n")
    # No copy of it in the CLI's templates: they take naas-abi's.
    copies = [path for path in CLI.rglob("slides-chromium") if path.is_file()]
    assert copies == []


def test_install_script_copies_it_executable(tmp_path: Path) -> None:
    target = slides_chromium.install_script(tmp_path)
    assert target == tmp_path / "slides-chromium"
    assert target.read_bytes() == slides_chromium.packaged_script().read_bytes()
    assert target.stat().st_mode & 0o777 == 0o755


def test_without_naas_abi_the_copy_says_what_is_missing(monkeypatch) -> None:
    monkeypatch.setattr(slides_chromium.importlib.util, "find_spec", lambda _: None)
    with pytest.raises(click.ClickException, match="naas-abi is not installed"):
        slides_chromium.packaged_script()


# -- the seccomp profile (#2281) ---------------------------------------------------


def test_the_seccomp_profile_is_naas_abis_one_copy() -> None:
    profile = slides_chromium.packaged_profile()
    assert profile == _naas_abi() / "apps/nexus/slides/chromium-seccomp.json"
    assert json.loads(profile.read_text(encoding="utf-8"))["defaultAction"]
    copies = [path for path in CLI.rglob("*seccomp*.json") if path.is_file()]
    assert copies == []


def test_install_profile_copies_it(tmp_path: Path) -> None:
    target = slides_chromium.install_profile(tmp_path)
    assert target == tmp_path / slides_chromium.PROFILE_NAME
    assert target.read_bytes() == slides_chromium.packaged_profile().read_bytes()


def test_abi_deploy_local_runs_the_api_with_the_profile(tmp_path: Path) -> None:
    """The project's compose points at the copy `abi deploy local` ships in
    .deploy/docker, read from the compose file's folder, the project's root."""
    setup_local_deploy(str(tmp_path), base_domain="localhost")
    shipped = tmp_path / slides_chromium.PROFILE_IN_DEPLOY
    assert shipped.read_bytes() == slides_chromium.packaged_profile().read_bytes()
    compose = yaml.safe_load((tmp_path / "docker-compose.yml").read_text("utf-8"))
    options = compose["services"]["abi"]["security_opt"]
    assert options == [f"seccomp=./{slides_chromium.PROFILE_IN_DEPLOY}"]


# -- abi dev up ------------------------------------------------------------------


def test_the_cli_looks_for_the_browsers_the_render_check_looks_for() -> None:
    assert _constant("CHROMIUM_ENV") == slides_chromium.CHROMIUM_ENV
    candidates = re.search(
        r"^_CANDIDATES = \(([^)]*)\)$", _browser_source(), re.MULTILINE
    )
    assert candidates
    assert tuple(re.findall(r'"([^"]+)"', candidates.group(1))) == (
        slides_chromium.CANDIDATES
    )


def test_system_chromium(tmp_path: Path) -> None:
    assert slides_chromium.system_chromium({"SLIDES_CHROMIUM": "/opt/chrome"}) == (
        "/opt/chrome"
    )
    assert slides_chromium.system_chromium({"PATH": str(tmp_path)}) is None
    chromium = tmp_path / "chromium"
    chromium.write_text("#!/bin/sh\n")
    chromium.chmod(0o755)
    assert slides_chromium.system_chromium({"PATH": str(tmp_path)}) == str(chromium)


DRY_RUN = """\
Chrome Headless Shell 160.0.8195.19 (playwright chromium-headless-shell v1259)
  Install location:    {shell}
  Download url:        https://cdn.playwright.dev/builds/cft/160/linux64/chrome-headless-shell-linux64.zip

FFmpeg (playwright ffmpeg v1013)
  Install location:    /home/me/.cache/ms-playwright/ffmpeg-1013
  Download url:        https://cdn.playwright.dev/ffmpeg-linux.zip
"""


def test_shell_location_reads_the_dry_run() -> None:
    text = DRY_RUN.format(shell="/cache/ms-playwright/chromium_headless_shell-1259")
    assert slides_chromium.shell_location(text) == Path(
        "/cache/ms-playwright/chromium_headless_shell-1259"
    )
    assert slides_chromium.shell_location("FFmpeg\n  Install location: /x\n") is None


@pytest.fixture
def machine(monkeypatch, tmp_path: Path):
    """``machine(chromium=, playwright=, shell=, install=)``: what `abi dev up`
    finds; returns the commands it ran."""
    ran: list[list[str]] = []

    def configure(
        *,
        chromium: str | None = None,
        playwright: bool = True,
        shell: bool = False,
        install: int = 0,
    ):
        location = tmp_path / "chromium_headless_shell-1259"
        if shell:
            location.mkdir(exist_ok=True)
        monkeypatch.setattr(slides_chromium, "system_chromium", lambda: chromium)

        def run(command, cwd=None, **_):
            ran.append(list(command))
            assert cwd == tmp_path
            if "--dry-run" in command:
                return SimpleNamespace(
                    returncode=0 if playwright else 1,
                    stdout=DRY_RUN.format(shell=location) if playwright else "",
                )
            return SimpleNamespace(returncode=install)

        monkeypatch.setattr(slides_chromium.subprocess, "run", run)
        return ran

    return configure


def test_dev_up_installs_the_headless_shell_once_when_there_is_no_chromium(
    machine, tmp_path: Path, capsys
) -> None:
    ran = machine()
    slides_chromium.ensure_for_dev(tmp_path)
    assert ran[-1] == [*slides_chromium.INSTALL, *slides_chromium.SHELL]
    assert ran[-1] == slides_chromium.INSTALL_COMMAND.split()
    assert "installing Playwright's headless shell" in capsys.readouterr().out

    # Installed: nothing more to do.
    ran = machine(shell=True)
    ran.clear()
    slides_chromium.ensure_for_dev(tmp_path)
    assert len(ran) == 1 and "--dry-run" in ran[0]


def test_dev_up_leaves_a_machine_with_chromium_or_a_project_without_slides(
    machine, tmp_path: Path
) -> None:
    ran = machine(chromium="/usr/bin/google-chrome")
    slides_chromium.ensure_for_dev(tmp_path)
    assert ran == []

    ran = machine(playwright=False)
    slides_chromium.ensure_for_dev(tmp_path)
    assert len(ran) == 1 and "--dry-run" in ran[0]


def test_dev_up_stops_with_the_command_when_the_install_fails(
    machine, tmp_path: Path
) -> None:
    machine(install=1)
    with pytest.raises(click.ClickException) as failed:
        slides_chromium.ensure_for_dev(tmp_path)
    message = failed.value.message
    assert f"`{slides_chromium.INSTALL_COMMAND}`" in message
    assert "--with-deps" in message and "503" in message
