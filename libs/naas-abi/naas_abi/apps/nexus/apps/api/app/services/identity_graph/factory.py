from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__access import (  # noqa: E501
    PersonAccessSecondaryAdapterIam,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__catalog import (  # noqa: E501
    PlatformGraphCatalogSecondaryAdapterTripleStore,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__iam import (  # noqa: E501
    PlatformGraphAccessSecondaryAdapterIam,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__postgres import (  # noqa: E501
    IdentitySourceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__settings import (  # noqa: E501
    PlatformConfigurationSourceSettings,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__triplestore import (  # noqa: E501
    IdentityGraphStoreSecondaryAdapterTripleStore,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_graphs_service import (
    PlatformGraphsService,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.service import IdentityGraphService
from sqlalchemy.ext.asyncio import AsyncSession


def identity_graph_service(session: AsyncSession) -> IdentityGraphService:
    """The identity graph and the platform's graphs (#2235, #2236) of the running engine."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
    from naas_abi.apps.nexus.apps.api.app.services.graph.service import _invalidate_graph_cache
    from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
        get_graph_read_model,
    )

    def triple_store() -> Any:
        return ABIModule.get_instance().engine.services.triple_store

    store = IdentityGraphStoreSecondaryAdapterTripleStore(triple_store)
    return IdentityGraphService(
        source=IdentitySourceSecondaryAdapterPostgres(session),
        store=store,
        platform=PlatformConfigurationSourceSettings(
            settings_getter=live_settings,
            module_config_getter=lambda: ABIModule.get_instance().configuration,
        ),
        also=PlatformGraphsService(
            store=store,
            access=PlatformGraphAccessSecondaryAdapterIam(),
            catalog=PlatformGraphCatalogSecondaryAdapterTripleStore(
                triple_store, get_graph_read_model(), _invalidate_graph_cache
            ),
            people=PersonAccessSecondaryAdapterIam(),
        ),
    )
