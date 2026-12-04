"""``abi-node`` on an older Python: it stops with a clear message, before it
imports anything that needs Python 3.11. Runs on every Python the SDK
supports (3.10 included)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from naas_abi_sdk.node import cli

CLI = Path(__file__).resolve().parents[1] / "naas_abi_sdk" / "node" / "cli.py"


def test_python_3_10_is_not_supported():
    assert not cli.python_supported((3, 10, 14))
    assert cli.python_supported((3, 11, 0))
    assert cli.python_supported((3, 13, 1))


def test_an_older_python_stops_with_a_clear_message(monkeypatch, capsys):
    monkeypatch.setattr(cli, "python_supported", lambda version=None: False)
    assert cli.main(["status"]) == cli.EXIT_OLD_PYTHON
    message = capsys.readouterr().err
    assert "needs Python 3.11 or later" in message
    assert "naas-abi-sdk[node]" in message


@pytest.mark.skipif(sys.version_info >= (3, 11), reason="runs on Python 3.10")
def test_on_python_3_10_the_command_stops_at_once():
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from naas_abi_sdk.node.cli import main; sys.exit(main(['up']))",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == cli.EXIT_OLD_PYTHON
    assert "needs Python 3.11 or later" in done.stderr
    assert "Traceback" not in done.stderr


def test_the_entry_module_imports_nothing_that_needs_python_3_11():
    imports = [
        line
        for line in CLI.read_text().splitlines()
        if line.startswith(("import ", "from ")) and "__future__" not in line
    ]
    assert imports == ["import sys", "from naas_abi_sdk.node import MIN_PYTHON"]
    init = CLI.with_name("__init__.py").read_text()
    assert "import openshell" not in init and "from naas_abi_sdk" not in init
