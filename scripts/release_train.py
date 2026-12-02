#!/usr/bin/env python3
"""Release train: read package versions on main and maintain naas-abi-stack pins."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STACK_DIR = REPO / "libs" / "naas-abi-stack"
STACK_PYPROJECT = STACK_DIR / "pyproject.toml"

# Dependency order (matches Release workflow).
STACK_PACKAGES: tuple[str, ...] = (
    "naas-abi-proto",
    "naas-abi-sdk",
    "naas-abi-idp",
    "naas-abi-core",
    "naas-abi-marketplace",
    "naas-abi",
    "naas-abi-cli",
)

# ABI 3.0 baseline (NATS generation, 2026-10-20, #1366).
ABI_3_0_PINS: dict[str, str] = {
    "naas-abi-proto": "0.1.0",
    "naas-abi-sdk": "0.1.0",
    "naas-abi-idp": "0.1.0",
    "naas-abi-core": "3.0.0",
    "naas-abi-marketplace": "3.61.0",
    "naas-abi": "3.0.0",
    "naas-abi-cli": "3.0.0",
}

_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)
_PROJECT_VERSION_RE = re.compile(
    r'(\[project\]\s*\n.*?^version\s*=\s*")([^"]+)(")',
    re.MULTILINE | re.DOTALL,
)
_DEPS_BLOCK_RE = re.compile(
    r"(dependencies\s*=\s*\[)(.*?)(\])",
    re.MULTILINE | re.DOTALL,
)
_INIT_VERSION_RE = re.compile(
    r'^__version__\s*=\s*"([^"]+)"',
    re.MULTILINE,
)


@dataclass(frozen=True)
class StackState:
    product_version: str
    pins: dict[str, str]


def _read_package_version(package: str) -> str:
    pyproject = REPO / "libs" / package / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text())
    return str(data["project"]["version"])


def read_pins() -> dict[str, str]:
    return {name: _read_package_version(name) for name in STACK_PACKAGES}


def read_stack_state() -> StackState:
    text = STACK_PYPROJECT.read_text()
    match = _PROJECT_VERSION_RE.search(text)
    if not match:
        raise SystemExit(f"Could not parse product version in {STACK_PYPROJECT}")
    product_version = match.group(2)
    pins: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('"') or "==" not in line:
            continue
        spec = line.strip('",')
        pkg, _, ver = spec.partition("==")
        pins[pkg] = ver
    return StackState(product_version=product_version, pins=pins)


def _parse_semver(version: str) -> tuple[int, int, int]:
    core = version.split("-", 1)[0]
    parts = core.split(".")
    while len(parts) < 3:
        parts.append("0")
    return int(parts[0]), int(parts[1]), int(parts[2])


def bump_product_version(current: str, kind: str) -> str:
    major, minor, patch = _parse_semver(current)
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    if kind == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"unknown bump kind: {kind}")


def render_dependencies_block(pins: dict[str, str]) -> str:
    lines = [f'    "{pkg}=={pins[pkg]}",' for pkg in STACK_PACKAGES]
    return "dependencies = [\n" + "\n".join(lines) + "\n]"


def write_stack_pyproject(product_version: str, pins: dict[str, str]) -> None:
    text = STACK_PYPROJECT.read_text()
    text = _PROJECT_VERSION_RE.sub(
        rf"\g<1>{product_version}\3",
        text,
        count=1,
    )
    deps = render_dependencies_block(pins)
    text = _DEPS_BLOCK_RE.sub(deps, text, count=1)
    STACK_PYPROJECT.write_text(text)

    init_py = STACK_DIR / "naas_abi_stack" / "__init__.py"
    init_text = init_py.read_text()
    init_py.write_text(
        _INIT_VERSION_RE.sub(f'__version__ = "{product_version}"', init_text, count=1)
    )


def cmd_show(_: argparse.Namespace) -> int:
    pins = read_pins()
    stack = read_stack_state()
    print(json.dumps({"product": stack.product_version, "pins": pins, "file_pins": stack.pins}, indent=2))
    return 0


def cmd_regenerate_pins(args: argparse.Namespace) -> int:
    pins = read_pins()
    stack = read_stack_state()
    product_version = stack.product_version
    if args.bump:
        product_version = bump_product_version(product_version, args.bump)
    write_stack_pyproject(product_version, pins)
    print(f"Updated {STACK_PYPROJECT.relative_to(REPO)} → product {product_version}")
    for pkg in STACK_PACKAGES:
        print(f"  {pkg}=={pins[pkg]}")
    return 0


def cmd_release_notes(_: argparse.Namespace) -> int:
    pins = read_pins()
    stack = read_stack_state()
    lines = [
        f"## ABI {stack.product_version}",
        "",
        "Pinned package versions:",
        "",
        "| Package | Version |",
        "| --- | --- |",
    ]
    for pkg in STACK_PACKAGES:
        lines.append(f"| `{pkg}` | {pins[pkg]} |")
    lines.extend(
        [
            "",
            "### Compared to ABI 3.0",
            "",
            "| Package | ABI 3.0 | ABI "
            + stack.product_version
            + " |",
            "| --- | --- | --- |",
        ]
    )
    for pkg in STACK_PACKAGES:
        lines.append(f"| `{pkg}` | {ABI_3_0_PINS[pkg]} | {pins[pkg]} |")
    print("\n".join(lines))
    return 0


def cmd_compatibility_table(_: argparse.Namespace) -> int:
    pins = read_pins()
    print(
        "| ABI product | Date | naas-abi | naas-abi-core | naas-abi-cli | "
        "naas-abi-marketplace | naas-abi-sdk | naas-abi-proto | naas-abi-idp |"
    )
    print(
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    )
    print(
        "| **ABI 3.0** | 2026-10-20 | 3.0.0 | 3.0.0 | 3.0.0 | 3.61.0 | "
        "0.1.0 | 0.1.0 | 0.1.0 |"
    )
    stack = read_stack_state()
    print(
        f"| **ABI {stack.product_version}** | (current `main`) | {pins['naas-abi']} | "
        f"{pins['naas-abi-core']} | {pins['naas-abi-cli']} | {pins['naas-abi-marketplace']} | "
        f"{pins['naas-abi-sdk']} | {pins['naas-abi-proto']} | {pins['naas-abi-idp']} |"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_show = sub.add_parser("show", help="JSON snapshot of file + live package versions")
    p_show.set_defaults(func=cmd_show)

    p_regen = sub.add_parser("regenerate-pins", help="Rewrite stack pyproject pins from libs/")
    p_regen.add_argument(
        "--bump",
        choices=("patch", "minor", "major"),
        help="Bump naas-abi-stack product version (major = explicit ABI 4.x decision)",
    )
    p_regen.set_defaults(func=cmd_regenerate_pins)

    p_notes = sub.add_parser("release-notes", help="Markdown notes for a draft ABI release")
    p_notes.set_defaults(func=cmd_release_notes)

    p_table = sub.add_parser("compatibility-table", help="Markdown table for README")
    p_table.set_defaults(func=cmd_compatibility_table)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())