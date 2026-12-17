"""Search FastAPI primary adapter."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.services import usage_limits
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.search.adapters.primary.search__primary_adapter__dependencies import (  # noqa: E501
    get_search_service,
)
from naas_abi.apps.nexus.apps.api.app.services.search.adapters.primary.search__primary_adapter__schemas import (  # noqa: E501
    PrivateSearchRequest,
    PrivateSearchResponse,
    SearchRequest,
    SearchResponse,
    SearchResult,
    WebSearchRequest,
    WebSearchResponse,
    WebSearchResult,
)
from naas_abi.apps.nexus.apps.api.app.services.search.search__schema import (
    PrivateSearchRequestData,
    SearchRequestData,
    WebSearchRequestData,
    WebSearchResultData,
)
from naas_abi.apps.nexus.apps.api.app.services.search.service import SearchService
from naas_abi.apps.nexus.apps.api.app.services.search.sources import FEATURE_SOURCES, web_source
from naas_abi.apps.nexus.apps.api.app.services.search.topics.adapters.primary.topics__primary_adapter__FastAPI import (  # noqa: E501
    router as topics_router,
)

router = APIRouter(dependencies=[Depends(get_current_user_required)])
router.include_router(topics_router, prefix="/topics")


class SearchFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


def _to_web_result_schema(result: WebSearchResultData) -> WebSearchResult:
    return WebSearchResult(
        id=result.id,
        title=result.title,
        snippet=result.snippet,
        url=result.url,
        relevance=result.relevance,
        metadata=result.metadata,
    )


@router.post("/")
async def search(
    request: SearchRequest,
    search_service: SearchService = Depends(get_search_service),
) -> SearchResponse:
    response = await search_service.search(
        SearchRequestData(
            query=request.query,
            sources=request.sources,
            limit=request.limit,
            offset=request.offset,
            filters=request.filters,
        )
    )

    return SearchResponse(
        query=response.query,
        total=response.total,
        results=[
            SearchResult(
                id=result.id,
                source_type=result.source_type,
                title=result.title,
                snippet=result.snippet,
                score=result.score,
                metadata=result.metadata,
                created_at=result.created_at,
            )
            for result in response.results
        ],
        facets=response.facets,
    )


@router.post("/web", dependencies=[declares("UseSearchSource")])
async def web_search(
    request: WebSearchRequest,
    current_user=Depends(get_current_user_required),
    search_service: SearchService = Depends(get_search_service),
) -> WebSearchResponse:
    # The query leaves Nexus: only through an engine the workspace offers.
    await authz.require(
        "UseSearchSource",
        user=current_user,
        workspace=request.workspace_id,
        id=web_source(request.engine),
    )
    # Each search calls an external host: limited per user (#904, Bn11).
    await usage_limits.web_search(current_user.id)
    try:
        response = await search_service.web_search(
            WebSearchRequestData(
                query=request.query,
                engine=request.engine,
                limit=request.limit,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return WebSearchResponse(
        query=response.query,
        engine=response.engine,
        results=[_to_web_result_schema(result) for result in response.results],
    )


@router.post("/private", dependencies=[declares("Search")])
async def private_search(
    request: PrivateSearchRequest,
    current_user=Depends(get_current_user_required),
    search_service: SearchService = Depends(get_search_service),
) -> PrivateSearchResponse:
    if request.workspace_id:
        # The workspace is in the body, so the check happens here, not in a guard.
        await authz.require("Search", user=current_user, workspace=request.workspace_id)
        if request.source in FEATURE_SOURCES:
            await authz.require(
                "UseSearchSource",
                user=current_user,
                workspace=request.workspace_id,
                id=request.source,
            )
    if request.source == "ontology":
        if not request.workspace_id:
            raise HTTPException(
                status_code=422, detail="workspace_id is required for private search"
            )
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__dependencies import (
            workspace_graph_service,
        )
        from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry

        graph = await workspace_graph_service(
            ServiceRegistry.instance().graph, current_user.id, request.workspace_id
        )
        search_service = SearchService(triple_store_getter=graph._get_triple_store)
    response = await search_service.private_search(
        PrivateSearchRequestData(query=request.query, source=request.source)
    )
    return PrivateSearchResponse(
        query=response.query,
        source=response.source,
        results=[_to_web_result_schema(result) for result in response.results],
    )


@router.get("/suggestions", dependencies=[declares("UseSearchSource")])
async def get_suggestions(
    query: str = Query(..., min_length=1, max_length=200),
    workspace_id: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(default=5, ge=1, le=20),
    current_user=Depends(get_current_user_required),
    search_service: SearchService = Depends(get_search_service),
) -> list[str]:
    # Wikipedia's: where the workspace offers it.
    await authz.require(
        "UseSearchSource", user=current_user, workspace=workspace_id, id=web_source("wikipedia")
    )
    await usage_limits.search_suggestions(current_user.id)
    return await search_service.get_suggestions(query=query, limit=limit)
