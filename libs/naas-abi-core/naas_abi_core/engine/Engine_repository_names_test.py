"""The engine that serves the forges tells the coding environments the present
name of a repository; another engine says nothing."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi_core.engine.Engine import Engine


def _services(*, forwards: bool = False, source_control: bool = True) -> Any:
    told: list[Any] = []
    return SimpleNamespace(
        told=told,
        source_control_available=lambda: source_control,
        coding_environment_available=lambda: True,
        source_control=SimpleNamespace(
            adapter=SimpleNamespace(forwards_forges=forwards),
            present_name=lambda *, repo_id: f"{repo_id}-now",
        ),
        coding_environment=SimpleNamespace(use_repository_names=told.append),
    )


def test_the_serving_engine_tells_the_present_name():
    services = _services()
    Engine._Engine__name_repositories(services)  # type: ignore[attr-defined]
    (present_name,) = services.told
    assert present_name("acme/app") == "acme/app-now"


@pytest.mark.parametrize("without", [{"forwards": True}, {"source_control": False}])
def test_an_engine_without_the_forges_says_nothing(without):
    services = _services(**without)
    Engine._Engine__name_repositories(services)  # type: ignore[attr-defined]
    assert services.told == []
