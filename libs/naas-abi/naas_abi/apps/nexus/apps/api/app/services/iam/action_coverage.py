"""The platform's coverage gate (#1867, S5 of
docs/adr/20261209_activity_permissions_bridge.md): every registered catalog,
every loaded event ontology, and the one registry of exemptions
(``action_coverage_exemptions.yaml``, beside this file).

Collected here because only naas_abi reaches every catalog: the engine's (IAM's
own, the kernel services', ``module``), Nexus's ``nexus``, and the catalogs the
modules of this repository declare (``iam_catalog.yaml``). The rules are core's
(``naas_abi_core.services.iam.action_coverage``). ``action_coverage_test.py``
fails with the list of gaps.

Report: ``python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_coverage``
(the counts, the exemptions by reason and the gaps; exit 1 on a gap).
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Sequence
from pathlib import Path

from naas_abi.apps.nexus.apps.api.app.services.iam.action_types import (
    nexus_event_ontology_files,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi_core.services.iam.action_coverage import (
    Coverage,
    Exemptions,
    coverage,
    find_module_catalogs,
)
from naas_abi_core.services.iam.action_types import engine_catalogs, event_ontology_files
from naas_abi_core.services.iam.catalog import ActionCatalog
from rdflib import Graph

EXEMPTIONS_FILE = Path(__file__).resolve().parent / "action_coverage_exemptions.yaml"
# The packages whose modules may declare a catalog, when installed.
MODULE_PACKAGES = ("naas_abi", "naas_abi_marketplace")


def _package_directories(names: Sequence[str]) -> dict[str, list[Path]]:
    found: dict[str, list[Path]] = {}
    for name in names:
        spec = importlib.util.find_spec(name)
        if spec is None or not spec.submodule_search_locations:
            continue
        found[name] = [Path(p) for p in spec.submodule_search_locations if Path(p).is_dir()]
    return found


def module_catalogs() -> list[tuple[ActionCatalog, list[Path]]]:
    """The catalogs this repository's modules declare, with their event ontologies."""
    return find_module_catalogs(_package_directories(MODULE_PACKAGES))


def registered_catalogs() -> tuple[ActionCatalog, ...]:
    """Every catalog the platform registers: the engine's, Nexus's, the modules'."""
    modules = tuple(catalog for catalog, _ in module_catalogs())
    return (*engine_catalogs(), NEXUS_CATALOG, *modules)


def event_ontologies() -> list[Path]:
    """Every event ontology the platform loads: the kernel services', Nexus's,
    the modules'."""
    found = [*event_ontology_files(), *nexus_event_ontology_files()]
    for _, files in module_catalogs():
        found += files
    return sorted(set(found))


def published_event_types() -> tuple[str, ...]:
    """The event types published from code with no ``abi:LogProcess`` class in an
    event ontology: Nexus's identity and access events (their classes are
    ``nexus:IdentityAndAccessProcess`` subclasses of NexusPlatformOntology) and
    the frontend tracker's analytics event. A new one is added here."""
    from naas_abi.apps.nexus.apps.api.app.services.analytics.ontologies.AnalyticsEventOntology import (  # noqa: E501
        AnalyticsEventRecorded,
    )
    from naas_abi.apps.nexus.apps.api.app.services.identity_events.events import (
        EVENT_CLASSES,
    )

    return tuple(
        sorted(
            {str(kind._class_uri) for kind in EVENT_CLASSES.values()}
            | {str(AnalyticsEventRecorded._class_uri)}
        )
    )


def platform_coverage(exemptions_file: Path = EXEMPTIONS_FILE) -> Coverage:
    graph = Graph()
    for path in event_ontologies():
        graph.parse(path, format="turtle")
    return coverage(
        registered_catalogs(),
        graph,
        Exemptions.load(exemptions_file),
        published=published_event_types(),
    )


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    report = platform_coverage()
    print(report.summary())
    return 1 if report.gaps else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
