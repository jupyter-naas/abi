"""The parts of the platform ontology (#2234) that come from code.

``abi:PlatformOntology`` (``naas_abi/ontologies/modules/PlatformOntology.ttl``) holds
the schema; this writes ``PlatformCatalog.ttl`` beside it, the individuals and links
the code decides, never written by hand:

- one ``abi:Service`` per IAM catalog, the engine's (IAM's own and the kernel
  services') and Nexus's, linked to its action types (``abi:hasAction``, and
  ``abi:isActionOf`` back);
- one ``nexus:Feature`` per ``KNOWN_FEATURE_KEYS``, linked to the actions that also
  need it (``FEATURE_OF``: ``nexus:gatesAction``, ``nexus:requiresFeature`` back);
- one ``abi:BuiltInRole`` subclass per built-in role (``roles.ROLE_LEVELS`` and
  ``builtin.platform_admin``) with the action levels it allows, and the Nexus access
  roles it stands for as its subclasses.

``platform_catalog_test.py`` fails when the committed file is stale, like the action
types (``action_types.py``).

Regenerate: ``python -m naas_abi.apps.nexus.apps.api.app.services.iam.platform_catalog``
(``--check``: exit 1 when stale, writing nothing).
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence

from naas_abi import PLATFORM_ONTOLOGY_FILE
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import FEATURE_OF, NEXUS_CATALOG
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.action_types import (
    ABI,
    action_iri,
    engine_catalogs,
    text_literal,
    write_or_check,
)
from naas_abi_core.services.iam.catalog import LEVELS, ActionCatalog, Level
from rdflib import Literal

NEXUS = "http://ontology.naas.ai/nexus/"
PLATFORM_CATALOG = f"{ABI}PlatformCatalog"
PLATFORM_CATALOG_FILE = PLATFORM_ONTOLOGY_FILE.with_name("PlatformCatalog.ttl")
COMMAND = "python -m naas_abi.apps.nexus.apps.api.app.services.iam.platform_catalog"

# What each built-in role allows: ``roles.ROLE_LEVELS``, and every level for the
# platform admin (``Allow *`` on ``*``).
ROLE_LEVELS: dict[str, tuple[Level, ...]] = {
    **{
        role: tuple(level for level in LEVELS if level in levels)
        for role, levels in roles.ROLE_LEVELS.items()
    },
    roles.PLATFORM_ADMIN: LEVELS,
}
# The Nexus access roles (NexusPlatformOntology) a built-in role is attached as: at a
# workspace, at an organization (which has no viewers), or at the platform.
NEXUS_ROLES: dict[str, tuple[str, ...]] = {
    roles.VIEWER: ("WorkspaceViewerRole",),
    roles.MEMBER: ("WorkspaceMemberRole", "OrganizationMemberRole"),
    roles.ADMIN: ("WorkspaceAdminRole", "OrganizationAdminRole"),
    roles.OWNER: ("WorkspaceOwnerRole", "OrganizationOwnerRole"),
    roles.PLATFORM_ADMIN: ("PlatformSuperadminRole",),
}


def service_iri(service: str) -> str:
    return f"{ABI}service/{service}"


def feature_iri(key: str) -> str:
    return f"{NEXUS}feature/{key}"


def role_iri(policy: str) -> str:
    """``builtin.viewer`` -> ``abi:BuiltInViewerRole``."""
    name = "".join(part.capitalize() for part in policy.removeprefix("builtin.").split("_"))
    return f"{ABI}BuiltIn{name}Role"


def platform_catalogs() -> tuple[ActionCatalog, ...]:
    """Every catalog the platform registers: the engine's and Nexus's, by service."""
    return tuple(sorted((*engine_catalogs(), NEXUS_CATALOG), key=lambda c: c.service))


def _string(value: str) -> str:
    return Literal(value).n3()


def _and(words: Sequence[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _iris(iris: Iterable[str]) -> str:
    return " ,\n        ".join(f"<{iri}>" for iri in iris)


def _block(subject: str, pairs: Iterable[tuple[str, str]]) -> str:
    """One Turtle statement: ``subject`` and its ``(predicate, object)`` pairs."""
    return f"{subject} " + " ;\n    ".join(f"{p} {o}" for p, o in pairs) + " ."


def _service(catalog: ActionCatalog) -> str:
    actions = [action_iri(catalog.service, a) for a in sorted(a.name for a in catalog.actions)]
    service = service_iri(catalog.service)
    kind = "Nexus" if catalog is NEXUS_CATALOG else "a kernel service of the engine"
    count = f"{len(actions)} action{'' if len(actions) == 1 else 's'}"
    definition = (
        f"The {catalog.service} service of the ABI platform ({kind}): the publisher of "
        f"the {catalog.service} IAM action catalog, {count}."
    )
    block = _block(
        f"<{service}>",
        [
            ("a", "owl:NamedIndividual , abi:Service"),
            ("rdfs:label", text_literal(catalog.service)),
            ("skos:definition", text_literal(definition)),
            ("abi:hasAction", _iris(actions)),
        ],
    )
    links = "\n".join(f"<{action}> abi:isActionOf <{service}> ." for action in actions)
    return f"{block}\n\n{links}\n"


def _feature(key: str, actions: Sequence[str]) -> str:
    gated = (
        f"actions that also need it: {len(actions)}"
        if actions
        else "no action needs it besides nexus:UseFeature itself"
    )
    iris = [action_iri(NEXUS_CATALOG.service, a) for a in actions]
    pairs = [
        ("a", "owl:NamedIndividual , nexus:Feature"),
        ("rdfs:label", text_literal(key)),
        (
            "skos:definition",
            text_literal(
                f"The {key} feature of Nexus (IAM resource feature/{key}): whoever uses it "
                f"needs nexus:UseFeature on it; {gated}."
            ),
        ),
        ("nexus:featureKey", _string(key)),
    ]
    if not iris:
        return _block(f"<{feature_iri(key)}>", pairs) + "\n"
    block = _block(f"<{feature_iri(key)}>", [*pairs, ("nexus:gatesAction", _iris(iris))])
    links = "\n".join(f"<{i}> nexus:requiresFeature <{feature_iri(key)}> ." for i in iris)
    return f"{block}\n\n{links}\n"


def _role(policy: str, levels: Sequence[str], nexus_roles: Sequence[str]) -> str:
    name = policy.removeprefix("builtin.").replace("_", " ")
    where = (
        "at the platform, attached without scope"
        if policy == roles.PLATFORM_ADMIN
        else "wherever it is attached (a workspace or an organization)"
    )
    example = f"{policy} attached as " + _and([f"nexus:{n}" for n in nexus_roles])
    block = _block(
        f"<{role_iri(policy)}>",
        [
            ("a", "owl:Class"),
            (
                "rdfs:subClassOf",
                "abi:BuiltInRole ,\n        [ a owl:Restriction ; owl:onProperty abi:inheresIn ; "
                "owl:allValuesFrom abi:Person ]",
            ),
            ("rdfs:label", text_literal(f"built-in {name} role")),
            (
                "skos:definition",
                text_literal(
                    f"The role the built-in IAM policy {policy} grants {where}: the "
                    f"{_and(levels)} actions."
                ),
            ),
            ("skos:example", text_literal(example)),
            ("abi:iamPolicy", _string(policy)),
            ("abi:allowsActionLevel", " , ".join(_string(level) for level in levels)),
        ],
    )
    subclasses = [f"nexus:{n} rdfs:subClassOf <{role_iri(policy)}> ." for n in nexus_roles]
    return "\n".join([block, *subclasses]) + "\n"


def render_platform_catalog(
    catalogs: Iterable[ActionCatalog],
    features: Sequence[str],
    feature_of: Mapping[str, str],
) -> str:
    """The Turtle of the services, features and built-in roles, stable whatever the
    order of ``catalogs`` and ``feature_of``."""
    header = f"""# Generated from the code by `{COMMAND}`.
