"""The repository's images that run the Nexus API carry LibreOffice (#2288): the Files
office previews (`services/files/office_conversion.py`) and the Slides PPTX parity gate
(`services/slides/exports.py`, docs/adr/20261223_nexus_slides_exports.md, D5) run
``soffice``, and answer "unavailable" without it.

Both images install it from the same block, line for line:

- `.deploy/docker/images/Dockerfile` (`abi stack start`, the API as root);
- `docker/images/Dockerfile.linux.x86_64` (`make build`, the published
  ghcr.io/jupyter-naas/abi/abi, the API as ``abi``), as root before it goes to ``abi``.
  ``soffice`` needs no home of its own there: each conversion gets a profile, a home and
  a temporary folder in its job's folder."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOT_IMAGE = REPO / ".deploy/docker/images/Dockerfile"
ABI_IMAGE = REPO / "docker/images/Dockerfile.linux.x86_64"
API_IMAGES = (ROOT_IMAGE, ABI_IMAGE)

BLOCK_START = "# LibreOffice (headless)"
BLOCK_END = "rm -rf /var/lib/apt/lists/* /var/cache/apt/*\n"


def _name(dockerfile: Path) -> str:
    return str(dockerfile.relative_to(REPO))


def _block(dockerfile: Path) -> str:
    text = dockerfile.read_text(encoding="utf-8")
    assert text.count(BLOCK_START) == 1, f"{dockerfile} has not one LibreOffice block"
    begin = text.index(BLOCK_START)
    return text[begin : text.index(BLOCK_END, begin) + len(BLOCK_END)]


def _packages(block: str) -> list[str]:
    install = block[block.index("apt-get install") :]
    return re.findall(r"^\s+([a-z0-9][a-z0-9.+-]+) \\$", install, re.MULTILINE)


def test_both_api_images_install_libreoffice_from_the_same_block() -> None:
    assert _block(ROOT_IMAGE) == _block(ABI_IMAGE)


@pytest.mark.parametrize("dockerfile", API_IMAGES, ids=_name)
def test_the_block_installs_the_suites_and_the_gates_faces(dockerfile: Path) -> None:
    """Writer, Calc and Impress for the previews (docx, xlsx, pptx), Impress for the
    gate, and the faces the gate measures the PPTX against: Liberation (metric-compatible
    with Arial and Times New Roman, the themes' stacks) and DejaVu."""
    block = _block(dockerfile)
    assert block.startswith(BLOCK_START)
    assert "apt-get install -y --no-install-recommends" in block
    assert set(_packages(block)) == {
        "libreoffice-core",
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "fonts-dejavu",
        "fonts-liberation",
    }
    # No package that only one image needs slips in.
    for other in ("ca-certificates", "libgl1", "libglib2.0-0"):
        assert other not in block


@pytest.mark.parametrize("dockerfile", API_IMAGES, ids=_name)
def test_the_block_installs_in_the_image_that_runs_the_api(dockerfile: Path) -> None:
    """In the last stage, as root: the published image builds in two stages and its
    final one goes to ``abi`` after the system packages."""
    text = "\n" + dockerfile.read_text(encoding="utf-8")
    final_stage = text[text.rindex("\nFROM ") :]
    before = final_stage[: final_stage.index(BLOCK_START)]
    users = re.findall(r"^USER (\S+)$", before, re.MULTILINE)
    assert not users or users[-1] == "root"


def test_the_published_image_still_runs_the_api_as_abi() -> None:
    text = ABI_IMAGE.read_text(encoding="utf-8")
    assert re.findall(r"^USER (\S+)$", text, re.MULTILINE)[-1] == "abi"
