"""An organization's default language (Organization Settings > General): the web
app's language for the people of its workspaces who chose none (#2138, D4)."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary.organizations__primary_adapter__FastAPI import (  # noqa: E501
    Organization,
    OrganizationUpdate,
)
from pydantic import ValidationError


def test_an_organization_has_no_default_language_until_set() -> None:
    assert Organization(id="o", name="O", slug="o", owner_id="u").default_language is None


@pytest.mark.parametrize("code", ["en", "fr"])
def test_a_language_of_the_web_app_is_accepted(code: str) -> None:
    update = OrganizationUpdate(default_language=code)
    assert update.model_dump(exclude_unset=True) == {"default_language": code}


def test_null_clears_it() -> None:
    assert OrganizationUpdate(default_language=None).model_dump(exclude_unset=True) == {
        "default_language": None
    }


@pytest.mark.parametrize("code", ["es", "FR", "fr-FR", "", "français"])
def test_anything_else_is_refused(code: str) -> None:
    with pytest.raises(ValidationError, match="default_language"):
        OrganizationUpdate(default_language=code)


def test_an_update_without_it_keeps_it() -> None:
    assert "default_language" not in OrganizationUpdate(name="New").model_dump(exclude_unset=True)
