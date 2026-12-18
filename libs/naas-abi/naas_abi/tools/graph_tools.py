"""KnowledgeGraphAgent tools for the Nexus Knowledge Graph.

Same data as ``/api/graph`` (``/list``, ``/explorer/overview``,
``/network/search``, ``/discovery/instance-detail``) and ``/api/view/list``,
with the same workspace membership check. Every graph argument is resolved
against ``list_graphs(workspace_id)`` first, so a tool can only read graphs
this workspace lists. There is deliberately no raw SPARQL tool: the triple
store is shared across tenants and a free-form query could read another
workspace's graphs.

The graph open in the explorer arrives as the open feature resource
(kind ``graph``, the graph id or URI), so tools default to it.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool, tool

from naas_abi.agents.feature.context import active_feature_resource_id
from naas_abi.agents.feature.runtime import (
    clip,
    guarded,
    jsonable,
    require_member,
    run,
    run_db,
    tool_context,
)

GRAPH_RESOURCE_KIND = "graph"
# The counts a graph's page shows (``graph-tabs-page``), from the explorer overview.
_GRAPH_COUNTS = ("triples", "instances", "named_individuals", "classes", "relations")
_FEATURE = "Knowledge Graph"
_MAX_NODES = 40


def _service() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.graph.service import GraphService
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry

    try:
        return ServiceRegistry.instance().graph
    except RuntimeError:
        return GraphService()


def _scoped_service(user_id: str, workspace_id: str) -> Any | dict[str, str]:
    """The graph service bound to this caller's workspace scope, as for HTTP.

    ``GraphService`` refuses every read without an access scope. The scope is
    loaded for the caller, as ``workspace_graph_service`` does, so IAM narrows
    the workspace's graphs to what this user may read.
    """
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.workspace_policy import (
        load_workspace_scope,
    )

    service = _service()

    async def _scope(db: Any) -> Any:
        role = await require_member(db, user_id, workspace_id)
        if isinstance(role, dict):
            return role
        return await load_workspace_scope(
            db, service._get_catalog_store(), workspace_id, user_id
        )

    scope = run_db(_scope)
    if isinstance(scope, dict):
        return scope
    scoped = service.for_scope(scope)
    # The tools run their coroutines on a loop of their own (``run``). The graph read
    # model reads through the API's database pool, bound to the API's loop: used from
    # another loop, its connections break. Read the triple store instead.
    scoped.read_model = None
    return scoped


def _workspace_graphs(service: Any, workspace_id: str) -> list[Any]:
    packs = run(service.list_graphs(workspace_id=workspace_id))
    return [graph for pack in packs for graph in pack.graphs]


def _resolve_graph(graph: str, graphs: list[Any]) -> Any | dict[str, str]:
    wanted = (graph or "").strip() or active_feature_resource_id(GRAPH_RESOURCE_KIND)
    if not wanted:
        return {
            "error": "No graph is selected. Pass graph (see list_workspace_graphs)."
        }
    for candidate in graphs:
        if (
            wanted in (candidate.id, candidate.uri)
            or candidate.label.lower() == wanted.lower()
        ):
            return candidate
    return {
        "error": f"Graph not in this workspace: {wanted}. See list_workspace_graphs."
    }


def _node(node: Any) -> dict[str, Any]:
    return {"id": node.id, "label": node.label, "type": node.type}


def graph_tools() -> list[BaseTool]:
    @tool
    def list_workspace_graphs() -> Any:
        """List the knowledge graphs of this workspace, grouped by role.

        Rows: id, uri, label, role. Pass id, uri, or label as `graph` to the
        other tools.
        """
        ctx = tool_context()
        if isinstance(ctx, dict):
            return ctx
        user_id, workspace_id = ctx
        open_graph = active_feature_resource_id(GRAPH_RESOURCE_KIND)

        def _run() -> Any:
            service = _scoped_service(user_id, workspace_id)
            if isinstance(service, dict):
                return service
            packs = run(service.list_graphs(workspace_id=workspace_id))
            return {
                "open_graph": open_graph,
                "packs": [
                    {
                        "role": pack.role_label,
                        "graphs": [
                            {"id": g.id, "uri": g.uri, "label": g.label}
                            for g in pack.graphs
                        ],
                    }
                    for pack in packs
                ],
            }

        return guarded(_FEATURE, _run)

    @tool
    def get_graph_stats(graph: str = "") -> Any:
        """Counts for a graph, as its page shows them (triples, instances,
        named instances, classes, relationships), and its top classes by
        instance count. Omit graph to use the open one."""
        ctx = tool_context()
        if isinstance(ctx, dict):
            return ctx
        user_id, workspace_id = ctx
        wanted = graph

        def _run() -> Any:
            service = _scoped_service(user_id, workspace_id)
            if isinstance(service, dict):
                return service
            target = _resolve_graph(wanted, _workspace_graphs(service, workspace_id))
            if isinstance(target, dict):
                return target
            # The page's own counts (its heading, its Overview), not the legacy KPIs.
            found = run(service.explorer_overview(workspace_id, [target.uri]))
            metrics = next(
                (
                    m
                    for m in found.get("graph_metrics", [])
                    if m.get("uri") == target.uri
                ),
                {},
            )
            head = {
                "graph": {"id": target.id, "uri": target.uri, "label": target.label}
            }
            if metrics.get("pending"):
                return {
                    **head,
                    "pending": True,
                    "note": "The graph is still being counted. Ask again in a moment.",
                }
            # The classes' labels the page shows: the catalog's (their rdfs:label),
            # where the overview has only their local names.
            catalog = run(service.explorer_catalog(workspace_id, [target.uri]))
            labels = {
                c["uri"]: c["label"]
                for c in catalog.get("classes", [])
                if c.get("label")
            }
            top = sorted(
                (
                    {**c, "label": labels.get(c["uri"]) or c["label"]}
                    for c in found.get("classes", [])
                ),
                key=lambda c: (-c["count"], c["label"]),
            )[:20]
            return {
                **head,
                "counts": {key: metrics.get(key) for key in _GRAPH_COUNTS},
                "computed_at": metrics.get("computed_at"),
                "top_classes": [
                    {"label": c["label"], "uri": c["uri"], "count": c["count"]}
                    for c in top
                ],
            }

        return guarded(_FEATURE, _run)

    @tool
    def search_graph(query: str, graph: str = "") -> Any:
        """Search individuals in a graph by label. Returns matching nodes
        (id, label, type) and how many edges connect them. Omit graph to use
        the open one."""
        ctx = tool_context()
        if isinstance(ctx, dict):
            return ctx
        user_id, workspace_id = ctx
        if not (query or "").strip():
            return {"error": "query is required."}
        wanted = graph

        def _run() -> Any:
            service = _scoped_service(user_id, workspace_id)
            if isinstance(service, dict):
                return service
            target = _resolve_graph(wanted, _workspace_graphs(service, workspace_id))
            if isinstance(target, dict):
                return target
            network = run(
                service.search_network(
                    workspace_id=workspace_id,
                    graph_uri=target.uri,
                    search_query=query.strip(),
                    limit=_MAX_NODES,
                )
            )
            return {
                "graph": target.label,
                "nodes": [_node(n) for n in network.nodes[:_MAX_NODES]],
                "edges": len(network.edges),
            }

        return guarded(_FEATURE, _run)

    @tool
    def describe_individual(instance_uri: str, graph: str = "") -> Any:
        """One individual: its class, data properties, and relations.

        instance_uri comes from search_graph node ids. Omit graph to use the
        open one.
        """
        ctx = tool_context()
        if isinstance(ctx, dict):
            return ctx
        user_id, workspace_id = ctx
        wanted = graph

        def _run() -> Any:
            service = _scoped_service(user_id, workspace_id)
            if isinstance(service, dict):
                return service
            target = _resolve_graph(wanted, _workspace_graphs(service, workspace_id))
            if isinstance(target, dict):
                return target
            detail = run(
                service.discover_instance_detail(
                    workspace_id=workspace_id,
                    graph_uris=[target.uri],
                    instance_uri=instance_uri.strip(),
                )
            )
            out = jsonable(detail)
            out["relations"] = out.get("relations", [])[:40]
            out["data_properties"] = out.get("data_properties", [])[:40]
            return out

        return guarded(_FEATURE, _run)

    @tool
    def list_graph_views() -> Any:
        """Saved graph views visible to the user in this workspace (id, name,
        folder, graphs)."""
        ctx = tool_context()
        if isinstance(ctx, dict):
            return ctx
        user_id, workspace_id = ctx

        async def _run(db: Any) -> Any:
            from naas_abi.apps.nexus.apps.api.app.services.view.service import (
                ViewService,
            )

            role = await require_member(db, user_id, workspace_id)
            if isinstance(role, dict):
                return role
            views = await ViewService(db=db).list_views(workspace_id, user_id=user_id)
            return {
                "total": len(views),
                "views": [
                    {
                        key: clip(value, 200)
                        if isinstance(value, str)
                        else jsonable(value)
                        for key, value in view.items()
                        if key
                        in {
                            "id",
                            "name",
                            "path",
                            "description",
                            "graph_id",
                            "graph_uri",
                            "visibility",
                        }
                    }
                    for view in views[:60]
                ],
            }

        return guarded(_FEATURE, lambda: run_db(_run))

    return [
        list_workspace_graphs,
        get_graph_stats,
        search_graph,
        describe_individual,
        list_graph_views,
    ]
