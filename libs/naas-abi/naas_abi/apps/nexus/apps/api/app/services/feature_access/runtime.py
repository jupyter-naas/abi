"""Build the feature access service from the engine's IAM, Nexus's database and its
audit log; tests replace it with ``configure``."""

from __future__ import annotations

from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    FeatureAccessService,
)

Provider = Callable[[], FeatureAccessService]


def _features() -> list[str]:
    """What an offer switches: Settings is never one (``offer_choices``)."""
    from naas_abi.apps.nexus.apps.api.app.core.feature_flags import offer_choices
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings

    return offer_choices(live_settings().feature_flags)


async def _dataset_catalog() -> list[tuple[str, str]]:
    """The engine's datasets as ``(namespace, name)``, in the caller's call (the kernel
    answers with the namespaces the deployment shares); none without a dataset service."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
    from starlette.concurrency import run_in_threadpool

    services = ABIModule.get_instance().engine.services
    if not services.dataset_available():
        return []
    items = await run_in_threadpool(DatasetsService(services.dataset).list)
    return [(item.namespace, item.name) for item in items]


async def _vector_catalog() -> list[str]:
    """The engine's vector collections the caller lists that are placed in no workspace,
    in the caller's call (the kernel filters); none without a vector store."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.services.vectors import access
    from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService
    from starlette.concurrency import run_in_threadpool

    services = ABIModule.get_instance().engine.services
    if not services.vector_store_available():
        return []
    names = await run_in_threadpool(VectorsService(services.vector_store).names)
    placed = await access.placements_of(names)
    return [name for name in names if placed.get(name) is None]


async def _dataset_owners(namespaces: list[str]) -> dict[str, object]:
    """Whose each namespace is (placed in a workspace, or declared): ``datasets/owners``."""
    from naas_abi.apps.nexus.apps.api.app.services.datasets import access

    return dict(await access.owners_of(namespaces))


def _dataset_about(namespaces: list[str]) -> dict[str, dict[str, str | None]]:
    """What the deployment says of each namespace (``dataset_namespaces``)."""
    from naas_abi.apps.nexus.apps.api.app.services.datasets import namespaces as declared

    return {ns: about.as_dict() for ns, about in declared.about_all(namespaces).items()}


def _shared_datasets() -> frozenset[str]:
    from naas_abi.apps.nexus.apps.api.app.services.datasets import access

    return access.shared_namespaces()


def _default() -> FeatureAccessService:
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.secondary.postgres import (  # noqa: E501
        SqlFeaturePolicyStore,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
        CONTAINER_DEFAULTS,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
        EngineIamGateway,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.runtime import AUDIT_PREFIX
    from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.sql_audit_log import (  # noqa: E501
        SqlAdminAuditLog,
    )
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.resource_access import (  # noqa: E501
        offer_ontology_catalog,
    )

    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(lambda: database.AsyncSessionLocal()),
        SqlAdminAuditLog(lambda: database.async_engine, prefix=AUDIT_PREFIX),
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=_features,
        # The ontology files as Settings › Ontologies lists them (its catalog).
        ontology_catalog=offer_ontology_catalog(lambda: ServiceRegistry.instance().ontology),
        # The datasets as the caller lists them (Settings › Datasets): given or closed.
        dataset_catalog=_dataset_catalog,
        # The vector collections of no workspace, as the caller lists them: given or closed.
        vector_catalog=_vector_catalog,
        # Whose each namespace is, and the shared ones: the sources of the Datasets rows.
        dataset_owners=_dataset_owners,
        shared_datasets=_shared_datasets,
        dataset_about=_dataset_about,
    )


_provider: Provider = _default
_cached: FeatureAccessService | None = None


def configure(provider: Provider | None) -> Provider:
    """Replace the service (tests); ``None`` restores the engine's. Returns the previous one."""
    global _provider, _cached
    previous = _provider
    _provider = provider if provider is not None else _default
    _cached = None
    return previous


def get_feature_access_service() -> FeatureAccessService:
    global _cached
    if _cached is None:
        _cached = _provider()
    return _cached
