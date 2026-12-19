from naas_abi.agents.feature import (
    FEATURE_RECURSION_LIMIT,
    build_feature_agent,
    configured_feature_model,
    feature_handoff_intents,
    feature_system_prompt,
)
from naas_abi_core.services.agent.IntentAgent import (
    AgentConfiguration,
    AgentSharedState,
    Intent,
    IntentAgent,
)

_WEB = "naas_abi/apps/nexus/apps/web/src"
_API = "naas_abi/apps/nexus/apps/api/app"

GRAPH_CODE_MAP = f"""Web (route graph/explorer, the Knowledge Graph page):
- {_WEB}/components/graph/explorer/explorer-page.tsx: the page, its menu bar, and the open graph it hands to this pane.
- {_WEB}/components/graph/explorer/knowledge-graph-page.tsx: the page's URL state; the graphs as a database (graphs-database.tsx: Gallery and Table, each graph's logo from graph-logo.tsx) and the instances table (instances-table.tsx).
- {_WEB}/components/graph/explorer/graph-tabs-page.tsx and {_WEB}/lib/graph-explorer-page.ts: one graph's tabs (Overview, Instances, Details) and its heading (logo).
- {_WEB}/components/graph/explorer/graph-explore-mode.tsx, graph-clusters-mode.tsx and {_WEB}/lib/graph-exploration.ts: the Instances tab's views (Explore, Clusters; Paths and Timeline planned) and their budgets.
- {_WEB}/components/graph/explorer/graph-individual-page.tsx: an individual's page (Type, Graph, data properties, relationships; Save changes, Remove instance).
- {_WEB}/components/graph/explorer/explorer-sidebar.tsx and composer-sidebar.tsx, in {_WEB}/components/shell/sidebar/knowledge-graph-section.tsx: graph, class and search pickers; saved views.
- {_WEB}/lib/graph-explorer.ts and {_WEB}/stores/graph-explorer.ts: the explorer's URL scope and its graph catalog.
- {_WEB}/app/workspace/[workspaceId]/graph/explore-next/page.tsx (route graph/composer), {_WEB}/components/graph/explore/ExploreWorkbench.tsx and {_WEB}/lib/graph-query/explore-state.ts, columns.ts, filters.ts, paths.ts: the Composer, a query workbench whose queries are saved as views.
- {_WEB}/app/workspace/[workspaceId]/graph/create-graph/page.tsx, create-individual/page.tsx, import/page.tsx, export/page.tsx.
- {_WEB}/lib/triples-export.ts and {_WEB}/stores/graph-export.ts: Turtle export and export toasts.
API:
- {_API}/services/graph/adapters/primary/graph__primary_adapter__FastAPI.py: /api/graph routes (explorer/catalog, overview, recount, instances, network, neighbors; list, create, update, clear, delete, logo, nodes and their properties, kpis, export, analyze, import, query, columns, search, discovery/*).
- {_API}/services/graph/service.py: GraphService (list_graphs per workspace, KPIs, the explorer's reads, search, import/export).
- {_API}/services/graph_read_model/service.py: the graph catalog's read model (the counts and the search the explorer reads).
- {_API}/services/graph/graph__schema.py: GraphInfoData, GraphKpisData, GraphOverviewData, discovery dataclasses.
- {_API}/services/graph/query/compiler.py, sparql_safe.py, guards.py: the Composer's query compiler and SPARQL safety guards.
- {_API}/services/graph/discovery_triples_export.py: triples export for discovery selections.
- {_API}/services/view/service.py and {_API}/api/endpoints/view.py: saved graph views (/api/view).
Engine: naas_abi_core/services/triple_store/ (TripleStoreService, TripleStorePorts, adaptors for Fuseki, Oxigraph, filesystem).
Agent: naas_abi/agents/KnowledgeGraphAgent.py and naas_abi/tools/graph_tools.py."""

