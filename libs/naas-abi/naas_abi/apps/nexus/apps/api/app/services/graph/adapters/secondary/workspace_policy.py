"""A workspace's view of the knowledge graphs, for each request.

Graph rights are IAM's (``graph_placements``, and the Graphs part of the workspace's
offer, ``iam/given_graphs``). This module resolves which graphs a workspace offers its
members: its own (IAM placed them in it), the ones its offer gives it (its organization's
shared ones included), and, when it reads the whole catalog, every graph of the catalog; each narrowed to what the kernel lets the
signed-in user read and write.
"""

from __future__ import annotations

import asyncio
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.access import GraphAccessScope
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.nexus_catalog import (
    NexusCatalogStore,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.graph_policy_config import (
    NEXUS_GRAPH,
    PLATFORM_GRAPH,
    SCHEMA_GRAPH,
    WorkspaceGraphPolicyConfig,
    organization_graph,
    without_system_graphs,
    workspace_graph,
)
from naas_abi.ontologies.modules.NexusPlatformOntology import KnowledgeGraph
from sqlalchemy.ext.asyncio import AsyncSession


def config_for_workspace(
    settings: Any, organization_slug: str, workspace_slug: str
) -> WorkspaceGraphPolicyConfig:
    # Match BOTH identities; equal workspace slugs in different organizations
    # must not accidentally inherit the first organization's grants.
    matches = [
        ws
        for org in (getattr(settings, "organizations", None) or [])
        if org.slug == organization_slug
        for ws in (getattr(org, "workspaces", None) or [])
        if ws.slug == workspace_slug
    ]
    if len(matches) > 1:
        raise GraphAccessError("Ambiguous workspace graph configuration")
    if not matches:
        return WorkspaceGraphPolicyConfig()
    return WorkspaceGraphPolicyConfig.model_validate(
        getattr(matches[0], "graphs", WorkspaceGraphPolicyConfig()).model_dump()
    )


def _every_graph(store: Any) -> set[str]:
    """Stored graphs and registered empty graphs, Nexus's own included. Read as Nexus:
    it is the whole catalog, whoever asks for it."""
    catalog = NexusCatalogStore(store)
    graphs = {str(uri) for uri in catalog.list_graphs()}
    for row in catalog.query(
        f"SELECT DISTINCT ?g WHERE {{ GRAPH <{NEXUS_GRAPH}> {{ "
        f"?g a <{KnowledgeGraph._class_uri}> . FILTER(isIRI(?g)) }} }}"
    ):
        graphs.add(str(row.g))
    return graphs


def catalog_graphs(store: Any) -> set[str]:
    """The graphs a workspace may be given: every graph but Nexus's own (the application
    catalog, the identity graph, the platform's graphs: ``is_nexus_system_graph``)."""
    return without_system_graphs(_every_graph(store))


# The scope Platform Settings reads the graphs in: no workspace's, the whole catalog's.
PLATFORM_SCOPE = "platform"


def platform_scope(store: Any) -> GraphAccessScope:
    """Every graph of the catalog and the platform graph (#2235), read only. For platform
    administrators alone: the caller authorizes them first (``require_superadmin``); the
    kernel still decides every call as them.

    Not the organizations' graphs nor the workspaces': the platform graph holds what each of them says, and
    listing them would count every person and workspace again."""
    graphs = _every_graph(store)
    readable = without_system_graphs(graphs) | (graphs & {PLATFORM_GRAPH})
    return GraphAccessScope(PLATFORM_SCOPE, frozenset(readable), frozenset())


def organization_scope(organization_id: str, *, user: Any) -> GraphAccessScope:
    """The organization's graph (#2235) alone, read only, when IAM lets ``user`` read it:
    what Organization Settings › Knowledge graph shows."""
    graph = organization_graph(organization_id)
    return GraphAccessScope(
        f"organization:{organization_id}",
        frozenset(graph_iam.allowed("Query", [graph], user=user)),
        frozenset(),
    )


def person_scope(*, user: Any) -> GraphAccessScope:
    """The graphs of ``user`` alone (#2347), read only, those IAM lets them read: what
    Account › My graphs shows, whichever workspaces they belong to."""
    return GraphAccessScope(
        f"person:{AUTHZ.user_id(user)}",
        frozenset(graph_iam.allowed("Query", graph_iam.own_graphs(user), user=user)),
        frozenset(),
    )


def build_scope(
    workspace_id: str,
    config: WorkspaceGraphPolicyConfig,
    *,
    user: Any,
    owned: set[str],
    catalog: set[str],
    container: str | None,
    administers: bool = False,
) -> GraphAccessScope:
    """The workspace's view for ``user``: what it offers, narrowed to what IAM
    lets the user read, and to write. What it does not offer but shows: the graph about the
    user (#2236), which IAM lets them alone read, and, with ``administers``, the one about
    the workspace (#2235), its admins'."""
    owned = owned if config.include_owned else set()
    offered = (catalog if config.read_all else set()) | set(config.read) | set(config.write) | owned
    # What its organization shares with all its workspaces: read, never written here.
    offered |= set(config.organization)
    offered = without_system_graphs(offered)
    about = {workspace_graph(workspace_id)} if administers else set()
    about.update(graph_iam.own_graphs(user))
    readable = graph_iam.allowed("Query", offered | about, user=user)
    # The schema graph is read-only whatever IAM would say; sharing never writes it.
    every = catalog if config.read_all and config.write_all else set()
    writing = without_system_graphs((every | set(config.write) | owned) - {SCHEMA_GRAPH}) & readable
    writable = graph_iam.allowed("Insert", writing, user=user)
    can_create = container is not None and graph_iam.may_create(container, user=user)
    return GraphAccessScope(workspace_id, frozenset(readable), frozenset(writable), can_create)


async def graph_config(
    db: AsyncSession, workspace_id: str, container: str | None
) -> WorkspaceGraphPolicyConfig:
    """What the workspace's offer says of its graphs (``given_graphs.config_of``); for a
    workspace whose access policy is no allow-list yet, its saved assignments."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import given_graphs
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.resource_access_postgres import (
        load_resource_policy,
    )

    offer = await AUTHZ.offer_of(container) if container else None
    if offer is not None:
        return given_graphs.config_of(offer)
    saved = await load_resource_policy(db, workspace_id, "graphs")
    return WorkspaceGraphPolicyConfig.model_validate(saved.data)


async def load_workspace_scope(
    db: AsyncSession,
    store: Any,
    workspace_id: str,
    user: Any,
) -> GraphAccessScope:
    container = await AUTHZ.container_of(workspace_id)
    config = await graph_config(db, workspace_id, container)
    # The right now: IAM's grant on the graph follows the admins at the next sync
    # (``PlatformGraphAccessPort``), and one removed a second ago is to lose it at once.
    administers = await AUTHZ.allowed("UpdateWorkspace", user=user, workspace=workspace_id)

    def resolve() -> GraphAccessScope:
        owned = graph_iam.owned_by(workspace_id)
        catalog = catalog_graphs(store) if config.read_all else set()
        return build_scope(
            workspace_id,
            config,
            user=user,
            owned=owned,
            catalog=catalog,
            container=container,
            administers=administers,
        )

    return await asyncio.to_thread(resolve)


def catalog_inventory(
    store: Any,
    settings: Any,
    policies: dict[str, WorkspaceGraphPolicyConfig] | None = None,
) -> list[dict[str, object]]:
    """Metadata only; caller must be a platform administrator, not a workspace member."""
    graphs = catalog_graphs(store)
    owners: dict[str, list[str]] = {}
    for uri, workspace in graph_iam.owners().items():
        owners.setdefault(uri, []).append(workspace)
    grants: dict[str, list[dict[str, str]]] = {}
    if policies is None:
        policies = {
            f"{org.slug}/{ws.slug}": config_for_workspace(settings, org.slug, ws.slug)
            for org in getattr(settings, "organizations", None) or []
            for ws in getattr(org, "workspaces", None) or []
        }
    for workspace, policy in policies.items():
        readable = (graphs if policy.read_all else set()) | set(policy.read) | set(policy.write)
        for uri in readable:
            grants.setdefault(uri, []).append(
                {
                    "workspace": workspace,
                    "access": "write"
                    if uri in policy.write or (policy.write_all and uri != SCHEMA_GRAPH)
                    else "read",
                }
            )
    return [
        {
            "uri": str(uri),
            "owner_workspace_ids": sorted(owners.get(str(uri), [])),
            "grants": grants.get(str(uri), []),
            "unassigned": not owners.get(str(uri)) and not grants.get(str(uri)),
        }
        for uri in sorted(graphs)
    ]
