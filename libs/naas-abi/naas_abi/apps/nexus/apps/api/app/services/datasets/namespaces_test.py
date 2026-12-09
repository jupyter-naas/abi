"""What the deployment declares of its dataset namespaces (``dataset_namespaces``,
#1935): whose they are and what the Datasets pages say of them."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import Settings
from naas_abi.apps.nexus.apps.api.app.services.datasets import namespaces
from naas_abi.apps.nexus.apps.api.app.services.datasets.namespaces import (
    About,
    about,
    entries_of,
    owner_templates,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import declared_owner

ENTRIES = entries_of(
    [
        {"name": "crm", "label": "CRM", "description": "Accounts and opportunities."},
        {"name": "market_*", "description": "Market data a module downloads."},
        {
            "name": "people__ws_{workspace}_*",
            "label": "People",
            "description": "Who a workspace follows.",
        },
        "people__user_{user}",
        {"name": "c*", "label": "Starts with c", "description": "Any c."},
    ]
)


def test_an_exact_name_says_first_then_patterns_and_templates_in_order():
    assert about("crm", ENTRIES) == About("CRM", "Accounts and opportunities.")
    assert about("CRM", ENTRIES).label == "CRM"
    assert about("market_prices", ENTRIES) == About(None, "Market data a module downloads.")
    assert about("people__ws_acme_contacts", ENTRIES) == About("People", "Who a workspace follows.")
    # A pattern says what an exact name leaves unsaid.
    assert about("cars", ENTRIES) == About("Starts with c", "Any c.")
    assert about("sales", ENTRIES) == About()
    # A template's placeholder is an id: never empty.
    assert about("people__ws__contacts", ENTRIES) == About()


def test_a_template_entry_also_declares_whose_its_namespaces_are():
    templates = owner_templates(ENTRIES)
    assert [t.kind for t in templates] == ["workspace", "user"]
    owner = declared_owner("people__ws_acme_contacts", templates, workspaces=["ws-acme"])
    assert owner is not None and (owner.kind, owner.id) == ("workspace", "ws-acme")
    assert declared_owner("crm", templates, workspaces=["ws-acme"]) is None


def test_the_setting_takes_names_and_entries_and_refuses_the_rest():
    settings = Settings(
        dataset_namespaces=["ops", {"name": "crm", "label": "CRM", "description": "Accounts."}]
    )
    assert [(e.name, e.label, e.description) for e in settings.dataset_namespaces] == [
        ("ops", None, None),
        ("crm", "CRM", "Accounts."),
    ]
    for bad in (
        {"name": "crm", "color": "red"},
        {"name": "c r m"},
        {"name": "x", "label": "y" * 81},
    ):
        with pytest.raises(ValueError):
            Settings(dataset_namespaces=[bad])


def test_what_the_deployment_says_of_the_namespaces_it_names(monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(
        settings,
        "dataset_namespaces",
        Settings(
            dataset_namespaces=[{"name": "crm", "description": "Accounts."}]
        ).dataset_namespaces,
    )
    assert namespaces.about_all(["crm", "ops"]) == {"crm": About(None, "Accounts.")}
    monkeypatch.setattr(settings, "dataset_namespaces", [])
    assert namespaces.about_all(["crm"]) == {}
