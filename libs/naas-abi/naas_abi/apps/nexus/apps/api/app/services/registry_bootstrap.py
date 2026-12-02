from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.core.postgres_session_registry import (
    PostgresSessionRegistry,
)
from naas_abi.apps.nexus.apps.api.app.services.agents.adapters.secondary.postgres import (
    AgentSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.agents.service import AgentService
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.secondary.postgres import (
    AuthSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.secondary.postgres import (
    ChatSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.service import ChatService
from naas_abi.apps.nexus.apps.api.app.services.graph.service import GraphService
from naas_abi.apps.nexus.apps.api.app.services.ontology.factory import (
    engine_triple_store,
    triple_store_ontology_ports,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import OntologyService
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import OrganizationService
from naas_abi.apps.nexus.apps.api.app.services.registry import (
    RegistryServices,
    ServiceRegistry,
)
from naas_abi.apps.nexus.apps.api.app.services.search.service import SearchService
from naas_abi.apps.nexus.apps.api.app.services.skills.adapters.secondary.postgres import (
    SkillSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.skills.service import SkillService
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService


def initialize_nexus_service_registry() -> ServiceRegistry:
    try:
        return ServiceRegistry.instance()
    except RuntimeError:
        pass

    def db_getter():
        return PostgresSessionRegistry.instance().current_session()

    workspace_service = WorkspaceService(WorkspaceSecondaryAdapterPostgres(db_getter=db_getter))
    organization_service = OrganizationService(
        OrganizationSecondaryAdapterPostgres(db_getter=db_getter)
    )
    skills_service = SkillService(SkillSecondaryAdapterPostgres(db_getter=db_getter))
    chat_service = ChatService(
        adapter=ChatSecondaryAdapterPostgres(db_getter=db_getter),
        auth_adapter=AuthSecondaryAdapterPostgres(db_getter=db_getter),
        skills_service=skills_service,
    )
    search_service = SearchService()
    agents_service = AgentService(AgentSecondaryAdapterPostgres(db_getter=db_getter))
    graph_service = GraphService()
    # Created ontologies: registry and content in the engine's triple store (#1718).
    ontology_registry, ontology_graphs = triple_store_ontology_ports(engine_triple_store)
    ontology_service = OntologyService(registry=ontology_registry, graphs=ontology_graphs)

    return ServiceRegistry.configure(
        RegistryServices(
            chat=chat_service,
            search=search_service,
            agents=agents_service,
            skills=skills_service,
            workspaces=workspace_service,
            organizations=organization_service,
            graph=graph_service,
            ontology=ontology_service,
        )
    )
