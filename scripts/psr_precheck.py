#!/usr/bin/env python3
"""Detect pending python-semantic-release majors before the Release workflow runs."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

PACKAGES: tuple[str, ...] = (
    "naas-abi-proto",
    "naas-abi-sdk",
    "naas-abi-idp",
    "naas-abi-core",
    "naas-abi-marketplace",
    "naas-abi",
    "naas-abi-cli",
)

_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)")


def _parse(version: str) -> tuple[int, int, int] | None:
    match = _SEMVER.match(version.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _psr(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["semantic-release", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )


def planned_major_bumps(branch: str) -> list[dict[str, str]]:
    majors: list[dict[str, str]] = []
    for name in PACKAGES:
        pkg_dir = REPO / "libs" / name
        last = _psr("version", "--print-last-released", cwd=pkg_dir)
        current = (last.stdout or "").strip() or "0.0.0"
        nxt = _psr(
            "version",
            "--print",
            "--no-commit",
            "--no-tag",
            "--no-push",
            "--no-vcs-release",
            "--no-changelog",
            "--skip-build",
            cwd=pkg_dir,
        )
        planned = (nxt.stdout or "").strip()
        if not planned or planned == current:
            continue
        cur_t = _parse(current)
        new_t = _parse(planned)
        if not cur_t or not new_t:
            continue
        if new_t[0] > cur_t[0]:
            majors.append(
                {
                    "package": name,
                    "current": current,
                    "planned": planned,
                    "branch": branch,
                }
            )
    return majors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--branch",
        default="main",
        help="Release branch name (must match [tool.semantic_release.branches])",
    )
    parser.add_argument(
        "--github-output",
        type=Path,
        help="Append majors= and major_packages= for Actions",
    )
    args = parser.parse_args()

    majors = planned_major_bumps(args.branch)
    if args.github_output:
        majors_csv = ",".join(m["package"] for m in majors)
        args.github_output.parent.mkdir(parents=True, exist_ok=True)
        with args.github_output.open("a", encoding="utf-8") as out:
            out.write(f"majors={majors_csv}\n")
            out.write(f"major_count={len(majors)}\n")
    print(json.dumps(majors, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())