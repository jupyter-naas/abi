import json
from pathlib import Path

import pytest
from naas_abi.apps.nexus.slides.capacities import (
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.spec import load_catalog


def test_the_spec_capacity_is_the_fallback() -> None:
    capacities = resolve_capacities(load_catalog())
    assert capacities.of("one-column", "body") == 480
    assert capacities.of("cover", "picture") is None  # an image has no capacity


def test_a_measured_capacity_wins() -> None:
    capacities = resolve_capacities(load_catalog(), {"one-column": {"body": 455}})
    assert capacities.of("one-column", "body") == 455
    assert capacities.of("one-column", "title") == 80


@pytest.mark.parametrize(
    "measured",
    [
        {"one-column": {"quote": 10}},
        {"cover": {"picture": 10}},
        {"five-columns": {"title": 10}},
    ],
)
def test_a_stale_measurement_is_refused(measured: dict[str, dict[str, int]]) -> None:
    with pytest.raises(ValueError, match="name a slot it does not count"):
        resolve_capacities(load_catalog(), measured)


def test_measurements_attach_next_to_each_spec(tmp_path: Path) -> None:
    for layout, slots in (("one-column", {"body": 455}), ("agenda", {"items": 46})):
        folder = tmp_path / layout / "capacities"
        folder.mkdir(parents=True)
        (folder / "acme.json").write_text(json.dumps({"theme": "acme", "slots": slots}))
    (tmp_path / "agenda" / "capacities" / "other.json").write_text(
        json.dumps({"theme": "other", "slots": {"items": 10}})
    )
    assert read_measured_capacities("acme", tmp_path) == {
        "agenda": {"items": 46},
        "one-column": {"body": 455},
    }


def test_a_measurement_names_its_theme(tmp_path: Path) -> None:
    folder = tmp_path / "agenda" / "capacities"
    folder.mkdir(parents=True)
    (folder / "acme.json").write_text(json.dumps({"theme": "other", "slots": {}}))
    with pytest.raises(ValueError, match="measured for theme 'other'"):
        read_measured_capacities("acme", tmp_path)
