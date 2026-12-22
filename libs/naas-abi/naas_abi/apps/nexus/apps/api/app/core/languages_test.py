"""The language list is one file, read by the API and by the web app (#2138)."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.core.languages import (
    DEFAULT_LANGUAGE,
    ENGLISH_CATALOG_FILE,
    LANGUAGES_FILE,
    SUPPORTED_LANGUAGES,
    effective_language,
    language_error,
    well_formed_language,
)

NEXUS = Path(__file__).resolve().parents[4]


def test_supported_languages_are_the_codes_of_the_shared_file() -> None:
    entries = json.loads(LANGUAGES_FILE.read_text(encoding="utf-8"))
    assert LANGUAGES_FILE == NEXUS / "languages.json"
    assert SUPPORTED_LANGUAGES == tuple(entry["code"] for entry in entries)
    assert SUPPORTED_LANGUAGES[0] == "en"
    assert all(entry["name"].strip() for entry in entries)


def test_a_code_is_a_language_a_script_and_a_region() -> None:
    for code in (*SUPPORTED_LANGUAGES, "de", "pt-BR", "zh-Hant", "zh-Hant-TW", "es-419"):
        assert well_formed_language(code), code
    for code in (None, "", "FR", "fr_FR", "français", "en-XA", "fr\n"):
        assert not well_formed_language(code), code


def test_the_error_names_the_languages_nexus_has() -> None:
    assert language_error() == f"language is one of {', '.join(SUPPORTED_LANGUAGES)}"
    assert language_error({"fr", "de"}) == "language is one of de, fr"


def test_an_added_language_counts_once_it_is_known() -> None:
    assert effective_language("de", "fr") == "fr"
    assert effective_language("de", "fr", {"en", "fr", "de"}) == "de"


def test_every_language_has_a_web_catalog() -> None:
    catalogs = {path.stem for path in (NEXUS / "apps/web/messages").glob("*.json")}
    assert set(SUPPORTED_LANGUAGES) <= catalogs


def test_the_wheel_and_the_web_images_carry_the_file() -> None:
    pyproject = tomllib.loads((NEXUS.parents[2] / "pyproject.toml").read_text())
    package_data = pyproject["tool"]["setuptools"]["package-data"]["naas_abi"]
    assert "apps/nexus/languages.json" in package_data
    # What the API checks an edited text against.
    assert ENGLISH_CATALOG_FILE == NEXUS / "apps/web/messages/en.json"
    assert "apps/nexus/apps/web/messages/en.json" in package_data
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
