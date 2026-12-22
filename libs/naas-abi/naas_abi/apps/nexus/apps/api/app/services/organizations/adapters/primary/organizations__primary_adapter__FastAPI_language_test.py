"""An organization's language (Organization Settings > General): the web app's language for
the people of its workspaces who chose none and whose workspace sets none (#2138, #2186).
An organization always has one: English by default, and it cannot be cleared."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary.organizations__primary_adapter__FastAPI import (  # noqa: E501
    Organization,
    OrganizationUpdate,
)
from pydantic import ValidationError


def test_an_organization_speaks_english_until_set() -> None:
    assert Organization(id="o", name="O", slug="o", owner_id="u").default_language == "en"


# Whether Nexus has the language is the route's question (``require_language``): an
# administrator adds some (``services/languages``, whose route test asks it).
@pytest.mark.parametrize("code", ["en", "fr", "pt-BR"])
def test_a_language_code_is_accepted(code: str) -> None:
    update = OrganizationUpdate(default_language=code)
    assert update.model_dump(exclude_unset=True) == {"default_language": code}


@pytest.mark.parametrize("code", [None, ""])
def test_it_cannot_be_cleared(code: str | None) -> None:
    with pytest.raises(ValidationError, match="default_language"):
        OrganizationUpdate(default_language=code)


@pytest.mark.parametrize("code", ["FR", "français", "en-XA", "fr_FR"])
def test_what_is_not_a_language_code_is_refused(code: str) -> None:
    with pytest.raises(ValidationError, match="default_language"):
        OrganizationUpdate(default_language=code)


def test_an_update_without_it_keeps_it() -> None:
    assert "default_language" not in OrganizationUpdate(name="New").model_dump(exclude_unset=True)
