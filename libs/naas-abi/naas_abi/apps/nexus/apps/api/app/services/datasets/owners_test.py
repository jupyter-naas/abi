"""Whose a namespace a module writes is, by the deployment's templates
(``dataset_namespaces``, #1935): a workspace's or a person's, the longest id first."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import Settings
from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import (
    Owner,
    OwnerTemplate,
    _Tokens,
    declared_owner,
    parse_templates,
    token,
)

TEMPLATES = parse_templates(["people__ws_{workspace}_*", "people__user_{user}"])
WORKSPACES = ["ws-acme", "ws-acme-eu", "ws-Beta"]
USERS = ["usr-1", "Ann.Lee"]


def _owner(namespace: str) -> Owner | None:
    return declared_owner(namespace, TEMPLATES, workspaces=WORKSPACES, users=USERS)


def test_an_id_is_spelled_as_a_namespace_holds_it():
    assert token("workspace", "ws-Acme-EU") == "acme_eu"
    assert token("user", "Ann.Lee") == "ann_lee"


def test_a_template_names_a_workspaces_or_a_persons_namespaces():
    assert _owner("people__ws_acme_people") == Owner("workspace", "ws-acme")
    assert _owner("PEOPLE__WS_BETA_cv") == Owner("workspace", "ws-Beta")
    # The longest id that fits wins.
    assert _owner("people__ws_acme_eu_people") == Owner("workspace", "ws-acme-eu")
    assert _owner("people__user_ann_lee") == Owner("user", "Ann.Lee")
    # No such id, no such shape: nobody's.
    for namespace in ("people__ws_gamma_people", "people__user_ann_lee_x", "sales", "people"):
        assert _owner(namespace) is None, namespace


@pytest.mark.parametrize(
    "text",
    ["people", "a_{workspace}_{user}", "a*_{workspace}", "a_{workspace}_{x}", "a b_{user}", ""],
)
def test_a_template_has_one_placeholder_and_a_namespaces_characters(text):
    with pytest.raises(ValueError):
        OwnerTemplate.parse(text)


def test_the_setting_is_checked_at_start():
    entries = Settings(dataset_namespaces=["a_{user}"]).dataset_namespaces
    assert [entry.name for entry in entries] == ["a_{user}"]
    with pytest.raises(ValueError, match="dataset_namespaces"):
        Settings(dataset_namespaces=["a_{workspace}_{user}"])
    with pytest.raises(ValueError, match="dataset_namespaces"):
        Settings(dataset_namespaces=["not a name"])


# -- by slug (#1935): readable per-workspace namespaces ------------------------------------

SLUGS = {"ws-1": "acme-eu", "ws-2": "beta", "ws-3": "Gamma.Co", "ws-4": "gamma-co"}


def test_a_slug_is_spelled_as_a_namespace_holds_it():
    assert token("workspace_slug", "acme-eu") == "acme_eu"
    assert token("workspace_slug", "ws-acme") == "ws_acme"  # no prefix dropped


def test_a_template_names_a_workspaces_namespace_by_its_slug():
    templates = parse_templates(["people_{workspace_slug}", "crm__{workspace}"])
    assert templates[0].kind == "workspace" and templates[0].key == "workspace_slug"

    def owner(namespace: str) -> Owner | None:
        return declared_owner(namespace, templates, workspaces=list(SLUGS), slugs=SLUGS)

    assert owner("people_acme_eu") == Owner("workspace", "ws-1")
    assert owner("PEOPLE_BETA") == Owner("workspace", "ws-2")
    # By id still.
    assert owner("crm__1") == Owner("workspace", "ws-1")
    # Two slugs spelled alike: neither is placed.
    assert owner("people_gamma_co") is None
    assert owner("people_unknown") is None


def test_two_slugs_spelled_alike_are_said(caplog):
    templates = parse_templates(["people_{workspace_slug}"])
    with caplog.at_level("WARNING"):
        declared_owner("people_gamma_co", templates, slugs=SLUGS)
    assert "gamma_co" in caplog.text


@pytest.mark.asyncio
async def test_the_deployment_names_a_workspaces_namespace_by_its_slug(monkeypatch):
    """IAM's placements first, then the templates over the workspaces Nexus records."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import IamNamespaceOwners

    class Owners(IamNamespaceOwners):
        async def placements(self, namespaces):
            return dict.fromkeys(namespaces)

        async def _known_tokens(self):
            return _Tokens.of(list(SLUGS), [], dict(SLUGS))

    monkeypatch.setattr(
        settings,
        "dataset_namespaces",
        Settings(dataset_namespaces=["people_{workspace_slug}"]).dataset_namespaces,
    )
    found = await Owners().owners(["people_acme_eu", "people_gamma_co", "sales"])
    assert found == {
        "people_acme_eu": Owner("workspace", "ws-1"),
        "people_gamma_co": None,
        "sales": None,
    }
