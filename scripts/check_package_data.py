#!/usr/bin/env python3
"""Package data guard: a published wheel holds every file its code reads at runtime.

A data file left out of ``[tool.setuptools.package-data]`` is present in a checkout,
so every test passes, and missing from the wheel, so the package installed from PyPI
fails (#2201: ``render_check.js``, read at import, crashed the Nexus API). For the
folders listed in ``CHECKED``, every file git tracks must be in the wheel, but the
docs and the tests (``SKIPPED_NAMES``, ``SKIPPED_PARTS``, ``*_test.py``).

``scripts/check_package_size.sh`` runs it on every wheel it builds (the
``package-size`` job of ``.github/workflows/pull_request.yml``). Alone:

    uv build --wheel --project libs/naas-abi --out-dir /tmp/wheel
    scripts/check_package_data.py /tmp/wheel/naas_abi-*.whl

Exits 1 and names the files a wheel lacks. Standard library only.
"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]

# Wheel name (distribution, normalized) -> (project folder, folders whose tracked
# files its code reads from the installed package).
CHECKED: dict[str, tuple[str, tuple[str, ...]]] = {
    "naas_abi": (
        "libs/naas-abi",
        (
            "naas_abi/apps/nexus/slides",
            "naas_abi/apps/nexus/apps/api/app/services/slides",
            "naas_abi/agents/slides",
        ),
    ),
}
# Docs for whoever works in the folder, and the tests with their fixtures: never
# read by the installed package.
SKIPPED_NAMES = frozenset({"AGENTS.md", "README.md", "conftest.py"})
SKIPPED_PARTS = frozenset({"tests", "__pycache__"})


def shipped(relative: str) -> bool:
    """Whether a tracked file (relative to the project) must be in the wheel."""
    path = PurePosixPath(relative)
    if path.name in SKIPPED_NAMES or SKIPPED_PARTS & set(path.parts):
        return False
    return not (path.name.endswith("_test.py") or path.name.startswith("test_"))


def missing(tracked: Iterable[str], in_wheel: Iterable[str]) -> list[str]:
    """The tracked files (relative to the project) that must ship and are not in
    the wheel's file list."""
    names = set(in_wheel)
    return sorted(f for f in tracked if shipped(f) and f not in names)


def tracked_files(project: str, folders: Iterable[str]) -> list[str]:
    """The files git tracks under ``folders`` of ``project``, relative to it."""
    root = REPO / project
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", *folders],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\n")
    return [line for line in listed if line]


def check(wheel: Path) -> list[str]:
    """The files ``wheel`` lacks, empty when it holds them all or is not checked."""
    distribution = wheel.name.split("-", 1)[0]
    if distribution not in CHECKED:
        return []
    project, folders = CHECKED[distribution]
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    return missing(tracked_files(project, folders), names)


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check_package_data.py WHEEL...", file=sys.stderr)
        return 2
    failed = False
    for argument in argv:
        wheel = Path(argument)
        absent = check(wheel)
        if absent:
            failed = True
            print(
                f"{wheel.name} lacks {len(absent)} file(s) its code reads: add them"
                " to [tool.setuptools.package-data] in its pyproject.toml",
                file=sys.stderr,
            )
            for name in absent:
                print(f"  {name}", file=sys.stderr)
        elif wheel.name.split("-", 1)[0] in CHECKED:
            print(f"{wheel.name}: every data file is in the wheel.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
