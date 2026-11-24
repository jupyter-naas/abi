"""The release workflow `abi new project` writes: actions pinned by commit, a
read-only token unless a job asks for more, and no unpinned installs."""

import os
import re

import naas_abi_cli

WORKFLOW = os.path.join(
    os.path.dirname(naas_abi_cli.__file__),
    "cli/new/templates/project/.github/workflows/release.yaml",
)


def _text() -> str:
    with open(WORKFLOW) as file:
        return file.read()


def test_every_action_is_pinned_by_commit_with_its_tag() -> None:
    uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(.+)$", _text(), re.MULTILINE)
    assert uses
    for line in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}  # v\S+", line), line


def test_the_token_is_read_only_by_default() -> None:
    assert re.search(r"^permissions:\n  contents: read$", _text(), re.MULTILINE)


def test_the_checkout_keeps_no_token() -> None:
    assert "persist-credentials: false" in _text()


def test_nothing_is_installed_unpinned() -> None:
    assert not re.search(r"\bpip3? install\b", _text())
