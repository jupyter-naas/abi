"""Whose a namespace a module writes is, by the deployment's templates
(``dataset_namespaces``, #1935): a workspace's or a person's, the longest id first."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import Settings
from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import (
    Owner,
    OwnerTemplate,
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
