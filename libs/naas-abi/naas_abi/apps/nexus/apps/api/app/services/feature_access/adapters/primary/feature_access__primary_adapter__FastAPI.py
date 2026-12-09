"""``/api/workspaces/{workspace_id}/feature-access`` (Workspace settings › Features, and
Workspace Files in › Files) and ``/api/workspaces/{workspace_id}/offer`` (the agents, apps,
workflows and pipelines it offers, and the files it gives, in › Files): both edit
the workspace's allow-list, "<W> access".

Reading is reading the workspace's configuration (``GetWorkspaceConfiguration``, as
``/configuration``). Saving is IAM's own write made as the caller (``UpdatePolicy``
on "<W> access"), audited first and decided by IAM: the route declares it for the
matrix; the check is IAM's, inside the call.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.port import FeatureChange
from naas_abi.apps.nexus.apps.api.app.services.feature_access.runtime import (
    get_feature_access_service,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    DEFAULT_ORGANIZATION,
    FeatureAccessService,
    OfferChange,
    org_limit,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.iam.names import PLATFORM, org_container
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.port import IamUnavailableError
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import AuditUnavailable
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    PermissionDeniedError,
)
from pydantic import BaseModel, Field

router = APIRouter()
T = TypeVar("T")

# The IAM write a save makes as the caller.
WRITES = ("iam:UpdatePolicy",)


async def _call(call: Awaitable[T]) -> T:
    try:
        return await call
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except PermissionDeniedError as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except IAMNotFoundError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except IAMConflictError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except AuditUnavailable as exc:
        raise HTTPException(503, detail=f"No change made: {exc}") from exc
    except IamUnavailableError as exc:
        raise HTTPException(503, detail=str(exc)) from exc


Service = Depends(get_feature_access_service)
Signed = Depends(get_current_user_required)
# The policy a page edits: "<W> access" (the workspace's offer) when left out, or another
# policy the workspace owns (what it grants its holders, within the offer).
PolicyParam = Query(default=None, alias="policy", min_length=1, max_length=200)


class ChangeBody(BaseModel):
    feature: str = Field(min_length=1, max_length=64)
    # Only… is refused (``errors``): a feature is offered to the workspace or not.
    choice: Literal["everyone", "only", "nobody"]
    principals: list[str] = Field(default_factory=list, max_length=100)


class SaveBody(BaseModel):
    changes: list[ChangeBody] = Field(min_length=1, max_length=50)


@router.get(
    "/{workspace_id}/feature-access",
    dependencies=[
        guard(
            "GetWorkspaceConfiguration",
            denied="Only admins can view the workspace configuration",
        )
    ],
)
async def read_feature_access(
    workspace_id: str,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Each enabled feature: who may use it here (Everyone, Only…, Nobody), the
    other policies naming it, whether the workspace offers it, and whether the caller
    may change it."""
    return await _call(service.read(user, workspace_id, policy_id))


