"""Vectors FastAPI primary adapter: a workspace's vector collections (``/api/vectors``).

Every route names the workspace (``?workspace_id=``), which carries the ``vectors``
feature and the caller's membership; what it shows is ``access.py``'s (its own
collections, and those its offer does not close). A conversation's file index
(``chat_<conversation>``) is shown only to the conversation's owner (and the platform
admin): conversations are personal. Other reads are every workspace role's.
Creating a collection and deleting vectors are the workspace's owners' and admins'
(``vector_collection_write``); deleting a collection is the platform admin's. Every call then
goes through the engine's ``VectorStoreService`` as the caller, so the kernel decides it
too.

A collection's embedding model is the collection's, held by the engine's vector store
(#1768): read with the collection, recorded when it is created, and set through the store
by an owner or admin of the workspace it is placed in (``PUT /{collection}/model``,
``SetVectorCollectionModel``), or by the platform admin
(``PUT /admin/collections/{collection}/model``). The store records a first model on a
collection that has none; it changes or clears a recorded one only while the collection
holds no vector (409 otherwise, ``EmbeddingModelLockedError``, with its reason). The models
offered are the model registry's (``/registry/embedding-models``,
``/admin/embedding-models``).

Platform Settings › Data › Vector store reads the same service through
``/admin/collections``, the platform admin's alone (``require_superadmin``): every
collection, with the workspace each is placed in and its name, and no workspace's offer
in between. A collection created there is placed in no workspace (the platform's)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    require_superadmin,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.vectors import OWN
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from naas_abi.apps.nexus.apps.api.app.services.vectors import access
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary.vectors__primary_adapter__dependencies import (  # noqa: E501
    get_vectors_service,
    get_workspace_names,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary.vectors__primary_adapter__schemas import (  # noqa: E501
    MAX_PAGE,
    CreateVectorCollectionRequest,
    DeleteVectorsRequest,
    EmbeddingModelListResponse,
    EmbeddingModelOption,
    PlatformSetCollectionModelRequest,
    PlatformVectorCollection,
    PlatformVectorCollectionListResponse,
    SetCollectionModelRequest,
    VectorCollection,
    VectorCollectionListResponse,
    VectorDocument,
    VectorHit,
    VectorPageResponse,
    VectorSearchRequest,
    VectorSearchResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.workspace_names import (  # noqa: E501
    WorkspaceNames,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    EmbeddingFailedError,
    ModelDimensionMismatchError,
    RegistryEmbeddingModel,
    VectorCollectionData,
    VectorCollectionExistsError,
    VectorHitData,
    VectorNotFoundError,
    VectorRequestError,
    VectorServiceUnavailableError,
)
from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.vector_store.IVectorStorePort import (
    CollectionNotFoundError,
    EmbeddingModelLockedError,
    InvalidCollectionNameError,
    check_collection_name,
)

router = APIRouter(dependencies=[Depends(get_current_user_required)])

_T = TypeVar("_T")

WORKSPACE = Query(..., min_length=1, max_length=100)

MODEL_REFUSED = "Only workspace owners and admins can set a collection's embedding model"
MODEL_NOT_HERE = (
    "Only the workspace this collection is placed in, or a platform admin, sets its model"
)
# The store's reason, when it gives none (it always does today).
MODEL_LOCKED = (
    "The collection holds vectors: its embedding model cannot change. "
    "Re-embed into a new collection."
)


class VectorsFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


def _to_collection(value: VectorCollectionData) -> VectorCollection:
    return VectorCollection(
        name=value.name,
        dimension=value.dimension,
        distance=value.distance,
        vectors=value.vectors,
        workspace_id=value.workspace_id,
        embedding_model=value.embedding_model,
        text_search=value.embedding_model is not None,
        keyword_search=value.keyword_search,
    )


def _to_model(value: RegistryEmbeddingModel) -> EmbeddingModelOption:
    return EmbeddingModelOption(
        id=value.id,
        name=value.name,
        provider=value.provider,
        dimension=value.dimension,
        default=value.default,
    )


def _to_hit(value: VectorHitData) -> VectorHit:
    return VectorHit(
        id=value.id,
        score=value.score,
        metadata=value.metadata,
        vector=value.vector,
    )


def _http_error(exc: Exception, *, refused: str = access.READ_ONLY) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, VectorServiceUnavailableError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, (CollectionNotFoundError, VectorNotFoundError)):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (VectorCollectionExistsError, ModelDimensionMismatchError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, EmbeddingModelLockedError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc).strip() or MODEL_LOCKED
        )
    if isinstance(exc, PermissionDeniedError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=refused)
    if isinstance(exc, (InvalidCollectionNameError, VectorRequestError, ValueError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, EmbeddingFailedError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    if isinstance(exc, NotImplementedError):
        return HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Not available for this vector store backend",
        )
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


async def _search(
    vectors: VectorsService, collection: str, payload: VectorSearchRequest
) -> VectorSearchResponse:
    """The search of the request's one mode: a vector, a stored vector's id, a text
    (semantic) or keywords."""
    options = {"k": payload.k, "include_vectors": payload.include_vectors}
    if payload.mode == "vector":
        hits = await _run(vectors.search_by_vector, collection, payload.vector, **options)
    elif payload.mode == "id":
        hits = await _run(vectors.search_by_id, collection, payload.id, **options)
    elif payload.mode == "text":
        hits = await _awaited(
            vectors.search_by_text(
                collection, payload.text or "", min_score=payload.min_score, **options
            )
        )
    else:
        hits = await _run(
            vectors.search_by_keyword,
            collection,
            payload.keyword,
            fields=payload.fields,
            filters=payload.filters,
            **options,
        )
    return VectorSearchResponse(mode=payload.mode, hits=[_to_hit(hit) for hit in hits])


async def _run(fn: Callable[..., _T], *args: Any, refused: str = access.READ_ONLY, **kw: Any) -> _T:
    """``fn`` in a worker thread, in the caller's call context; its errors as HTTP."""
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    except Exception as exc:
        raise _http_error(exc, refused=refused) from exc


