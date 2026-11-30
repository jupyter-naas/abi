"""The container scan fails on what it finds (#915, Hn5).

`make trivy-container-scan` scans the release image and fails on a HIGH or
CRITICAL vulnerability, except those `.trivyignore` lists, each with its
reason. The recipe runs here with stand-ins for `docker` and `trivy` on PATH.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    shutil.which("make") is None, reason="runs the Makefile recipe"
)


def _stub(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _scan(tmp_path: Path, trivy_status: int) -> tuple[int, list[str], bool]:
    """Run the recipe (not its `build` prerequisite): exit status, trivy's
    arguments, and whether the saved image is left behind."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    log = tmp_path / "trivy.args"
    _stub(
        bin_dir / "docker",
        # `docker save abi:latest -o abi.tar`
        'while [ $# -gt 0 ]; do [ "$1" = -o ] && : > "$2"; shift; done\n',
    )
    _stub(
        bin_dir / "trivy",
        f'for a in "$@"; do echo "$a"; done > "{log}"\nexit {trivy_status}\n',
    )
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            "-f",
            str(REPO / "Makefile"),
            "-o",
            "build",
            "trivy-container-scan",
        ],
        cwd=work,
        check=False,
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )
    arguments = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result.returncode, arguments, (work / "abi.tar").exists()


def test_the_scan_fails_on_a_high_or_critical_finding(tmp_path: Path) -> None:
    status, arguments, left = _scan(tmp_path, trivy_status=1)
    assert status != 0
    joined = " ".join(arguments)
    assert "--exit-code 1" in joined
    assert "--severity HIGH,CRITICAL" in joined
    assert "--ignorefile .trivyignore" in joined
    assert not left


def test_a_clean_scan_passes(tmp_path: Path) -> None:
    status, arguments, left = _scan(tmp_path, trivy_status=0)
    assert status == 0
    assert arguments
    assert not left


def test_every_ignored_vulnerability_has_its_reason() -> None:
    lines = (REPO / ".trivyignore").read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if not line.strip() or line.startswith("#"):
            continue
        assert re.fullmatch(r"(CVE-\d{4}-\d+|GHSA-[\w-]+)", line.strip()), line
        assert index and lines[index - 1].startswith("#"), (
            f"{line}: give the reason on the line before it"
        )
