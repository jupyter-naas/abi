"""#904 Fn8: an image path from tool output never reaches a shell."""

from __future__ import annotations

import subprocess

import pytest
from naas_abi_core.apps.terminal_agent import terminal_style


def test_print_image_opens_the_file_on_windows_without_a_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    runs: list[tuple] = []
    monkeypatch.setattr(terminal_style.platform, "system", lambda: "Windows")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(terminal_style.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: runs.append((a, k)))
    monkeypatch.setattr(
        terminal_style.subprocess, "run", lambda *a, **k: runs.append((a, k))
    )
    path = 'C:\\out\\graph.png" & calc & "'

    terminal_style.print_image(path)

    assert opened == [path]
    assert runs == []
