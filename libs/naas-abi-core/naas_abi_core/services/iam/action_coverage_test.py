"""The coverage gate's rules (#1867, docs/adr/20261209_activity_permissions_bridge.md,
S5), on small catalogs and ontologies: a write or admin action records a domain
event or is exempt with a reason, an event type realizes an action or is exempt
with a reason, and no exemption is stale."""

from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph

from naas_abi_core.services.iam.action_coverage import (
    GENERIC_RECORDS,
    Exemptions,
    ExemptionsError,
    coverage,
    find_module_catalogs,
)
from naas_abi_core.services.iam.action_types import action_iri
from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
)
from naas_abi_core.services.iam.module_scopes import module_service

ABI = "http://ontology.naas.ai/abi/"
DONE = f"{ABI}demo/Done"
FAILED = f"{ABI}demo/Failed"
ORPHAN = f"{ABI}demo/Orphan"

ONTOLOGY = f"""
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix abi: <{ABI}> .
@prefix demo: <{ABI}demo/> .

abi:ActionPerformed rdfs:subClassOf abi:LogProcess .
abi:AdminChange rdfs:subClassOf abi:LogProcess .
demo:Change rdfs:subClassOf abi:AdminChange .
demo:Done rdfs:subClassOf demo:Change ;
    abi:realizesAction <{action_iri("demo", "Do")}> .
demo:Failed rdfs:subClassOf abi:LogProcess ;
    abi:realizesAction <{action_iri("demo", "Do")}>, <{action_iri("demo", "Undo")}> .
demo:Orphan rdfs:subClassOf abi:LogProcess .
"""


def _graph(text: str = ONTOLOGY) -> Graph:
    return Graph().parse(data=text, format="turtle")


def _catalog(*actions: ActionSpec, service: str = "demo") -> ActionCatalog:
    return ActionCatalog(
        service=service,
        version=1,
        resource_types=(ResourceType("thing"),),
        actions=actions,
    )


def _spec(name: str, level: str = "write", events: tuple[str, ...] = ()) -> ActionSpec:
    return ActionSpec(name, level, ("thing",), events=events)  # type: ignore[arg-type]


CATALOG = _catalog(
    _spec("Do", events=(DONE, FAILED)),
    _spec("Undo", "admin", events=(FAILED,)),
    _spec("Look", "read"),
    _spec("Browse", "list"),
)


# The event types of ONTOLOGY no action names, but ORPHAN.
UNLINKED = {
    f"{ABI}ActionPerformed": "the generic record",
    f"{ABI}AdminChange": "other change",
    f"{ABI}demo/Change": "what a change carries",
}


def _exempt(
    actions: dict[str, str] | None = None, events: dict[str, str] | None = None
) -> Exemptions:
    return Exemptions(actions=actions or {}, events={**UNLINKED, **(events or {})})


# --- actions -----------------------------------------------------------------


def test_a_write_or_admin_action_naming_an_event_type_is_covered():
    report = coverage((CATALOG,), _graph(), _exempt(events={ORPHAN: "no catalog"}))
    assert report.gaps == ()
    assert report.actions_checked == ("demo:Do", "demo:Undo")
    assert report.actions_covered == ("demo:Do", "demo:Undo")


def test_reads_and_lists_are_not_checked():
    report = coverage((CATALOG,), _graph(), _exempt(events={ORPHAN: "x"}))
    assert "demo:Look" not in report.actions_checked
    assert "demo:Browse" not in report.actions_checked


def test_a_write_action_without_an_event_type_is_a_gap():
    catalog = _catalog(*CATALOG.actions, _spec("Forget"))
    report = coverage((catalog,), _graph(), _exempt(events={ORPHAN: "x"}))
    assert [g for g in report.gaps if "demo:Forget" in g] == [
        (
            "action demo:Forget (write) names no event type: add one to its "
            "ActionSpec.events, or exempt it with a reason"
        )
    ]


def test_the_generic_action_record_is_not_coverage():
    """ActionPerformed records every write: counting it would empty the gate."""
    assert f"{ABI}ActionPerformed" in GENERIC_RECORDS
    catalog = _catalog(
        *CATALOG.actions, _spec("Forget", events=(f"{ABI}ActionPerformed",))
    )
    report = coverage((catalog,), _graph(), _exempt(events={ORPHAN: "x"}))
    assert any(g.startswith("action demo:Forget (write)") for g in report.gaps)
    assert "demo:Forget" not in report.actions_covered


def test_an_exempt_action_is_not_a_gap_and_counts_by_reason():
    catalog = _catalog(*CATALOG.actions, _spec("Forget"))
    report = coverage(
        (catalog,),
        _graph(),
        _exempt(
            actions={"demo:Forget": "S6 #1868: no domain event yet"},
            events={ORPHAN: "x"},
        ),
    )
    assert report.gaps == ()
    assert report.actions_exempt == {"demo:Forget": "S6 #1868: no domain event yet"}
    assert report.by_reason(report.actions_exempt) == {
        "S6 #1868: no domain event yet": ["demo:Forget"]
    }


def test_an_action_naming_an_unknown_event_type_is_a_gap():
    catalog = _catalog(_spec("Do", events=(f"{ABI}demo/Nowhere",)))
    report = coverage((catalog,), _graph(), _exempt(events={ORPHAN: "x"}))
    assert (
        f"action demo:Do names {ABI}demo/Nowhere, which no loaded event "
        "ontology defines as an abi:LogProcess"
    ) in report.gaps


# --- event types -------------------------------------------------------------


