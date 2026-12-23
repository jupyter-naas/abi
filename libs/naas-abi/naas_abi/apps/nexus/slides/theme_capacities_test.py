"""Capacities of any theme (#2205): a built-in theme's fonts and sizes read its
committed files, another theme is measured once and stored by what it depends on, and
without a browser the specs' own capacities apply."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides.capacities import resolve_capacities
from naas_abi.apps.nexus.slides.spec import load_catalog
from naas_abi.apps.nexus.slides.testing import MissingBrowser
from naas_abi.apps.nexus.slides.theme_capacities import (
    DirectoryCapacityStore,
    MemoryCapacityStore,
    capacities_for_theme,
)
from naas_abi.apps.nexus.slides.themes import builtin_theme


class Measuring(MissingBrowser):
    """Answers every measurement with ``measured``; counts them."""

    def __init__(self, measured: dict[str, Any]) -> None:
        self.measured = measured
        self.runs = 0

    def run(self, task: Any) -> Any:
        self.runs += 1
        return self.measured


def _branded(**type_scale: float) -> Any:
    theme = builtin_theme("default").model_copy(update={"id": "org-1", "name": "Acme"})
    return theme.model_copy(
        update={"type_scale": theme.type_scale.model_copy(update=type_scale)}
    )


def test_a_brand_on_built_in_fonts_reads_the_committed_capacities() -> None:
    """Colours and logos never change a capacity: no measurement."""
    theme = builtin_theme("default").model_copy(update={"id": "org-1", "name": "Acme"})
    capacities = capacities_for_theme(theme, browser=MissingBrowser())
    assert capacities == capacities_for_theme("default", browser=MissingBrowser())


def test_other_fonts_or_sizes_are_measured_once_and_stored() -> None:
    browser = Measuring({"one-column": {"body": 400}})
    store = MemoryCapacityStore()
    theme = _branded(body_pt=18, lead_pt=20)
    assert (
        capacities_for_theme(theme, store=store, browser=browser).of(
            "one-column", "body"
        )
        == 400
    )
    assert (
        capacities_for_theme(theme, store=store, browser=browser).of(
            "one-column", "body"
        )
        == 400
    )
    assert browser.runs == 1
    # A branding change of sizes is a new key: measured again, never read stale.
    capacities_for_theme(_branded(body_pt=17), store=store, browser=browser)
    assert browser.runs == 2


def test_a_directory_store_serves_another_process(tmp_path: Path) -> None:
    theme = _branded(body_pt=18, lead_pt=20)
    first = Measuring({"one-column": {"body": 400}})
    capacities_for_theme(theme, store=DirectoryCapacityStore(tmp_path), browser=first)
    assert len(list(tmp_path.glob("*.json"))) == 1
    second = Measuring({})
    capacities = capacities_for_theme(
        theme, store=DirectoryCapacityStore(tmp_path), browser=second
    )
    assert capacities.of("one-column", "body") == 400
    assert second.runs == 0


def test_without_a_browser_the_specs_capacities_apply() -> None:
    capacities = capacities_for_theme(
        _branded(body_pt=18, lead_pt=20),
        store=MemoryCapacityStore(),
        browser=MissingBrowser(),
    )
    assert capacities == resolve_capacities(load_catalog())
