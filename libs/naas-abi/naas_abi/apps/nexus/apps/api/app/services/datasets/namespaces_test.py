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


# -- what a module writes: registry tables (``dataset_namespace_registries``) -------------

from naas_abi.apps.nexus.apps.api.app.services.datasets.namespaces import (  # noqa: E402
    Registry,
    RegistryCache,
    registered_of,
)


def test_an_exact_entry_says_first_then_a_registry_row_then_a_pattern():
    registered = registered_of(
        [
            {
                "graph": "g1",
                "namespace": "crm",
                "label": "Customers",
                "description": "From the module.",
            },
            {"graph": "g2", "namespace": "Market_Prices", "label": "Prices", "description": None},
            {
                "graph": "g3",
                "namespace": "people_acme",
                "label": "People",
                "description": "Acme's.",
            },
            {"graph": "g4", "label": "no namespace: ignored"},
        ]
    )
    assert about("crm", ENTRIES, registered) == About("CRM", "Accounts and opportunities.")
    # The row's label, the pattern's description where the row says none.
    assert about("market_prices", ENTRIES, registered) == About(
        "Prices", "Market data a module downloads."
    )
    assert about("people_acme", ENTRIES, registered) == About("People", "Acme's.")
    assert set(registered) == {"crm", "market_prices", "people_acme"}


def test_the_registries_are_read_once_per_while_and_a_failing_one_is_left_out():
    calls: list[Registry] = []

    def read(registry: Registry):
        calls.append(registry)
        if registry.table == "broken":
            raise RuntimeError("no such table")
        return [{"namespace": "crm", "label": "CRM", "description": "Written by a module."}]

    now = [0.0]
    cache = RegistryCache(read, ttl=30.0, clock=lambda: now[0])
    registries = (Registry("people_registry", "graph_namespaces"), Registry("x", "broken"))
    assert cache.get(registries) == {"crm": About("CRM", "Written by a module.")}
    assert cache.get(registries) == {"crm": About("CRM", "Written by a module.")}
    assert len(calls) == 2
    now[0] = 31.0
    cache.get(registries)
    assert len(calls) == 4


def test_the_registries_setting_names_a_namespace_and_a_table():
    settings = Settings(
        dataset_namespace_registries=[{"namespace": "people_registry", "table": "graph_namespaces"}]
    )
    assert [(r.namespace, r.table) for r in settings.dataset_namespace_registries] == [
        ("people_registry", "graph_namespaces")
    ]
    with pytest.raises(ValueError):
        Settings(dataset_namespace_registries=[{"namespace": "a b", "table": "t"}])


def test_what_a_registry_says_joins_the_configs_and_a_failure_leaves_the_config(monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(
        settings,
        "dataset_namespaces",
        Settings(dataset_namespaces=[{"name": "people_*", "label": "People"}]).dataset_namespaces,
    )
    monkeypatch.setattr(
        settings,
        "dataset_namespace_registries",
        Settings(
            dataset_namespace_registries=[{"namespace": "reg", "table": "graph_namespaces"}]
        ).dataset_namespace_registries,
    )
    rows = [{"namespace": "people_acme", "label": None, "description": "Who acme follows."}]
    previous = namespaces.configure_registry_reader(lambda registry: rows)
    try:
        assert namespaces.about_all(["people_acme", "ops"]) == {
            "people_acme": About("People", "Who acme follows.")
        }

        def broken(registry):
            raise RuntimeError("store down")

        namespaces.configure_registry_reader(broken)
        assert namespaces.about_all(["people_acme"]) == {"people_acme": About("People", None)}
    finally:
        namespaces.configure_registry_reader(previous)


def test_the_yaml_declares_the_namespaces_and_the_environment_still_may(monkeypatch, tmp_path):
    """``nexus_config`` carries the declarations to Nexus's settings; without them in the
    yaml, the environment (``SHARED_DATASET_NAMESPACES``) still sets them."""
    from naas_abi import NexusConfig, nexus_settings_kwargs

    monkeypatch.chdir(tmp_path)  # no .env
    for name in ("SHARED_DATASET_NAMESPACES", "DATASET_NAMESPACES", "DATASET_NAMESPACE_REGISTRIES"):
        monkeypatch.delenv(name, raising=False)
    config = NexusConfig(
        shared_dataset_namespaces=["people_platform"],
        dataset_namespaces=[
            {"name": "people_{workspace_slug}", "label": "People"},
            "linkedin_*",
        ],
        dataset_namespace_registries=[
            {"namespace": "people_registry", "table": "graph_namespaces"}
        ],
    )
    built = Settings(**nexus_settings_kwargs(config))
    assert built.shared_dataset_namespaces == ["people_platform"]
    assert [(e.name, e.label) for e in built.dataset_namespaces] == [
        ("people_{workspace_slug}", "People"),
        ("linkedin_*", None),
    ]
    assert [(r.namespace, r.table) for r in built.dataset_namespace_registries] == [
        ("people_registry", "graph_namespaces")
    ]

    monkeypatch.setenv("SHARED_DATASET_NAMESPACES", '["ref"]')
    assert Settings(**nexus_settings_kwargs(NexusConfig())).shared_dataset_namespaces == ["ref"]
