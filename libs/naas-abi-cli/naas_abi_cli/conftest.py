"""Shared test settings of the CLI."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _user_config_of_the_test(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user's config folder (the projects `abi` trusts, bootstrap.py) is
    the test's own: no test reads or writes the real ~/.config."""
    config: Path = tmp_path_factory.mktemp("config-home")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
