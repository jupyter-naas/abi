"""Both images that run the Nexus API install LibreOffice from the same block (#2288):
`.deploy/docker/images/Dockerfile` (`abi stack start`) and the published
`docker/images/Dockerfile.linux.x86_64`. Why: docs/adr/20261223_nexus_slides_exports.md."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOT_IMAGE = REPO / ".deploy/docker/images/Dockerfile"
ABI_IMAGE = REPO / "docker/images/Dockerfile.linux.x86_64"

BLOCK_START = "# LibreOffice (headless)"
BLOCK_END = "rm -rf /var/lib/apt/lists/* /var/cache/apt/*\n"


def _block(dockerfile: Path) -> str:
    text = dockerfile.read_text(encoding="utf-8")
    assert text.count(BLOCK_START) == 1, f"{dockerfile} has not one LibreOffice block"
    begin = text.index(BLOCK_START)
    return text[begin : text.index(BLOCK_END, begin) + len(BLOCK_END)]


def test_both_api_images_install_libreoffice_from_the_same_block() -> None:
    assert _block(ROOT_IMAGE) == _block(ABI_IMAGE)


def test_the_block_installs_the_suites_and_the_gates_faces() -> None:
    block = _block(ROOT_IMAGE)
    install = block[block.index("apt-get install -y --no-install-recommends") :]
    packages = re.findall(r"^\s+([a-z0-9][a-z0-9.+-]+) \\$", install, re.MULTILINE)
    assert set(packages) == {
        "libreoffice-core",
        "libreoffice-writer",
        "libreoffice-calc",
        "libreoffice-impress",
        "fonts-dejavu",
        "fonts-liberation",
    }
