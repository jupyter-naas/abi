"""Release train and semantic-release guard scripts."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import tomllib

REPO = Path(__file__).resolve().parents[2]


def test_stack_pins_match_live_package_versions() -> None:
    stack = tomllib.loads((REPO / "libs/naas-abi-stack/pyproject.toml").read_text())
    for spec in stack["project"]["dependencies"]:
        pkg, _, ver = spec.partition("==")
        live = tomllib.loads((REPO / "libs" / pkg / "pyproject.toml").read_text())
        assert live["project"]["version"] == ver, pkg


def test_release_train_show_json() -> None:
    out = subprocess.check_output(
        [sys.executable, str(REPO / "scripts/release_train.py"), "show"],
        text=True,
    )
    data = json.loads(out)
    assert data["product"] == "3.1.0"
    assert "naas-abi" in data["pins"]


def test_compatibility_table_mentions_abi_3_0() -> None:
    out = subprocess.check_output(
        [sys.executable, str(REPO / "scripts/release_train.py"), "compatibility-table"],
        text=True,
    )
    assert "ABI 3.0" in out and "ABI 3.1" in out