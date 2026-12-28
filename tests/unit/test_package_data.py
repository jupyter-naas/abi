"""Every wheel holds the data files its code reads (#2201): scripts/check_package_data.py,
run by scripts/check_package_size.sh on each wheel it builds (CI's package-size job)."""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts/check_package_data.py"


@pytest.fixture(scope="module")
def guard():
    spec = importlib.util.spec_from_file_location("check_package_data", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_data_file_left_out_of_the_wheel_is_named(guard) -> None:
    tracked = [
        "naas_abi/apps/nexus/slides/render_check.py",
        "naas_abi/apps/nexus/slides/render_check.js",
        "naas_abi/apps/nexus/slides/theme/default.json",
        "naas_abi/apps/nexus/slides/AGENTS.md",
        "naas_abi/apps/nexus/slides/tests/fixtures/valid_deck.json",
        "naas_abi/apps/nexus/slides/browser_test.py",
    ]
    in_wheel = ["naas_abi/apps/nexus/slides/render_check.py"]
    assert guard.missing(tracked, in_wheel) == [
        "naas_abi/apps/nexus/slides/render_check.js",
        "naas_abi/apps/nexus/slides/theme/default.json",
    ]
    assert guard.missing(tracked, [*in_wheel, *tracked[1:3]]) == []


def test_a_wheel_is_read_and_unchecked_packages_pass(guard, tmp_path: Path) -> None:
    other = tmp_path / "naas_abi_sdk-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("naas_abi_sdk/__init__.py", "")
    assert guard.check(other) == []

    empty = tmp_path / "naas_abi-1.0.0-py3-none-any.whl"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("naas_abi/__init__.py", "")
    absent = guard.check(empty)
    assert "naas_abi/apps/nexus/slides/render_check.js" in absent
    assert "naas_abi/apps/nexus/slides/slides-chromium" in absent
    assert not any("/tests/" in name or name.endswith("AGENTS.md") for name in absent)
    assert guard.main([str(empty)]) == 1


def test_the_package_size_check_runs_it_on_every_wheel() -> None:
    script = (REPO / "scripts/check_package_size.sh").read_text(encoding="utf-8")
    assert 'python3 "$REPO/scripts/check_package_data.py" "$wheel"' in script
    workflow = (REPO / ".github/workflows/pull_request.yml").read_text(encoding="utf-8")
    assert "run: make check-package-size" in workflow