async def _awaited(call: Awaitable[_T], *, refused: str = access.READ_ONLY) -> _T:
    """An async call of the service (its store calls in worker threads); its errors as
    HTTP."""
    try:
        return await call
    except Exception as exc:
        raise _http_error(exc, refused=refused) from exc


@router.get(
    "/",
    response_model=VectorCollectionListResponse,
    dependencies=[guard("ListVectorCollections", literal=OWN)],
)
async def list_collections(
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """The collections the caller may list in the workspace: name, dimension, distance,
    number of vectors, the workspace each is placed in and its embedding model."""
    names = await _run(vectors.names)
    shown = await access.visible(names, user=current_user, workspace_id=workspace_id)
    items = await _awaited(vectors.describe_many(shown))
    return VectorCollectionListResponse(
        collections=[_to_collection(item) for item in items], total=len(items)
    )


@router.get(
    "/registry/embedding-models",
    response_model=EmbeddingModelListResponse,
    dependencies=[guard("ListVectorCollections", literal=OWN)],
)
async def list_embedding_models(
    workspace_id: str = WORKSPACE,
    vectors: VectorsService = Depends(get_vectors_service),
):
    """The model registry's embedding models (the default first): id, name, provider and
    dimension, for a new collection and a collection's model. Two literal segments: no
    collection route matches it."""
    models = await _run(vectors.embedding_models)
    return EmbeddingModelListResponse(models=[_to_model(m) for m in models])


@router.post(
    "/",
    response_model=VectorCollection,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        guard("CreateVectorCollection", literal="-", denied=access.WRITE_REFUSED),
    ],
)
async def create_collection(
    payload: CreateVectorCollectionRequest,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """A new, empty collection, placed in the workspace (the kernel's create rule), with
    the embedding model given (its dimension, then). A ``chat_`` name is refused (400): it
    names a conversation's file index, which only the conversation's owner sees."""
    if access.conversation_of(payload.name) is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=access.CONVERSATION_INDEX
        )
    await AUTHZ.require(
        "CreateVectorCollection",
        user=current_user,
        workspace=workspace_id,
        id=payload.name,
        denied=access.WRITE_REFUSED,
    )
    container = await AUTHZ.container_of(workspace_id)
    in_workspace = replace(current_call_context(), container=container)
    with use_call_context(in_workspace):
        created = await _awaited(_create(vectors, payload), refused=access.WRITE_REFUSED)
    return _to_collection(replace(created, workspace_id=workspace_id))


