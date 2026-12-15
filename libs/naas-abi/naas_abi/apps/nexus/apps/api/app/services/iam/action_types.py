"""The ``nexus`` catalog's actions as ontology process types.

Each action is a class ``<http://ontology.naas.ai/abi/action/nexus/<Action>>``, a
subclass of core's ``abi:ActionType``, generated like the engine's
(``naas_abi_core.services.iam.action_types``, ADR
docs/adr/20261209_activity_permissions_bridge.md) into
``ontologies/modules/NexusActionTypes.ttl``. ``action_types_test.py`` fails when
that file is stale, and when the event types Nexus defines
(``nexus_event_ontology_files``) and the catalog's ``events`` disagree.

Regenerate: ``python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_types``
(``--check``: exit 1 when stale, writing nothing).
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi_core.services.iam.action_types import (
    ABI,
    ActionTypesFile,
    render_action_types,
    write_or_check,
)

NEXUS_ACTION_TYPES_FILE = (
    Path(__file__).resolve().parent / "ontologies" / "modules" / "NexusActionTypes.ttl"
)
_SERVICES = Path(__file__).resolve().parent.parent

NEXUS_FILE = ActionTypesFile(
    ontology=f"{ABI}NexusActionTypes",
    title="Nexus Action Types",
    description=(
        "Every action of the nexus IAM catalog as an abi:ActionType subclass. "
        "Generated from the catalog."
    ),
    python_package="naas_abi.apps.nexus.apps.api.app.services.iam",
    resource="ontologies/modules/NexusActionTypes.ttl",
    command="python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_types",
)


def nexus_event_ontology_files() -> list[Path]:
    """The ontologies of Nexus's own event types
    (``services/<name>/ontologies/modules/*EventOntology.ttl``): those whose types
    realize ``nexus`` actions (``abi:realizesAction``), named back by the catalog's
    ``events`` (#1866)."""
    return sorted(_SERVICES.glob("*/ontologies/modules/*EventOntology.ttl"))


def render_nexus_action_types() -> str:
    return render_action_types((NEXUS_CATALOG,), NEXUS_FILE)


def main(argv: Sequence[str] | None = None) -> int:
    return write_or_check(
        NEXUS_ACTION_TYPES_FILE,
        render_nexus_action_types(),
        sys.argv[1:] if argv is None else argv,
    )


if __name__ == "__main__":
    raise SystemExit(main())