# Do not edit: a test fails when this file is stale.
# Decision: #2234 (the platform ontology); docs/adr/20261209_activity_permissions_bridge.md.

@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix dc: <http://purl.org/dc/terms/> .
@prefix abi: <{ABI}> .
@prefix nexus: <{NEXUS}> .

<{PLATFORM_CATALOG}> a owl:Ontology ;
  dc:title {text_literal("Platform Catalog")} ;
  dc:description {
        text_literal(
            "The services of the ABI platform and their IAM actions, the Nexus "
            "features and the actions they gate, and the built-in roles with the "
            "action levels they allow. Generated from the code; part of abi:PlatformOntology."
        )
    } ;
  dc:license <https://creativecommons.org/licenses/by/4.0/> ;
  owl:imports <{ABI}PlatformOntology> ;
  abi:pythonPackage {_string("naas_abi")} ;
  abi:ontologyResource {_string("ontologies/modules/PlatformCatalog.ttl")} ;
  abi:pythonResource {_string("ontologies/modules/PlatformCatalog.py")} .
"""
    ordered = sorted(catalogs, key=lambda c: c.service)
    sections = [header, f"# Services: {len(ordered)}.\n"]
    sections += [_service(catalog) for catalog in ordered]
    sections.append(f"# Features: {len(features)}.\n")
    sections += [
        _feature(key, sorted(a for a, f in feature_of.items() if f == key)) for key in features
    ]
    sections.append(f"# Built-in roles: {len(ROLE_LEVELS)}.\n")
    sections += [
        _role(policy, levels, NEXUS_ROLES[policy]) for policy, levels in ROLE_LEVELS.items()
    ]
    return "\n".join(sections)


def render() -> str:
    return render_platform_catalog(platform_catalogs(), KNOWN_FEATURE_KEYS, FEATURE_OF)


def main(argv: Sequence[str] | None = None) -> int:
    return write_or_check(PLATFORM_CATALOG_FILE, render(), sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
