"""Chromium for the Nexus Slides render check (#2201), wherever the CLI runs or builds
the Nexus API.

The render check is blocking: without a Chromium, every Slides create and save
answers 503. So:

- the images the CLI's templates build (`abi new project`'s ``Dockerfile``, which
  Dokploy builds too, and `abi deploy local`'s ``.deploy/docker/images/Dockerfile*``)
  install Playwright's headless shell with the project's locked playwright, create
  the system user ``chromium`` and install ``slides-chromium``, the script a root
  API starts the browser through (``naas_abi.apps.nexus.slides.browser``);
- ``slides-chromium`` has one copy, in the naas-abi package
  (``naas_abi/apps/nexus/slides/slides-chromium``): the project's image installs it
  from its own venv, and `abi deploy local` copies the CLI's into ``.deploy``
  (``install_script``), since that image is built before the project's venv exists;
- the API's container runs with ``chromium-seccomp.json`` (#2281), Docker's default
  seccomp profile plus the user namespaces Chromium's sandbox needs: one copy too, in
  the naas-abi package, which `abi deploy local` and `abi deploy dokploy` copy to
  ``.deploy/docker/`` (``PROFILE_IN_DEPLOY``) for their compose files'
  ``security_opt``;
- `abi dev up` installs the headless shell once when the machine has no Chrome or
  Chromium (``ensure_for_dev``), or fails with the command to run.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import click

# Where the script is in the naas-abi package, and its name in the images.
SCRIPT_IN_PACKAGE = Path("apps/nexus/slides/slides-chromium")
SCRIPT_NAME = "slides-chromium"
# The API container's seccomp profile in the naas-abi package, and where a
# deployment's compose file reads it, from the project's root.
PROFILE_IN_PACKAGE = Path("apps/nexus/slides/chromium-seccomp.json")
PROFILE_NAME = PROFILE_IN_PACKAGE.name
PROFILE_IN_DEPLOY = f".deploy/docker/{PROFILE_NAME}"
# What naas_abi.apps.nexus.slides.browser.chromium_executable looks for before
# Playwright's own browser (its CHROMIUM_ENV and _CANDIDATES; the tests keep them
# equal).
CHROMIUM_ENV = "SLIDES_CHROMIUM"
CANDIDATES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
# Playwright's headless shell, by the project's own playwright: the build it drives.
INSTALL = ("uv", "run", "python", "-m", "playwright", "install")
SHELL = ("--only-shell", "chromium")
INSTALL_COMMAND = " ".join((*INSTALL, *SHELL))

NO_PACKAGE = (
    "naas-abi is not installed next to the abi CLI, so its slides-chromium and"
    " seccomp profile cannot be copied into the deployment: install naas-abi-cli"
    " with its dependencies."
)
INSTALL_FAILED = (
    "Installing the Chromium the Nexus Slides render check needs failed (exit"
    " {code}). Without it every Slides create and save answers 503. Run"
    " `{command}` in {root} (add --with-deps to install its system libraries), or"
    " point {env} at a Chrome or Chromium, then run `abi dev up` again."
)


def _packaged(relative: Path) -> Path:
    """A file of the installed naas-abi, found without importing it."""
    spec = importlib.util.find_spec("naas_abi")
    locations = list(spec.submodule_search_locations or []) if spec else []
    for location in locations:
        found = Path(location) / relative
        if found.is_file():
            return found
    raise click.ClickException(NO_PACKAGE)


def packaged_script() -> Path:
    """``slides-chromium`` of the installed naas-abi."""
    return _packaged(SCRIPT_IN_PACKAGE)


def packaged_profile() -> Path:
    """``chromium-seccomp.json`` of the installed naas-abi."""
    return _packaged(PROFILE_IN_PACKAGE)


def install_script(images_dir: Path) -> Path:
    """Copy ``slides-chromium`` into ``images_dir`` (an image's build files),
    executable: the image installs it at /usr/local/bin."""
    target = images_dir / SCRIPT_NAME
    shutil.copyfile(packaged_script(), target)
    target.chmod(0o755)
    return target


def install_profile(docker_dir: Path) -> Path:
    """Copy the API container's seccomp profile into ``docker_dir`` (a deployment's
    ``.deploy/docker``), where its compose file's ``security_opt`` reads it."""
    target = docker_dir / PROFILE_NAME
    shutil.copyfile(packaged_profile(), target)
    return target


def system_chromium(env: dict[str, str] | None = None) -> str | None:
    """The Chrome or Chromium the render check would use before Playwright's own:
    ``SLIDES_CHROMIUM``, else the first of ``CANDIDATES`` on ``PATH``."""
    env = dict(os.environ) if env is None else env
    configured = env.get(CHROMIUM_ENV, "").strip()
    if configured:
        return configured
    path = env.get("PATH")
    for name in CANDIDATES:
        found = shutil.which(name, path=path)
        if found:
            return found
    return None


def shell_location(dry_run: str) -> Path | None:
    """The headless shell's install location in the output of `playwright install
    --dry-run --only-shell chromium`."""
    blocks = re.split(r"\n\s*\n", dry_run)
    for block in blocks:
        if "headless" not in block.lower():
            continue
        found = re.search(r"Install location:\s*(\S.*)", block)
        if found:
            return Path(found.group(1).strip())
    return None


def ensure_for_dev(project_root: Path) -> None:
    """Make sure the API `abi dev up` starts has a Chromium to render with.

    Nothing to do with a Chrome or Chromium on the machine, or with Playwright's
    headless shell installed for the project's playwright. A project without
    playwright (no naas-abi) has no Slides: nothing to do either. Otherwise the
    shell is installed, once, and a failure stops `abi dev up` with the command."""
    if system_chromium() is not None:
        return
    dry_run = subprocess.run(
        [*INSTALL, "--dry-run", *SHELL],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if dry_run.returncode != 0:
        return
    location = shell_location(dry_run.stdout)
    if location is not None and location.is_dir():
        return
    click.echo(
        "api: no Chrome or Chromium for the Slides render check: installing"
        f" Playwright's headless shell (`{INSTALL_COMMAND}`, once)..."
    )
    result = subprocess.run([*INSTALL, *SHELL], cwd=project_root, check=False)
    if result.returncode != 0:
        raise click.ClickException(
            INSTALL_FAILED.format(
                code=result.returncode,
                command=INSTALL_COMMAND,
                root=project_root,
                env=CHROMIUM_ENV,
            )
        )
    click.echo("api: headless shell installed.")