GRAPH_CAPABILITIES = """- See the workspace's graphs as a database (Gallery or Table, with each graph's logo); narrow them from the sidebar by graph, by class (grouped by BFO bucket or as a hierarchy) or by search.
- Open a graph: Overview (triples, individuals, relationships, classes, its composition by BFO bucket), Instances (Explore a subgraph step by step, Clusters of its classes, or a Table or Gallery with Export), Details (its own fields). Change its logo from its heading (an upload, a URL or a storage path).
- Open an individual's page: its Type, graph, data properties and relationships; edit them and Save changes, or Remove instance.
- Query the graphs in the Composer (columns, filters, facets) and save the queries as views in folders.
- Create or edit a graph (label, description, role, access), create individuals, import a file into a graph (analyze first), export a graph or a selection as Turtle.
- Feature flag `graph` (owners and admins by default). Every graph is scoped to the workspace."""

_HANDOFF_PHRASES = (
    "show my knowledge graph",
    "search the knowledge graph",
    "how many individuals in the graph",
    "export the graph",
    "import data into the graph",
    "explore the knowledge graph",
    "montre mon graphe de connaissances",
    "cherche dans le graphe",
    "combien d'individus dans le graphe",
    "exporter le graphe",
)


class KnowledgeGraphAgent(IntentAgent):
    """Office agent for the Nexus Knowledge Graph.

    Run: LOG_LEVEL=DEBUG uv run abi chat naas_abi KnowledgeGraphAgent
    """

    name: str = "Knowledge Graph"
    description: str = (
        "Office agent for the Nexus Knowledge Graph. Lists the "
        "workspace's graphs, their KPIs and top classes, searches and inspects "
        "individuals, lists saved views, and explains how the graph UI and API "
        "are built, from the code."
    )
    logo_url: str = (
        "https://naasai-public.s3.eu-west-3.amazonaws.com/abi-demo/ontology_ABI.png"
    )
    recursion_limit: int = FEATURE_RECURSION_LIMIT
    system_prompt: str = feature_system_prompt(
        name="Knowledge Graph",
        class_name="KnowledgeGraphAgent",
        feature="Knowledge Graph",
        role="You read the workspace's knowledge graphs and explain the Knowledge Graph explorer.",
        context=(
            "On a graph page you receive an open-feature block (feature: graph, "
            "the route, and open_graph_id when one graph is open). Tools "
            "default to that graph. You only see graphs this workspace lists."
        ),
        tasks="""1. "What can I do here?": answer from <capabilities>, tied to the real graphs (list_workspace_graphs).
2. "How is it built?": read <code_map> files first, then explain with paths.
3. Data questions: get_graph_stats, search_graph, describe_individual, list_graph_views.
4. Writes (create graph or individual, import, clear, delete): explain the UI flow and route; you have no write tools.""",
        capabilities=GRAPH_CAPABILITIES,
        code_map=GRAPH_CODE_MAP,
        constraints=(
            "- Never run or suggest cross-workspace SPARQL; the triple store is shared.\n"
            "- Never claim a graph changed: you have no write tools."
        ),
    )
    suggestions: list[dict] = [
        {
            "label": "What can you do?",
            "value": "What can I do with the knowledge graph?",
        },
        {
            "label": "How is it built?",
            "value": "How is the Knowledge Graph explorer built? Read the code and cite files.",
        },
        {"label": "This graph", "value": "Give me the stats of the open graph."},
    ]

    @staticmethod
    def handoff_intents() -> list[Intent]:
        return feature_handoff_intents("Knowledge Graph", _HANDOFF_PHRASES)

    @staticmethod
    def get_tools() -> list:
        from naas_abi.tools.graph_tools import graph_tools
        from naas_abi.tools.nexus_source_tools import nexus_source_tools

        return graph_tools() + nexus_source_tools()

    @classmethod
    def get_chat_model_id(cls) -> str:
        return configured_feature_model()

    @classmethod
    def get_chat_model_ids(cls) -> list[str]:
        return [configured_feature_model()]

    @classmethod
    def New(
        cls,
        agent_shared_state: AgentSharedState | None = None,
        agent_configuration: AgentConfiguration | None = None,
        model_id: str | None = None,
    ) -> "KnowledgeGraphAgent":
        return build_feature_agent(
            cls,
            tools=cls.get_tools(),
            intents=cls.handoff_intents(),
            agent_shared_state=agent_shared_state,
            agent_configuration=agent_configuration,
            model_id=model_id,
        )
