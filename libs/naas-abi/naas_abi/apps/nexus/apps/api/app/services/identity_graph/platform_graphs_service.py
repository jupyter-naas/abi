"""Keeps the platform's graphs (``platform_graphs``) and each person's (``person_graphs``)
in the store, their readers and their records."""

from __future__ import annotations

import asyncio
import logging
from functools import lru_cache

from naas_abi.apps.nexus.apps.api.app.services.identity_graph.inputs import inputs_digest
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.person_graphs import (
    PeopleSnapshots,
    PersonGraphBuilder,
    person_graph,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs import (
    PlatformGraphBuilder,
    platform_graphs,
    scoped,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_terms import (
    ontologies_digest,
    platform_ontologies,
    terms_of,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_vocabulary import (
    platform_vocabulary,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityGraphStorePort,
    IdentitySnapshot,
    PersonAccessPort,
    PlatformGraph,
    PlatformGraphAccessPort,
    PlatformGraphCatalogPort,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import graph_version
from naas_abi.apps.nexus.graph_policy_config import PLATFORM_GRAPH

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _vocabulary_version() -> tuple[int, int]:
    return graph_version(platform_vocabulary())


class PlatformGraphsService:
    """Keeps the platform's graphs from the identity graph's snapshot. A graph built from
    the same is not built again: a change in one workspace builds and writes its graph, its
    organization's and the platform's, whatever the number of the others."""

    def __init__(
        self,
        store: IdentityGraphStorePort,
        access: PlatformGraphAccessPort,
        catalog: PlatformGraphCatalogPort,
        people: PersonAccessPort | None = None,
    ) -> None:
        self._store = store
        self._access = access
        self._catalog = catalog
        # Whose graphs are kept too (#2236): none when nobody says what each may do.
        self._people = people

    async def sync(self, snapshot: IdentitySnapshot) -> None:
        access = await self._people.access(snapshot) if self._people is not None else []
        graphs = [*platform_graphs(snapshot), *map(person_graph, access)]
        people = PeopleSnapshots(snapshot)
        stored = await asyncio.to_thread(self._store.signatures, PLATFORM_GRAPH)
        wanted = {g.uri for g in graphs}
        gone = sorted(set(stored) - wanted)
        foreign = await self._access.foreign([*wanted, *gone])
        for uri in sorted(foreign):
            logger.error(
                "The graph %s was made in a workspace: the platform's graph of that name is "
                "not written. Move or delete it.",
                uri,
            )
        graphs = [g for g in graphs if g.uri not in foreign]

        def write() -> list[str]:
            written = [
                str(g.uri) for g in graphs if self._written(g, snapshot, people, stored.get(g.uri))
            ]
            for uri in gone:
                if uri not in foreign:
                    self._store.drop_graph(uri)
            return written

        written = await asyncio.to_thread(write)
        await self._access.allow(graphs)
        await self._catalog.record(graphs, written)

    def _written(
        self,
        graph: PlatformGraph,
        snapshot: IdentitySnapshot,
        people: PeopleSnapshots,
        was: str | None,
    ) -> bool:
        """Write ``graph`` unless it was built (``was``) from the same inputs."""
        person = graph.person
        if person is not None:
            says = people.of(person)
        else:
            says = scoped(snapshot, graph.organization_id, graph.workspace_id)
        others = () if person is None else (person,)
        digest = inputs_digest(says, _vocabulary_version(), ontologies_digest(), *others)
        if digest == was:
            return False
        builder = PlatformGraphBuilder(says) if person is None else PersonGraphBuilder(says, person)
        content = builder.build()
        content += terms_of(content, platform_ontologies())
        self._store.replace_graph(graph.uri, content, digest)
        return True