@router.put(
    "/{workspace_id}/feature-access",
    dependencies=[declares(action) for action in WRITES],
)
async def save_feature_access(
    workspace_id: str,
    body: SaveBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Several features at once, each as the caller; ``errors`` names those IAM (or
    the row's rules) refused, the others are saved. Answers the state after."""
    changes = [
        FeatureChange(c.feature, c.choice, tuple(dict.fromkeys(c.principals))) for c in body.changes
    ]
    return await _call(service.save(user, workspace_id, changes, policy_id))


class OfferChangeBody(BaseModel):
    kind: Literal["agents", "apps", "workflows", "pipelines", "jobs"]
    module: str = Field(min_length=1, max_length=200)
    # ``*``: every item of the module (a shared module offered whole).
    name: str = Field(min_length=1, max_length=200)
    offered: bool


# Changes one offer save takes: Select all, Offer whole sends one per module and kind (#1702).
# Still one write of the policy, which IAM bounds itself (statements, patterns per statement).
MAX_OFFER_CHANGES = 1000


class OfferBody(BaseModel):
    changes: list[OfferChangeBody] = Field(min_length=1, max_length=MAX_OFFER_CHANGES)


@router.get(
    "/{workspace_id}/offer",
    dependencies=[
        guard(
            "GetWorkspaceConfiguration",
            denied="Only admins can view the workspace configuration",
        )
    ],
)
async def read_workspace_offer(
    workspace_id: str,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """The agents, apps, workflows and pipelines the workspace offers (its
    allow-list, "<W> access"), by name or whole module; the files it gives outside it
    (``files``: a mode each, the modes the caller may choose) and what My Files is; its
    ontologies (``ontologies``: its refs and a row per file, whether the caller may
    assign it)."""
    return await _call(service.read_offer(user, workspace_id, policy_id))


class LevelsBody(BaseModel):
    # ``{group key: level}``: ``feature:graph``, ``service:triple_store``... (``access_levels``).
    changes: dict[str, Literal["none", "read", "write", "admin"]] = Field(
        min_length=1, max_length=100
    )


@router.get(
    "/{workspace_id}/access-levels",
    dependencies=[
        guard(
            "GetWorkspaceConfiguration",
            denied="Only admins can view the workspace configuration",
        )
    ],
)
async def read_access_levels(
    workspace_id: str,
    kind: Literal["feature", "service"] = Query(default="feature"),
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """How far people go with each Nexus feature (``kind=feature``) or core service
    (``kind=service``) in the policy edited: a cap in "<W> access" (Denies), what another
    policy grants (Allows)."""
    return await _call(service.read_levels(user, workspace_id, kind, policy_id))


@router.put(
    "/{workspace_id}/access-levels",
    dependencies=[declares(action) for action in WRITES],
)
async def save_access_levels(
    workspace_id: str,
    body: LevelsBody,
    kind: Literal["feature", "service"] = Query(default="feature"),
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Set access levels in one write of the policy edited, as the caller (403 for a grant
    the caller does not hold, 422 for a level a group does not have). Answers the levels
    after."""
    return await _call(service.save_levels(user, workspace_id, kind, body.changes, policy_id))


class SearchSourcesBody(BaseModel):
    # ``{source id: offered}``: ``chat``, ``web.wikipedia``... (``search.sources``).
    changes: dict[str, bool] = Field(min_length=1, max_length=50)


@router.put(
    "/{workspace_id}/offer/search-sources",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_search_sources(
    workspace_id: str,
    body: SearchSourcesBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Offer or stop offering search sources, in one write of "<W> access" (or the
    policy picked, ``?policy=``) as the caller (403 for a source the caller does not
    hold, 422 for one beyond the organization's offer). Answers the offer after."""
    return await _call(service.save_search_sources(user, workspace_id, body.changes, policy_id))


class ModelsBody(BaseModel):
    """The chat models the workspace uses (``*``: every one) and its default model."""

    models: list[str] = Field(min_length=1, max_length=200)
    default: str | None = None


@router.put(
    "/{workspace_id}/offer/models",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_models(
    workspace_id: str,
    body: ModelsBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """The chat models the workspace uses and its default model, in one write of "<W>
    access" as the caller (403 for a model the caller does not hold, 422 for one beyond
    the organization's offer or a list with no default among it). Answers the offer
    after."""
    return await _call(service.set_models(user, workspace_id, body.models, body.default, policy_id))


class FilesBody(BaseModel):
    """What the workspace gives its people outside it; a section left out is kept."""

    org_files: Literal["off", "read", "write"] | None = None
    platform_files: Literal["off", "read", "write"] | None = None
    system_files: Literal["off", "read"] | None = None


@router.put(
    "/{workspace_id}/offer/files",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_files(
    workspace_id: str,
    body: FilesBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Give (or stop giving) Organization, Platform or System Files, in one write of
    "<W> access" as the caller (403 for a section the caller does not hold and the
    change widens; 422 for Organization Files in a workspace of no organization).
    Answers the offer after."""
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    return await _call(service.set_files(user, workspace_id, changes, policy_id))


class OntologiesBody(BaseModel):
    # ``{catalog id: offered}``: ``core:bfo.ttl``... (the ``id`` of an ``ontologies`` row).
    changes: dict[str, bool] = Field(min_length=1, max_length=200)


@router.put(
    "/{workspace_id}/offer/ontologies",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_ontologies(
    workspace_id: str,
    body: OntologiesBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """Offer or stop offering ontology files, through the write Settings › Ontologies
    makes, as the caller (403 for a file the caller may not assign there, 422 for one
    of no file of the deployment). Answers the offer after."""
    return await _call(service.save_ontologies(user, workspace_id, body.changes))


class DatasetsBody(BaseModel):
    # ``{namespace: offered}``: False closes a namespace for the workspace, True reopens it.
    changes: dict[str, bool] = Field(min_length=1, max_length=200)


@router.get(
    "/{workspace_id}/offer/datasets",
    dependencies=[
        guard(
            "GetWorkspaceConfiguration",
            denied="Only admins can view the workspace configuration",
        )
    ],
)
async def read_workspace_datasets(
    workspace_id: str,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """The deployment's dataset namespaces and whether the workspace uses each (every one
    unless "<W> access", or "<O> access" above it, closes it); ``?policy=``: what another
    policy of the workspace closes for its holders."""
    return await _call(service.read_datasets(user, workspace_id, policy_id))


@router.put(
    "/{workspace_id}/offer/datasets",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_datasets(
    workspace_id: str,
    body: DatasetsBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Close or reopen dataset namespaces, in one write of "<W> access" (or the policy
    picked, ``?policy=``) as the caller (422
    for a namespace the organization closes; 403 from IAM, for instance reopening a
    namespace, which lifts a Deny: the platform admin's). Answers the datasets after."""
    return await _call(service.set_datasets(user, workspace_id, body.changes, policy_id))


class VectorsBody(BaseModel):
    # ``{collection: offered}``: False closes a collection for the workspace, True reopens it.
    changes: dict[str, bool] = Field(min_length=1, max_length=200)


@router.get(
    "/{workspace_id}/offer/vectors",
    dependencies=[
        guard(
            "GetWorkspaceConfiguration",
            denied="Only admins can view the workspace configuration",
        )
    ],
)
async def read_workspace_vectors(
    workspace_id: str,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """The vector collections of no workspace the caller lists, and whether the workspace
    uses each (every one unless "<W> access", or "<O> access" above it, closes it);
    ``?policy=``: what another policy of the workspace closes for its holders."""
    return await _call(service.read_vectors(user, workspace_id, policy_id))


@router.put(
    "/{workspace_id}/offer/vectors",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_vectors(
    workspace_id: str,
    body: VectorsBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Close or reopen vector collections, in one write of "<W> access" (or the policy
    picked, ``?policy=``) as the caller (422 for a collection the organization closes;
    403 from IAM, for instance reopening one, which lifts a Deny: the platform admin's).
    Answers the collections after."""
    return await _call(service.set_vectors(user, workspace_id, body.changes, policy_id))


@router.put(
    "/{workspace_id}/offer",
    dependencies=[declares(action) for action in WRITES],
)
async def save_workspace_offer(
    workspace_id: str,
    body: OfferBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
    policy_id: str | None = PolicyParam,
) -> dict[str, Any]:
    """Offer or stop offering items, in one write of "<W> access" as the caller
    (403 for an item the caller does not hold, 422 for one beyond the
    organization's offer: nothing changes). Answers the offer after."""
    changes = [OfferChange(c.kind, c.module, c.name, c.offered) for c in body.changes]
    return await _call(service.save_offer(user, workspace_id, changes, policy_id))


# -- Platform settings › Access › Features: "Platform access" --------------------------------

platform_router = APIRouter()

READ_PLATFORM = guard(
    "ReadSystem",
    workspace=None,
    denied="Only platform administrators can view what the platform offers",
)


@platform_router.get("/feature-access", dependencies=[READ_PLATFORM])
async def read_platform_feature_access(
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """Every known feature, and whether the platform offers it to its organizations
    ("Platform access", ``platform_offer``)."""
    return await _call(service.read(user, PLATFORM))


@platform_router.put("/feature-access", dependencies=[declares(action) for action in WRITES])
async def save_platform_feature_access(
    body: SaveBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """Offer features to every organization (Everyone) or take them back (Nobody), in
    "Platform access", as the caller."""
    changes = [
        FeatureChange(c.feature, c.choice, tuple(dict.fromkeys(c.principals))) for c in body.changes
    ]
    return await _call(service.save(user, PLATFORM, changes))


# -- Platform settings › Access › New organizations: "Default organization access" --------
# The offer a new organization copies (``default_org_offer``), edited with the pages that
# edit an organization's offer, at the platform.


@platform_router.get("/default-organization/feature-access", dependencies=[READ_PLATFORM])
async def read_default_org_feature_access(
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """Every known feature, and whether a new organization starts offering it."""
    return await _call(service.read(user, DEFAULT_ORGANIZATION))


@platform_router.put(
    "/default-organization/feature-access",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_feature_access(
    body: SaveBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """Offer features to every new organization (Everyone) or not (Nobody), as the
    caller; an organization made before keeps its own offer."""
    changes = [
        FeatureChange(c.feature, c.choice, tuple(dict.fromkeys(c.principals))) for c in body.changes
    ]
    return await _call(service.save(user, DEFAULT_ORGANIZATION, changes))


@platform_router.get("/default-organization/offer", dependencies=[READ_PLATFORM])
async def read_default_org_offer(
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """The agents, apps, workflows and pipelines a new organization starts offering."""
    return await _call(service.read_offer(user, DEFAULT_ORGANIZATION))


@platform_router.put(
    "/default-organization/offer",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_offer(
    body: OfferBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    changes = [OfferChange(c.kind, c.module, c.name, c.offered) for c in body.changes]
    return await _call(service.save_offer(user, DEFAULT_ORGANIZATION, changes))


@platform_router.get("/default-organization/offer/datasets", dependencies=[READ_PLATFORM])
async def read_default_org_datasets(
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """The dataset namespaces a new organization starts closing for its workspaces."""
    return await _call(service.read_datasets(user, DEFAULT_ORGANIZATION))


@platform_router.put(
    "/default-organization/offer/datasets",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_datasets(
    body: DatasetsBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    return await _call(service.set_datasets(user, DEFAULT_ORGANIZATION, body.changes))


@platform_router.get("/default-organization/offer/vectors", dependencies=[READ_PLATFORM])
async def read_default_org_vectors(
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """The vector collections a new organization starts closing for its workspaces."""
    return await _call(service.read_vectors(user, DEFAULT_ORGANIZATION))


@platform_router.put(
    "/default-organization/offer/vectors",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_vectors(
    body: VectorsBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    return await _call(service.set_vectors(user, DEFAULT_ORGANIZATION, body.changes))


# Features › Models, Search and Ontologies for new organizations (#1913): read with the
# offer (``GET /default-organization/offer``), written here as the caller.


@platform_router.put(
    "/default-organization/offer/search-sources",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_search_sources(
    body: SearchSourcesBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """The search sources a new organization starts offering its workspaces."""
    return await _call(service.save_search_sources(user, DEFAULT_ORGANIZATION, body.changes))


@platform_router.put(
    "/default-organization/offer/models",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_models(
    body: ModelsBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """The chat models a new organization starts offering its workspaces, and its default."""
    return await _call(service.set_models(user, DEFAULT_ORGANIZATION, body.models, body.default))


@platform_router.put(
    "/default-organization/offer/ontologies",
    dependencies=[declares(action) for action in WRITES],
)
async def save_default_org_ontologies(
    body: OntologiesBody,
    user: User = Signed,
    service: FeatureAccessService = Service,
) -> dict[str, Any]:
    """The ontology files a new organization starts offering its workspaces."""
    return await _call(service.save_ontologies(user, DEFAULT_ORGANIZATION, body.changes))


# -- An organization's offer: "<O> offer" (Organization settings), "<O> access" (Platform) --
#
# The same pages on two policies (ADR ``20261208_organization_offer_layer``): what an
# organization offers its workspaces, "<O> offer", which its owners and admins edit at
# ``/api/organizations/{id}/…``; and the platform's limit on it, "<O> access", which the
# platform's admins edit at ``/api/platform/organizations/{id}/…``. IAM decides each write.

org_router = APIRouter()

READ_ORG = guard(
    "ListOrganizationCatalog",
    org="org_id",
    denied="Only organization admins can view the organization's access",
)


def _org(org_id: str) -> str:
    return org_container(org_id)


def _limit(org_id: str) -> str:
    return org_limit(org_container(org_id))


def _offer_routes(
    router: APIRouter, prefix: str, target: Callable[[str], str], read: Any, name: str
) -> None:
    """Access › Features, Modules, Core Services (levels), and Features › Datasets, Vectors,
    Models, Search and Ontologies, on the policy ``target`` names for the organization
    ``{org_id}``."""
    writes = [declares(action) for action in WRITES]

    @router.get(f"{prefix}/feature-access", dependencies=[read], name=f"read_{name}_features")
    async def read_features(
        org_id: str,
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        """Each enabled feature in the policy edited (or another the organization owns)."""
        return await _call(service.read(user, target(org_id), policy_id))

    @router.put(f"{prefix}/feature-access", dependencies=writes, name=f"save_{name}_features")
    async def save_features(
        org_id: str,
        body: SaveBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        changes = [
            FeatureChange(c.feature, c.choice, tuple(dict.fromkeys(c.principals)))
            for c in body.changes
        ]
        return await _call(service.save(user, target(org_id), changes, policy_id))

    @router.get(f"{prefix}/offer", dependencies=[read], name=f"read_{name}_offer")
    async def read_offer(
        org_id: str,
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        """The agents, apps, workflows and pipelines the policy edited allows, by module."""
        return await _call(service.read_offer(user, target(org_id), policy_id))

    @router.put(f"{prefix}/offer", dependencies=writes, name=f"save_{name}_offer")
    async def save_offer(
        org_id: str,
        body: OfferBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        changes = [OfferChange(c.kind, c.module, c.name, c.offered) for c in body.changes]
        return await _call(service.save_offer(user, target(org_id), changes, policy_id))

    @router.get(f"{prefix}/offer/datasets", dependencies=[read], name=f"read_{name}_datasets")
    async def read_datasets(
        org_id: str,
        user: User = Signed,
        service: FeatureAccessService = Service,
    ) -> dict[str, Any]:
        """The dataset namespaces the policy closes for every workspace of the organization."""
        return await _call(service.read_datasets(user, target(org_id)))

    @router.put(f"{prefix}/offer/datasets", dependencies=writes, name=f"save_{name}_datasets")
    async def save_datasets(
        org_id: str,
        body: DatasetsBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
    ) -> dict[str, Any]:
        return await _call(service.set_datasets(user, target(org_id), body.changes))

    @router.get(f"{prefix}/offer/vectors", dependencies=[read], name=f"read_{name}_vectors")
    async def read_vectors(
        org_id: str,
        user: User = Signed,
        service: FeatureAccessService = Service,
    ) -> dict[str, Any]:
        """The vector collections the policy closes for every workspace of the organization."""
        return await _call(service.read_vectors(user, target(org_id)))

    @router.put(f"{prefix}/offer/vectors", dependencies=writes, name=f"save_{name}_vectors")
    async def save_vectors(
        org_id: str,
        body: VectorsBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
    ) -> dict[str, Any]:
        return await _call(service.set_vectors(user, target(org_id), body.changes))

    # Features › Models, Search and Ontologies (#1913), read with the offer (``GET
    # {prefix}/offer``). The files given outside a workspace are each workspace's: IAM bounds
    # them by what the caller holds, never by a policy above "<W> access".

    @router.put(
        f"{prefix}/offer/search-sources", dependencies=writes, name=f"save_{name}_search_sources"
    )
    async def save_search_sources(
        org_id: str,
        body: SearchSourcesBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        """The search sources the policy lets every workspace of the organization offer."""
        return await _call(
            service.save_search_sources(user, target(org_id), body.changes, policy_id)
        )

    @router.put(f"{prefix}/offer/models", dependencies=writes, name=f"save_{name}_models")
    async def save_models(
        org_id: str,
        body: ModelsBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        """The chat models the policy lets every workspace of the organization use, and the
        default a list needs."""
        return await _call(
            service.set_models(user, target(org_id), body.models, body.default, policy_id)
        )

    @router.put(f"{prefix}/offer/ontologies", dependencies=writes, name=f"save_{name}_ontologies")
    async def save_ontologies(
        org_id: str,
        body: OntologiesBody,
        user: User = Signed,
        service: FeatureAccessService = Service,
    ) -> dict[str, Any]:
        """The ontology files the policy lets every workspace of the organization offer:
        every one, or some."""
        return await _call(service.save_ontologies(user, target(org_id), body.changes))

    @router.get(f"{prefix}/access-levels", dependencies=[read], name=f"read_{name}_levels")
    async def read_levels(
        org_id: str,
        kind: Literal["feature", "service"] = Query(default="feature"),
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        """Access levels in the policy edited: a cap for every workspace of the organization
        (its Denies reach them all), in another policy what it grants."""
        return await _call(service.read_levels(user, target(org_id), kind, policy_id))

    @router.put(f"{prefix}/access-levels", dependencies=writes, name=f"save_{name}_levels")
    async def save_levels(
        org_id: str,
        body: LevelsBody,
        kind: Literal["feature", "service"] = Query(default="feature"),
        user: User = Signed,
        service: FeatureAccessService = Service,
        policy_id: str | None = PolicyParam,
    ) -> dict[str, Any]:
        return await _call(service.save_levels(user, target(org_id), kind, body.changes, policy_id))


_offer_routes(org_router, "/{org_id}", _org, READ_ORG, "org")
_offer_routes(platform_router, "/organizations/{org_id}", _limit, READ_PLATFORM, "org_limit")
