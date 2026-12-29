"""IAM actions as ontology process types (docs/adr/20261209_activity_permissions_bridge.md).

Every action of a registered catalog is a class
``<http://ontology.naas.ai/abi/action/<service>/<Action>>``, a subclass of
``abi:ActionType`` (``ontologies/modules/ActionOntology.ttl``), a BFO process.
The classes are generated from the catalogs, never written by hand, and
committed: ``ontologies/modules/EngineActionTypes.ttl`` for the engine's
catalogs (IAM's own and the kernel services'), and Nexus's next to its catalog
in naas_abi. ``action_types_test.py`` fails when a committed file is stale.

The event types (``abi:LogProcess`` classes) are linked to the actions they
realize in their own ontologies (``abi:realizesAction``), and the actions to
their event types in code (``ActionSpec.events``); the same test keeps the two
equal.

Regenerate: ``python -m naas_abi_core.services.iam.action_types`` (``--check``:
exit 1 when the committed file is stale, writing nothing).
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from rdflib import Literal

from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec

ABI = "http://ontology.naas.ai/abi/"
ACTION_NAMESPACE = f"{ABI}action/"
PERMISSION_NAMESPACE = f"{ABI}permission/"
ACTION_TYPE = f"{ABI}ActionType"
ACTION_ONTOLOGY = f"{ABI}ActionOntology"
REALIZES_ACTION = f"{ABI}realizesAction"
IAM_ACTION = f"{ABI}iamAction"
ACTION_LEVEL = f"{ABI}actionLevel"

_SERVICES = Path(__file__).resolve().parent.parent
ONTOLOGIES = Path(__file__).resolve().parent / "ontologies" / "modules"
ACTION_ONTOLOGY_FILE = ONTOLOGIES / "ActionOntology.ttl"
ENGINE_ACTION_TYPES_FILE = ONTOLOGIES / "EngineActionTypes.ttl"


@dataclass(frozen=True)
class ActionTypesFile:
    """One committed file of action types: its ontology and where it lives."""

    ontology: str
    title: str
    description: str
    python_package: str
    resource: str
    command: str


ENGINE_FILE = ActionTypesFile(
    ontology=f"{ABI}EngineActionTypes",
    title="Engine Action Types",
    description=(
        "Every action of the engine's IAM catalogs (IAM's own and the kernel "
        "services') as an abi:ActionType subclass. Generated from the catalogs."
    ),
    python_package="naas_abi_core.services.iam",
    resource="ontologies/modules/EngineActionTypes.ttl",
    command="python -m naas_abi_core.services.iam.action_types",
)


def action_iri(service: str, action: str) -> str:
    """The class of an action: ``abi:action/<service>/<Action>``."""
    return f"{ACTION_NAMESPACE}{service}/{action}"


def permission_iri(service: str, action: str) -> str:
    """The permission to run an action, an individual: ``abi:permission/<service>/<Action>``."""
    return f"{PERMISSION_NAMESPACE}{service}/{action}"


def is_permission(iri: str) -> bool:
    return iri.startswith(PERMISSION_NAMESPACE)


def engine_catalogs() -> tuple[ActionCatalog, ...]:
    """The catalogs the engine registers: IAM's own and the kernel services',
    by service."""
    from naas_abi_core.services.iam.iam_catalog import CATALOG as IAM
    from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs

    return tuple(sorted((IAM, *kernel_catalogs()), key=lambda c: c.service))


def event_ontology_files() -> list[Path]:
    """The ontologies of the kernel services' event types
    (``services/<name>/ontologies/modules/*EventOntology.ttl``)."""
    return sorted(_SERVICES.glob("*/ontologies/modules/*EventOntology.ttl"))


def text_literal(value: str) -> str:
    """``value`` as an English Turtle literal (``"..."@en``)."""
    return Literal(value, lang="en").n3()


def _definition(catalog: ActionCatalog, spec: ActionSpec) -> str:
    on = ", ".join(spec.resource_types)
    return (
        f"A run of the IAM action {catalog.qualified(spec.name)}, "
        f"a {spec.level} action on {on}."
    )


def _action_type(catalog: ActionCatalog, spec: ActionSpec) -> str:
    lines = [
        f"<{action_iri(catalog.service, spec.name)}> a owl:Class ;",
        "    rdfs:subClassOf abi:ActionType ;",
        f"    rdfs:label {text_literal(catalog.qualified(spec.name))} ;",
        f"    skos:definition {text_literal(_definition(catalog, spec))} ;",
    ]
    if spec.description:
        lines.append(f"    rdfs:comment {text_literal(spec.description)} ;")
    lines += [
        f"    abi:iamAction {Literal(catalog.qualified(spec.name)).n3()} ;",
        f"    abi:actionLevel {Literal(spec.level).n3()} .",
    ]
    return "\n".join(lines)


def render_action_types(
    catalogs: Iterable[ActionCatalog], file: ActionTypesFile
) -> str:
    """The Turtle of ``catalogs``' action types, stable whatever their order."""
    ordered = sorted(catalogs, key=lambda c: c.service)
    header = f"""# Generated from the IAM action catalogs by `{file.command}`.
# Do not edit: a test fails when this file is stale.
# Decision: docs/adr/20261209_activity_permissions_bridge.md (#1863).

@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix dc: <http://purl.org/dc/terms/> .
@prefix abi: <{ABI}> .

<{file.ontology}> a owl:Ontology ;
  dc:title {text_literal(file.title)} ;
  dc:description {text_literal(file.description)} ;
  dc:license <https://creativecommons.org/licenses/by/4.0/> ;
  owl:imports <{ACTION_ONTOLOGY}> ;
  abi:pythonPackage {Literal(file.python_package).n3()} ;
  abi:ontologyResource {Literal(file.resource).n3()} .
"""
    sections = [header]
    for catalog in ordered:
        actions = sorted(catalog.actions, key=lambda a: a.name)
        sections.append(
            f"# {catalog.service}: "
            f"{len(actions)} action{'' if len(actions) == 1 else 's'}.\n\n"
            + "\n\n".join(_action_type(catalog, a) for a in actions)
            + "\n"
        )
    return "\n".join(sections)


def render_engine_action_types() -> str:
    return render_action_types(engine_catalogs(), ENGINE_FILE)


def write_or_check(path: Path, rendered: str, argv: Sequence[str]) -> int:
    """Write ``rendered`` to ``path``; with ``--check``, write nothing and
    return 1 when ``path`` differs."""
    current = path.read_text(encoding="utf-8") if path.is_file() else None
    if "--check" in argv:
        if current != rendered:
            print(f"{path} is stale")
            return 1
        print(f"{path} is up to date")
        return 0
    if current != rendered:
        path.write_text(rendered, encoding="utf-8")
        print(f"Wrote {path}")
    else:
        print(f"{path} is up to date")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return write_or_check(
        ENGINE_ACTION_TYPES_FILE,
        render_engine_action_types(),
        sys.argv[1:] if argv is None else argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