def test_every_log_process_is_checked_transitively_but_log_process_itself():
    report = coverage((CATALOG,), _graph(), _exempt(events={ORPHAN: "x"}))
    assert set(report.events_checked) == {
        f"{ABI}ActionPerformed",
        f"{ABI}AdminChange",
        f"{ABI}demo/Change",
        DONE,
        FAILED,
        ORPHAN,
    }
    assert set(report.events_linked) == {DONE, FAILED}


def test_an_event_type_realizing_no_action_is_a_gap():
    report = coverage((CATALOG,), _graph(), _exempt())
    assert (
        f"event type {ORPHAN} declares no abi:realizesAction: link it to the "
        "actions it records, or exempt it with a reason"
    ) in report.gaps


def test_an_event_type_realizing_an_unregistered_action_is_a_gap():
    graph = _graph(
        ONTOLOGY
        + f"<{ORPHAN}> <{ABI}realizesAction> <{action_iri('demo', 'Gone')}> .\n"
    )
    report = coverage((CATALOG,), graph, _exempt())
    assert (
        f"event type {ORPHAN} realizes {action_iri('demo', 'Gone')}, "
        "which no registered catalog declares"
    ) in report.gaps


def test_event_types_published_from_code_only_are_checked_too():
    code_only = f"{ABI}demo/FromCode"
    report = coverage(
        (CATALOG,), _graph(), _exempt(events={ORPHAN: "x"}), published=(code_only,)
    )
    assert code_only in report.events_checked
    assert any(g.startswith(f"event type {code_only} declares no") for g in report.gaps)


# --- the exemptions themselves -----------------------------------------------


def test_an_exemption_of_a_covered_action_is_stale():
    report = coverage(
        (CATALOG,),
        _graph(),
        _exempt(
            actions={"demo:Do": "S6 #1868: no domain event yet"}, events={ORPHAN: "x"}
        ),
    )
    assert report.gaps == (
        "stale exemption: action demo:Do names an event type now, remove its exemption",
    )


def test_an_exemption_of_an_unknown_or_read_action_is_stale():
    report = coverage(
        (CATALOG,),
        _graph(),
        _exempt(
            actions={"demo:Gone": "renamed", "demo:Look": "a read"},
            events={ORPHAN: "x"},
        ),
    )
    assert set(report.gaps) == {
        "stale exemption: demo:Gone is no registered write or admin action",
        "stale exemption: demo:Look is no registered write or admin action",
    }


def test_an_exemption_of_a_linked_or_unknown_event_type_is_stale():
    report = coverage(
        (CATALOG,),
        _graph(),
        _exempt(
            events={ORPHAN: "x", DONE: "old", f"{ABI}demo/Gone": "removed"},
        ),
    )
    assert set(report.gaps) == {
        f"stale exemption: event type {DONE} realizes an action now, remove its exemption",
        f"stale exemption: {ABI}demo/Gone is no loaded or published event type",
    }


def test_an_exemption_without_a_reason_is_a_gap():
    report = coverage(
        (_catalog(*CATALOG.actions, _spec("Forget")),),
        _graph(),
        _exempt(actions={"demo:Forget": "  "}, events={ORPHAN: "x"}),
    )
    assert report.gaps == ("exemption of demo:Forget gives no reason",)


# --- the registry file -------------------------------------------------------


def test_the_registry_reads_actions_by_service_and_events_by_curie(tmp_path: Path):
    path = tmp_path / "exemptions.yaml"
    path.write_text(
        "actions:\n"
        "  demo:\n"
        "    Forget: 'S6 #1868: no domain event yet'\n"
        "events:\n"
        "  abi:demo/Orphan: no catalog\n"
        "  nexus:CreateUser: published from code\n"
        f"  {ABI}demo/Full: a full IRI\n",
        encoding="utf-8",
    )
    found = Exemptions.load(path)
    assert found.actions == {"demo:Forget": "S6 #1868: no domain event yet"}
    assert found.events == {
        ORPHAN: "no catalog",
        "http://ontology.naas.ai/nexus/CreateUser": "published from code",
        f"{ABI}demo/Full": "a full IRI",
    }


@pytest.mark.parametrize(
    "text, message",
    [
        ("actions:\n  demo:\n    Forget: a\n    Forget: b\n", "duplicate"),
        ("actions:\n  demo:\n    Forget: 3\n", "reason"),
        ("actions:\n  demo: [Forget]\n", "mapping"),
        ("events:\n  zzz:Thing: x\n", "prefix"),
        ("other: {}\n", "other"),
    ],
)
def test_a_malformed_registry_is_refused(tmp_path: Path, text: str, message: str):
    path = tmp_path / "exemptions.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ExemptionsError, match=message):
        Exemptions.load(path)


# --- module catalogs ---------------------------------------------------------


def test_module_catalogs_are_found_with_their_event_ontologies(tmp_path: Path):
    module = tmp_path / "pkg" / "applications" / "demo"
    (module / "ontologies" / "modules").mkdir(parents=True)
    (module / "iam_catalog.yaml").write_text(
        "version: 1\n"
        "resource_types:\n"
        "  - name: thing\n"
        "actions:\n"
        "  - name: Do\n"
        "    level: write\n"
        "    resource_types: [thing]\n",
        encoding="utf-8",
    )
    ontology = module / "ontologies" / "modules" / "DemoEventOntology.ttl"
    ontology.write_text("", encoding="utf-8")
    skipped = tmp_path / "pkg" / "node_modules" / "x"
    skipped.mkdir(parents=True)
    (skipped / "iam_catalog.yaml").write_text("not: a catalog\n", encoding="utf-8")

    found = find_module_catalogs({"pkg": [tmp_path / "pkg"]})
    assert [(c.service, c.module) for c, _ in found] == [
        (module_service("pkg.applications.demo"), "pkg.applications.demo")
    ]
    assert found[0][1] == [ontology]