def _create(
    vectors: VectorsService, payload: CreateVectorCollectionRequest
) -> Awaitable[VectorCollectionData]:
    return vectors.create(
        payload.name,
        dimension=payload.dimension,
        distance=payload.distance,
        embedding_model=payload.embedding_model,
    )


@router.get(
    "/{collection}",
    response_model=VectorCollection,
    dependencies=[guard("GetVectorCollection", literal=OWN)],
)
async def describe_collection(
    collection: str,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """The collection: dimension, distance, vectors, placement and the embedding model the
    store records for it (``text_search``: whether a semantic search is possible;
    ``keyword_search``: a keyword one)."""
    placed = await access.require_shown(
        collection, workspace_id=workspace_id, action="GetVectorCollection", user=current_user
    )
    return _to_collection(await _awaited(vectors.describe(collection, workspace_id=placed)))


@router.put(
    "/{collection}/model",
    response_model=VectorCollection,
    dependencies=[guard("SetVectorCollectionModel", id="collection", denied=MODEL_REFUSED)],
)
async def set_collection_model(
    collection: str,
    payload: SetCollectionModelRequest,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """Set (or, with null, clear) the collection's embedding model, through the vector
    store: an owner or admin of the workspace it is placed in (403 for another's, or the
    platform's). Only a model of the collection's dimension; a recorded model changes or
    clears only while the collection holds no vector (409 otherwise, with the store's
    reason)."""
    placed = await access.require_shown(collection, workspace_id=workspace_id, user=current_user)
    if placed != workspace_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=MODEL_NOT_HERE)
    after = await _awaited(
        vectors.set_model(collection, payload.embedding_model), refused=MODEL_REFUSED
    )
    return _to_collection(replace(after, workspace_id=placed))


@router.get(
    "/{collection}/vectors",
    response_model=VectorPageResponse,
    dependencies=[guard("ListCollectionVectors", literal=OWN)],
)
async def list_vectors(
    collection: str,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
    cursor: str | None = Query(default=None, max_length=1024),
    include_vectors: bool = Query(default=False),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """One page of the collection's vectors with their metadata; the vectors
    themselves only with ``include_vectors``."""
    await access.require_shown(
        collection, workspace_id=workspace_id, action="ListCollectionVectors", user=current_user
    )
    page = await _run(
        vectors.page, collection, limit=limit, cursor=cursor, include_vectors=include_vectors
    )
    return VectorPageResponse(
        vectors=[
            VectorDocument(id=d.id, metadata=d.metadata, vector=d.vector) for d in page.documents
        ],
        next_cursor=page.next_cursor,
        limit=limit,
    )


@router.post(
    "/{collection}/search",
    response_model=VectorSearchResponse,
    dependencies=[guard("SearchVectorCollection", literal=OWN)],
)
async def search_collection(
    collection: str,
    payload: VectorSearchRequest,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """The ``k`` nearest vectors to a vector, to a stored vector (by id), or to a text
    embedded with the collection's model (400 when it records none)."""
    await access.require_shown(
        collection, workspace_id=workspace_id, action="SearchVectorCollection", user=current_user
    )
    return await _search(vectors, collection, payload)


@router.delete(
    "/{collection}/vectors",
    response_model=VectorCollection,
    dependencies=[
        guard("DeleteCollectionVectors", id="collection", denied=access.WRITE_REFUSED),
    ],
)
async def delete_vectors(
    collection: str,
    payload: DeleteVectorsRequest,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """Delete vectors by id; answers the collection after. A collection the workspace
    only reads (the platform's) is refused by the kernel (403)."""
    placed = await access.require_shown(collection, workspace_id=workspace_id, user=current_user)
    after = await _run(vectors.delete_vectors, collection, payload.ids)
    return _to_collection(replace(after, workspace_id=placed))


@router.delete(
    "/{collection}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        guard("DeleteVectorCollection", id="collection", denied=access.DELETE_REFUSED),
    ],
)
async def delete_collection(
    collection: str,
    workspace_id: str = WORKSPACE,
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
) -> Response:
    """Drop the collection with every vector in it: the platform admin's."""
    await access.require_shown(collection, workspace_id=workspace_id, user=current_user)
    await _awaited(vectors.delete(collection), refused=access.DELETE_REFUSED)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# -- Platform Settings › Data › Vector store ---------------------------------------------
# The same operations over every collection, for the platform admin alone. Registered
# after the workspace routes, which never take two literal segments (``/admin/collections``
# is no ``/{collection}/vectors``), so no path of theirs is shadowed.

PLATFORM = "/admin/collections"
PLATFORM_ADMIN = [Depends(require_superadmin)]


async def _platform_collections(
    items: list[VectorCollectionData], names: WorkspaceNames
) -> list[PlatformVectorCollection]:
    """The collections with the name of the workspace each is placed in."""
    known = await names({item.workspace_id for item in items if item.workspace_id})
    return [
        PlatformVectorCollection(
            **_to_collection(item).model_dump(),
            workspace_name=known.get(item.workspace_id) if item.workspace_id else None,
        )
        for item in items
    ]


async def _placed(vectors: VectorsService, name: str) -> str | None:
    """The workspace the collection is placed in (None: the platform's); 404 when the
    caller lists no such collection (a backend may say a missing one is a ValueError)."""

    def listed() -> bool:
        return check_collection_name(name) in vectors.names()

    if not await _run(listed):
        raise _http_error(CollectionNotFoundError(name))
    return (await access.placements_of([name])).get(name)


@router.get(
    PLATFORM,
    response_model=PlatformVectorCollectionListResponse,
    dependencies=PLATFORM_ADMIN,
)
async def platform_list_collections(
    current_user: User = Depends(get_current_user_required),
    vectors: VectorsService = Depends(get_vectors_service),
    names: WorkspaceNames = Depends(get_workspace_names),
):
    """Every collection of the vector store, with its placement (workspace id and name)."""
    listed = await _run(vectors.names)
    placements = await access.placements_of(listed)
    described = await _awaited(
        vectors.describe_many((name, placements.get(name)) for name in listed)
    )
    items = await _platform_collections(described, names)
    return PlatformVectorCollectionListResponse(collections=items, total=len(items))


@router.post(
    PLATFORM,
    response_model=PlatformVectorCollection,
    status_code=status.HTTP_201_CREATED,
    dependencies=PLATFORM_ADMIN,
)
async def platform_create_collection(
    payload: CreateVectorCollectionRequest,
    vectors: VectorsService = Depends(get_vectors_service),
    names: WorkspaceNames = Depends(get_workspace_names),
):
    """A new, empty collection placed in no workspace: the platform's. A ``chat_`` name
    is refused (400): it is always a conversation's file index."""
    if access.conversation_of(payload.name) is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=access.CONVERSATION_INDEX
        )
    at_platform = replace(current_call_context(), container=None)
    with use_call_context(at_platform):
        created = await _awaited(_create(vectors, payload))
    placed = await _placed(vectors, created.name)
    return (await _platform_collections([replace(created, workspace_id=placed)], names))[0]


@router.get(
    PLATFORM + "/{collection}",
    response_model=PlatformVectorCollection,
    dependencies=PLATFORM_ADMIN,
)
async def platform_describe_collection(
    collection: str,
    vectors: VectorsService = Depends(get_vectors_service),
    names: WorkspaceNames = Depends(get_workspace_names),
):
    """The collection, its placement and the embedding model the store records for it."""
    placed = await _placed(vectors, collection)
    described = await _awaited(vectors.describe(collection, workspace_id=placed))
    return (await _platform_collections([described], names))[0]


@router.put(
    PLATFORM + "/{collection}/model",
    response_model=PlatformVectorCollection,
    dependencies=PLATFORM_ADMIN,
)
async def platform_set_collection_model(
    collection: str,
    payload: PlatformSetCollectionModelRequest,
    vectors: VectorsService = Depends(get_vectors_service),
    names: WorkspaceNames = Depends(get_workspace_names),
):
    """Set (or clear) any collection's embedding model, wherever it is placed, on the
    store's terms as in a workspace (409 when it refuses). With ``correct``, a recorded
    model is corrected even while the collection holds vectors: the platform admin fixes
    a wrong record (the dimension still applies)."""
    placed = await _placed(vectors, collection)
    after = await _awaited(
        vectors.set_model(collection, payload.embedding_model, correct=payload.correct)
    )
    return (await _platform_collections([replace(after, workspace_id=placed)], names))[0]


@router.get(
    "/admin/embedding-models",
    response_model=EmbeddingModelListResponse,
    dependencies=PLATFORM_ADMIN,
)
async def platform_list_embedding_models(
    vectors: VectorsService = Depends(get_vectors_service),
):
    """The model registry's embedding models, as a workspace lists them."""
    models = await _run(vectors.embedding_models)
    return EmbeddingModelListResponse(models=[_to_model(m) for m in models])


@router.get(
    PLATFORM + "/{collection}/vectors",
    response_model=VectorPageResponse,
    dependencies=PLATFORM_ADMIN,
)
async def platform_list_vectors(
    collection: str,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE),
    cursor: str | None = Query(default=None, max_length=1024),
    include_vectors: bool = Query(default=False),
    vectors: VectorsService = Depends(get_vectors_service),
):
    """One page of the collection's vectors, as in a workspace."""
    await _placed(vectors, collection)
    page = await _run(
        vectors.page, collection, limit=limit, cursor=cursor, include_vectors=include_vectors
    )
    return VectorPageResponse(
        vectors=[
            VectorDocument(id=d.id, metadata=d.metadata, vector=d.vector) for d in page.documents
        ],
        next_cursor=page.next_cursor,
        limit=limit,
    )


@router.post(
    PLATFORM + "/{collection}/search",
    response_model=VectorSearchResponse,
    dependencies=PLATFORM_ADMIN,
)
async def platform_search_collection(
    collection: str,
    payload: VectorSearchRequest,
    vectors: VectorsService = Depends(get_vectors_service),
):
    """The ``k`` nearest vectors to a vector, a stored vector (by id) or a text."""
    await _placed(vectors, collection)
    return await _search(vectors, collection, payload)


@router.delete(
    PLATFORM + "/{collection}/vectors",
    response_model=PlatformVectorCollection,
    dependencies=PLATFORM_ADMIN,
)
async def platform_delete_vectors(
    collection: str,
    payload: DeleteVectorsRequest,
    vectors: VectorsService = Depends(get_vectors_service),
    names: WorkspaceNames = Depends(get_workspace_names),
):
    """Delete vectors by id, in any collection; answers the collection after."""
    placed = await _placed(vectors, collection)
    after = await _run(vectors.delete_vectors, collection, payload.ids)
    return (await _platform_collections([replace(after, workspace_id=placed)], names))[0]


@router.delete(
    PLATFORM + "/{collection}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=PLATFORM_ADMIN,
)
async def platform_delete_collection(
    collection: str,
    vectors: VectorsService = Depends(get_vectors_service),
) -> Response:
    """Drop the collection with every vector in it."""
    await _placed(vectors, collection)
    await _awaited(vectors.delete(collection))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
