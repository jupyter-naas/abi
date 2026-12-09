"""The coverage gate (#1867): over every registered catalog and every loaded event
ontology, each write or admin action records a domain event, each event type
realizes an action, or the one registry (``action_coverage_exemptions.yaml``)
exempts it with a reason. Fails with the list of gaps.

Report: ``python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_coverage``."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from naas_abi.apps.nexus.apps.api.app.services.iam.action_coverage import (
    EXEMPTIONS_FILE,
    event_ontologies,
    module_catalogs,
    platform_coverage,
    published_event_types,
    registered_catalogs,
)
from naas_abi_core.services.iam.action_coverage import Coverage
from naas_abi_core.services.iam.action_types import engine_catalogs

ABI = "http://ontology.naas.ai/abi/"
NEXUS = "http://ontology.naas.ai/nexus/"


@pytest.fixture(scope="module")
def report() -> Coverage:
    return platform_coverage()


def test_every_write_and_admin_action_and_every_event_type_is_covered_or_exempt(
    report: Coverage,
):
    assert report.gaps == (), "\n" + report.summary()


def test_the_gate_reads_every_registered_catalog():
    registered = registered_catalogs()
    services = {c.service for c in registered}
    assert {c.service for c in engine_catalogs()} | {"nexus"} <= services
    # A module of this repository that declares a catalog is checked too.
    assert all(catalog in registered for catalog, _ in module_catalogs())


def test_the_gate_reads_the_engine_and_nexus_event_ontologies():
    names = {path.name for path in event_ontologies()}
    assert {
        "KeyValueEventOntology.ttl",
        "ActionEventOntology.ttl",
        "IAMChangeEventOntology.ttl",
        "AccountEventOntology.ttl",
        "SysadminEventOntology.ttl",
    } <= names


def test_the_gate_checks_the_event_types_published_from_code(report: Coverage):
    published = set(published_event_types())
    assert {f"{NEXUS}CreateWorkspace", f"{ABI}nexus/analytics/AnalyticsEventRecorded"} <= (
        published
    )
    assert published <= set(report.events_checked)


def test_the_generic_records_cover_no_action(report: Coverage):
    """ActionPerformed records every write: were it coverage, the gate would be empty."""
    assert report.events_exempt[f"{ABI}ActionPerformed"]
    assert report.events_exempt[f"{ABI}ActionDenied"]
    assert len(report.actions_covered) < len(report.actions_checked)


def test_a_new_uncovered_action_fails_the_gate(tmp_path: Path):
    """Drop one exemption: the gate names that action."""
    data = yaml.safe_load(EXEMPTIONS_FILE.read_text(encoding="utf-8"))
    del data["actions"]["email"]["DeleteSent"]
    trimmed = tmp_path / "exemptions.yaml"
    trimmed.write_text(yaml.safe_dump(data), encoding="utf-8")
    gaps = platform_coverage(trimmed).gaps
    assert gaps == (
        "action email:DeleteSent (write) names no event type: add one to its "
        "ActionSpec.events, or exempt it with a reason",
    )


def test_the_registry_is_sorted_so_its_diff_reads_well():
    data = yaml.safe_load(EXEMPTIONS_FILE.read_text(encoding="utf-8"))
    actions = data["actions"]
    assert list(actions) == sorted(actions)
    for service, names in actions.items():
        assert list(names) == sorted(names), service
    assert list(data["events"]) == sorted(data["events"])
