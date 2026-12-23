"""The graph read model's ontology source (``IOntologySource``): the ontologies as the
modules, the schema graph and the registry list them (``list_ontology_files_live``), and
each one's counts, computed from its graph the way the web's dictionary counts them
(``build_workspace_dictionary`` on that one file).

Blocking calls: the read model runs them off the loop, each listing on a loop of its
own thread.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    GraphStats,
    IOntologySource,
    OntologyRecord,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyFileItemData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import (
    is_remote_id,
    parse_remote_id,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyRegistry

COVERAGE = ("label", "definition", "example")


def ontology_counts(path: str, graph: Any) -> dict[str, Any]:
    """Declarations of one file (its ``owl:Ontology`` included) by kind, and how many
    carry a label, a definition and an example in it: the web's "Unique types" and
    coverage (``ontology-dashboard.ts``, ``dashboardCoverage``)."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_dictionary import (
        build_workspace_dictionary,
    )

    terms = build_workspace_dictionary([({"path": path}, graph)], include_ontologies=True)
    by_kind: dict[str, int] = {}
    present = dict.fromkeys(COVERAGE, 0)
    for term in terms:
        by_kind[term["type"]] = by_kind.get(term["type"], 0) + 1
        for field in COVERAGE:
            if path in (term.get("metadata") or {}).get(field, []):
                present[field] += 1
    total = len(terms)
    ratios = [present[field] / total for field in COVERAGE] if total else []
    return {
        "types": total,
        "by_kind": by_kind,
        **present,
        "coverage": sum(ratios) / len(ratios) if ratios else None,
    }


def module_key(path: str) -> str:
    """The raw module name the live listing matches a seed with: a remote module's id,
    else the folder above ``ontologies/`` (``list_ontology_files_live``)."""
    remote = parse_remote_id(path)
    if remote is not None:
        return remote[0]
    parts = path.split("/")
    try:
        idx = parts.index("ontologies")
        return parts[idx - 1] if idx > 0 else ""
    except ValueError:
        return parts[0] if parts else ""


def _record(item: OntologyFileItemData, registry: OntologyRegistry | None) -> OntologyRecord:
    source = getattr(item, "source", "module") or "module"
    created = None
    if source == "workspace" and registry is not None:
        created = registry.get(item.path)
    return OntologyRecord(
        path=item.path,
        name=item.name,
        module_name=item.module_name,
        source=source,
        module_key=module_key(item.path) if source != "workspace" else "",
        iri=item.iri,
        label=created.label if created else item.name,
        description=item.description,
        file_path=item.path if source == "module" and not is_remote_id(item.path) else None,
        workspace_id=item.workspace_id,
        creator=created.creator if created else None,
        license=item.license,
        contributors=tuple(item.contributors or ()),
        imports=tuple(item.imports or ()),
        date=item.date,
        created_at=_aware(created.created) if created else None,
        updated_at=_aware(created.updated or created.created) if created else None,
    )


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class OntologyListingSource(IOntologySource):
    """Over the ontology service (``service``: an ``OntologyService``) and the raw
    registry (never the projecting one: reading it projects nothing)."""

    def __init__(self, service: Any, registry: OntologyRegistry | None = None) -> None:
        self._service = service
        self._registry = registry

    def _listing(self) -> list[OntologyFileItemData]:
        return asyncio.run(self._service.list_ontology_files_live(None))

    def ontologies(self) -> list[OntologyRecord]:
        return [_record(item, self._registry) for item in self._listing()]

    def ontology(self, path: str) -> OntologyRecord | None:
        if self._registry is not None:
            created = self._registry.get(path)
            if created is not None:
                return OntologyRecord(
                    path=created.iri,
                    name=created.label,
                    module_name="Workspace",
                    source="workspace",
                    iri=created.iri,
                    label=created.label,
                    description=created.description,
                    workspace_id=created.workspace_id,
                    creator=created.creator,
                    contributors=(created.creator,) if created.creator else (),
                    date=(created.updated or created.created).date().isoformat(),
                    created_at=_aware(created.created),
                    updated_at=_aware(created.updated or created.created),
                )
        return next((r for r in self.ontologies() if r.path == path), None)

    def modified_at(self, record: OntologyRecord) -> datetime | None:
        if record.file_path:
            from naas_abi.apps.nexus.apps.api.app.services.ontology.service import (
                _is_platform_ontology_file,
                _platform_ontology_files,
            )

            # The platform ontology is counted whole (#2234): it changes with any of its files.
            files = (
                _platform_ontology_files()
                if _is_platform_ontology_file(record.file_path)
                else [record.file_path]
            )
            try:
                return datetime.fromtimestamp(max(os.stat(f).st_mtime for f in files), UTC)
            except OSError:
                return None
        return record.updated_at

    def stats(self, path: str) -> GraphStats:
        from naas_abi.apps.nexus.apps.api.app.services.ontology.service import (
            _load_ontology_graph,
        )

        now = datetime.now(UTC)
        counts = ontology_counts(path, _load_ontology_graph(path))
        return GraphStats(
            subject=path,
            kind="ontology",
            computed_at=now,
            triples=None,
            classes=counts["by_kind"].get("entity", 0),
            labeled=counts["label"],
            data=counts,
        )


__all__ = ["OntologyListingSource", "module_key", "ontology_counts"]
