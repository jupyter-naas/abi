"""The language list is one file, read by the API and by the web app (#2138)."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.core.languages import (
    DEFAULT_LANGUAGE,
    LANGUAGES_FILE,
    SUPPORTED_LANGUAGES,
    drop_retired_default_language,
    effective_language,
    language_error,
    valid_language,
)

NEXUS = Path(__file__).resolve().parents[4]


def test_supported_languages_are_the_codes_of_the_shared_file() -> None:
    entries = json.loads(LANGUAGES_FILE.read_text(encoding="utf-8"))
    assert LANGUAGES_FILE == NEXUS / "languages.json"
    assert SUPPORTED_LANGUAGES == tuple(entry["code"] for entry in entries)
    assert SUPPORTED_LANGUAGES[0] == "en"
    assert all(entry["name"].strip() for entry in entries)


def test_validation_follows_the_file() -> None:
    assert all(valid_language(code) for code in SUPPORTED_LANGUAGES)
    assert not valid_language("xx")
    assert not valid_language(None)
    assert language_error() == f"language is one of {', '.join(SUPPORTED_LANGUAGES)}"


def test_every_language_has_a_web_catalog() -> None:
    catalogs = {path.stem for path in (NEXUS / "apps/web/messages").glob("*.json")}
    assert set(SUPPORTED_LANGUAGES) <= catalogs


def test_the_wheel_and_the_web_images_carry_the_file() -> None:
    pyproject = tomllib.loads((NEXUS.parents[2] / "pyproject.toml").read_text())
    package_data = pyproject["tool"]["setuptools"]["package-data"]["naas_abi"]
    assert "apps/nexus/languages.json" in package_data
    for name in ("Dockerfile", "Dockerfile.release"):
        assert "COPY languages.json ./languages.json" in (NEXUS / name).read_text()


@pytest.mark.parametrize(
    ("workspace", "organization", "expected"),
    [
        ("fr", "en", "fr"),
        ("en", "fr", "en"),
        (None, "fr", "fr"),
        (None, "en", "en"),
        (None, None, DEFAULT_LANGUAGE),
        ("", None, DEFAULT_LANGUAGE),
        ("xx", "fr", "fr"),
        ("xx", "xx", DEFAULT_LANGUAGE),
    ],
)
def test_a_workspace_gives_its_own_language_else_its_organizations_else_english(
    workspace: str | None, organization: str | None, expected: str
) -> None:
    assert effective_language(workspace, organization) == expected


def test_the_retired_platform_default_is_dropped_with_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING"):
        assert drop_retired_default_language({"name": "X", "default_language": "fr"}) == {
            "name": "X"
        }
    assert "tenant.default_language is ignored" in caplog.text
    assert drop_retired_default_language({"name": "X"}) == {"name": "X"}
    assert drop_retired_default_language(None) is None
