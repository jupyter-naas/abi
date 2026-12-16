"""FastAPI routes for People Search.

The browser never queries the dataset service. It asks here, and this layer
decides what may be read: the table names, the namespace and the privacy rules
stay on the server.

``build_router`` binds a router to one ``config.yaml``. That is what makes a
second instance possible: two modules can mount two routers, with two brands
and two sets of tables, in the same process. ``router`` is the one bound to the
config shipped beside this package.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import Response
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.api.service import (
    dataset_service,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.config_loader import (
    load_config,
    public_config,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    connections_payload,
    profile_payload,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    curation as cur,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    search_payload as search_module,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.datasets import (
    DatasetsMissingError,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.export_people_from_graph import (
    PrivacyError,
    check_privacy,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.graph_view import (
    graph_view,
    graph_view_css,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    PeopleStore,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.network_payload import (
    network as search_network,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.ontology_payload import (
    build_ontology_payload,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.people_resolver import (
    WORKSPACE_BACKENDS,
    begin_request,
    curate_store,
    find_person_iri,
    is_supplementary_graph,
    may_curate,
    resolve_sparql_snapshot,
    resolve_workspace_dataset,
    resolve_workspace_graph,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.sparql_execute import (
    CONTACT_VARIABLES,
    SparqlExecutionError,
    execute_profile_query,
)
from pydantic import BaseModel, Field
from rdflib import Graph, URIRef
from rdflib import Literal as RdfLiteral
from rdflib.namespace import XSD

ABI_PROFILE_SLUG = URIRef("http://ontology.naas.ai/abi/profile_slug")


class LabelEdit(BaseModel):
    """The label a person is to be shown under; empty takes it back to their
    source's name."""

    label: str = Field("", max_length=cur.LABEL_MAX)


class MergeRequest(BaseModel):
    """Merge *other* into the person of the URL, with the values chosen."""

    other: str = Field(..., min_length=1, max_length=64)
    # None keeps the label and the source name the person kept already has.
    label: str | None = Field(None, max_length=cur.LABEL_MAX)
    profile_name: str | None = Field(None, max_length=cur.LABEL_MAX)


def person_iri_in_graph(graph: Graph | None, slug: str) -> str | None:
    """The IRI of the person whose profile slug is *slug*, in *graph*."""
    if graph is None:
        return None
    for literal in (RdfLiteral(slug, datatype=XSD.string), RdfLiteral(slug)):
        for subject in graph.subjects(ABI_PROFILE_SLUG, literal):
            if isinstance(subject, URIRef):
                return str(subject)
    return None


def _no_one() -> object:
    """Without Nexus, People Search answers no one: there is no shared
    deployment key."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="People Search opens through Nexus",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _nexus_current_user() -> Any | None:
    """Nexus's check of the signed-in user (a session or a personal key), or
    None when Nexus is not installed."""
    try:
        from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
            get_current_user_required,
        )
    except ImportError:
        return None
    return get_current_user_required


def auth_dependency() -> Any:
    """The routes' dependency: the signed-in Nexus user, else no one."""
    current_user = _nexus_current_user()
    return _no_one if current_user is None else current_user


def _viewer_id(current_user: Any) -> str | None:
    return str(getattr(current_user, "id", "") or "") or None


@dataclass(frozen=True)
class PeopleRequestContext:
    store: PeopleStore
    live_graph: Graph | None
    # Set when the store is a workspace's materialized dataset: the graphs it
    # was built from, read only by the pages that query triples: a profile's
    # graph and queries, and the network of a search.
    graph_iris: tuple[str, ...] = ()
    # Every graph the store was built from, a user's LinkedIn graph included:
    # where a person's IRI is looked up when the dataset does not carry it.
    source_graphs: tuple[str, ...] = ()
    # The workspace's curation (scripts/curation), already applied to store.
    curation: cur.Curation = cur.EMPTY
    curation_graph: str | None = None
    workspace_id: str | None = None
    user_id: str | None = None
    settings: dict[str, Any] = field(default_factory=dict)

    def canonical(self, slug: str) -> str:
        """The slug a profile link resolves to: the person kept, after a merge."""
        return self.curation.canonical_slug(slug)

    async def may_curate(self) -> bool:
        if self.curation_graph is None:
            return False
        try:
            return await may_curate(
                self.settings, workspace_id=self.workspace_id, user_id=self.user_id
            )
        except PermissionError:
            return False

    async def graph(self) -> Graph | None:
        if self.live_graph is not None:
            return self.live_graph
        if self.graph_iris:
            return await resolve_workspace_graph(self.graph_iris)
        return None


def build_router(config_path: Path | None = None) -> APIRouter:
    """Routes reading one instance's configuration."""
    router = APIRouter(tags=["people"])
    auth = auth_dependency()

    def config() -> dict:
        return load_config(config_path)

    async def _people_context(
        workspace_id: str | None = Query(None, max_length=100),
        current_user: Any = Depends(auth),
    ) -> PeopleRequestContext:
        # Nexus is asked who may read and write what once for this request.
        begin_request()
        settings = config()
        user_id = _viewer_id(current_user)
        backend = settings["data"].get("backend")
        if backend in WORKSPACE_BACKENDS and workspace_id and user_id is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        try:
            if backend == "workspace_dataset" and workspace_id and user_id:
                store, graph_iris = await resolve_workspace_dataset(
                    settings, workspace_id=workspace_id, user_id=user_id
                )
                store, curation, curation_graph = await curate_store(
                    store, settings, workspace_id
                )
                # The graph pages merge these graphs on demand. A user's
                # LinkedIn graph holds their whole network and adds nothing a
                # profile's graph shows, so it is not merged in.
                return PeopleRequestContext(
                    store=store,
                    live_graph=None,
                    graph_iris=tuple(
                        iri
                        for iri in graph_iris
                        if not is_supplementary_graph(settings, iri)
                    ),
                    source_graphs=tuple(graph_iris),
                    curation=curation,
                    curation_graph=curation_graph,
                    workspace_id=workspace_id,
                    user_id=user_id,
                    settings=settings,
                )
            snapshot = await resolve_sparql_snapshot(
                settings, workspace_id=workspace_id, user_id=user_id
            )
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if snapshot is None:
            return PeopleRequestContext(store=dataset_service(), live_graph=None)
        if backend in WORKSPACE_BACKENDS and workspace_id and user_id:
            store, curation, curation_graph = await curate_store(
                snapshot.store, settings, workspace_id
            )
            return PeopleRequestContext(
                store=store,
                live_graph=snapshot.graph,
                curation=curation,
                curation_graph=curation_graph,
                workspace_id=workspace_id,
                user_id=user_id,
                settings=settings,
            )
        return PeopleRequestContext(store=snapshot.store, live_graph=snapshot.graph)

    @router.get("/config")
    def get_config(
        workspace_id: str | None = Query(None, max_length=100),
    ) -> dict:
        return public_config(config_path, workspace_id=workspace_id)

    @router.get("/search")
    async def get_search(
        q: str = Query("", max_length=200),
        facet: str = Query("", max_length=120),
        page: int = Query(1, ge=1, le=1000),
        sort: Literal["", "connections"] = Query(""),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        # In a thread: the routes share one event loop, and the page asks for
        # its search, suggestions and network at once.
        try:
            return await asyncio.to_thread(
                search_module.search,
                ctx.store,
                config(),
                query=q,
                facet=facet,
                page=page,
                sort=sort,
            )
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/search/network")
    async def get_search_network(
        q: str = Query("", max_length=200),
        facet: str = Query("", max_length=120),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """The Network view: the query, what it matched and the people it leads to."""
        try:
            graph = await ctx.graph()
            return await asyncio.to_thread(
                search_network,
                ctx.store,
                config(),
                query=q,
                facet=facet,
                graph=graph,
            )
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/suggest")
    async def get_suggest(
        q: str = Query("", max_length=200),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        try:
            suggestions = await asyncio.to_thread(
                search_module.suggest, ctx.store, config(), query=q
            )
            return {"suggestions": suggestions}
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/ontology")
    def get_ontology() -> dict:
        return build_ontology_payload()

    @router.get("/people/{slug}")
    async def get_person(
        slug: str,
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        settings = config()
        # A link to a person merged into another opens the person kept; the
        # page reads ``slug`` to put the right address in the location bar.
        slug = ctx.canonical(slug)
        try:
            payload = profile_payload.profile(ctx.store, settings, slug=slug)
            payload["related"] = profile_payload.related(ctx.store, settings, slug=slug)
        except profile_payload.ProfileNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail=f"No profile for {slug}"
            ) from exc
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc
        payload["permissions"] = {"curate": await ctx.may_curate()}
        return payload

    @router.get("/people/{slug}/connections")
    async def get_person_connections(
        slug: str,
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """Who the person is connected to: the Connections tab, from datasets."""
        slug = ctx.canonical(slug)
        try:
            return await asyncio.to_thread(
                connections_payload.connections, ctx.store, config(), slug=slug
            )
        except connections_payload.PersonNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail=f"No profile for {slug}"
            ) from exc
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/connections/network")
    async def get_most_connected_network(
        q: str = Query("", max_length=200),
        facet: str = Query("", max_length=120),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """The Connections tab's network before a person is chosen: the
        search's most connected people and what ties them."""
        try:
            return await asyncio.to_thread(
                connections_payload.most_connected_network,
                ctx.store,
                config(),
                query=q,
                facet=facet,
            )
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/people/{slug}/connections/network")
    async def get_person_connections_network(
        slug: str,
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """The person and their connections only, as a graph page payload."""
        slug = ctx.canonical(slug)
        try:
            return await asyncio.to_thread(
                connections_payload.connections_network,
                ctx.store,
                config(),
                slug=slug,
            )
        except connections_payload.PersonNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail=f"No profile for {slug}"
            ) from exc
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/people/{slug}/graph")
    async def get_person_graph(
        slug: str,
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """The person graph page's data, run live on this instance's graph."""
        settings = config()
        slug = ctx.canonical(slug)
        try:
            live_graph = await ctx.graph()
            if live_graph is not None:
                return graph_view(
                    ctx.store,
                    settings,
                    slug=slug,
                    live_graph=live_graph,
                )
            return graph_view(ctx.store, settings, slug=slug)
        except profile_payload.ProfileNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail=f"No profile for {slug}"
            ) from exc
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

    @router.get("/graph-view.css")
    def get_graph_view_css() -> Response:
        return Response(graph_view_css(), media_type="text/css")

    @router.get("/people/{slug}/queries/{query_name}/run")
    async def run_person_query(
        slug: str,
        query_name: str,
        max_rows: int = Query(50, ge=1, le=200),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        settings = config()
        slug = ctx.canonical(slug)
        try:
            profile_payload.profile(ctx.store, settings, slug=slug)
        except profile_payload.ProfileNotFoundError as exc:
            raise HTTPException(
                status_code=404, detail=f"No profile for {slug}"
            ) from exc
        except DatasetsMissingError as exc:
            raise HTTPException(status_code=404, detail=exc.as_detail()) from exc

        graph_files = tuple(settings["data"]["graph"]["files"]) or None
        try:
            live_graph = await ctx.graph()
            return execute_profile_query(
                query_name,
                slug,
                max_rows=max_rows,
                graph_file=None if live_graph is not None else graph_files,
                graph=live_graph,
                hidden_columns=()
                if settings["privacy"].get("publish_contact_details")
                else CONTACT_VARIABLES,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SparqlExecutionError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # --- Curation: display labels and merges (scripts/curation) ----------

    async def _curator(ctx: PeopleRequestContext) -> str:
        """The curation graph *ctx*'s viewer may write, or 403."""
        if ctx.curation_graph is None or ctx.user_id is None:
            raise HTTPException(
                status_code=403,
                detail="People can be edited in a workspace directory only",
            )
        if not await ctx.may_curate():
            raise HTTPException(
                status_code=403,
                detail="Editing people needs write access to this workspace's people graphs",
            )
        return ctx.curation_graph

    async def _person(ctx: PeopleRequestContext, slug: str) -> cur.PersonRef:
        """The person listed under *slug*, with the IRI a curation names them by."""
        if not profile_payload.SLUG_PATTERN.match(slug or ""):
            raise HTTPException(status_code=404, detail=f"No profile for {slug}")
        data = config()["data"]
        rows = await asyncio.to_thread(
            ds.fetch_people,
            ctx.store,
            namespace=data["namespace"],
            table=data["tables"]["people"],
            where=f"slug = {ds.sql_literal(slug)}",
            limit=1,
        )
        if not rows:
            raise HTTPException(status_code=404, detail=f"No profile for {slug}")
        iri = rows[0].get("iri") or ctx.curation.iris.get(slug)
        if not iri and ctx.live_graph is not None:
            iri = person_iri_in_graph(ctx.live_graph, slug)
        if not iri:
            # A dataset written before people carried their IRI: one lookup in
            # the triple store, never a load of the graphs.
            iri = await find_person_iri(ctx.source_graphs, slug)
        if not iri:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{slug} has no IRI in this directory's dataset: sync the "
                    "people graphs, then try again"
                ),
            )
        return cur.PersonRef(iri=str(iri), slug=slug)

    def _publishable(value: str | None, where: str) -> str | None:
        if value is None:
            return None
        text = " ".join(value.split())
        try:
            check_privacy(text, where=where, config=config())
        except PrivacyError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"{where} reads like contact details and cannot be shown",
            ) from exc
        return text

    @router.put("/people/{slug}/label")
    async def put_person_label(
        slug: str,
        body: LabelEdit = Body(...),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """Show the person under *label*, or under their source's name again.

        The name their source gave, their IRI and their LinkedIn URL are not
        changed; a later import does not change the label back.
        """
        graph_iri = await _curator(ctx)
        person = await _person(ctx, ctx.canonical(slug))
        label = _publishable(body.label, "The label") or None
        current = await asyncio.to_thread(cur.repository().read, graph_iri)
        change = cur.label_change(
            current, graph_iri, person, label, user_id=str(ctx.user_id)
        )
        await asyncio.to_thread(cur.record, graph_iri, change)
        return {"slug": person.slug, "label": label, "label_edited": label is not None}

    @router.get("/people/{slug}/merge-preview")
    async def get_merge_preview(
        slug: str,
        other: str = Query(..., min_length=1, max_length=64),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """Two people side by side before *other* is merged into *slug*."""
        await _curator(ctx)
        keep, merge = ctx.canonical(slug), ctx.canonical(other)
        for value in (keep, merge):
            if not profile_payload.SLUG_PATTERN.match(value):
                raise HTTPException(status_code=404, detail=f"No profile for {value}")
        if keep == merge:
            raise HTTPException(
                status_code=409, detail=f"{other} is already {keep}: nothing to merge"
            )
        try:
            return await asyncio.to_thread(
                cur.merge_preview,
                ctx.store,
                config(),
                ctx.curation,
                keep=keep,
                merge=merge,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/people/{slug}/merge")
    async def post_merge(
        slug: str,
        body: MergeRequest = Body(...),
        ctx: PeopleRequestContext = Depends(_people_context),
    ) -> dict:
        """Merge *other* into the person of the URL, who is the one kept.

        Repeating a merge that was made already changes nothing and says so.
        """
        graph_iri = await _curator(ctx)
        current = await asyncio.to_thread(cur.repository().read, graph_iri)
        # Read again rather than trusted from the request's (cached) curation:
        # two curators merging at once must not make a cycle.
        fresh = cur.curation_from_graph(current)
        keep_slug = fresh.canonical_slug(ctx.canonical(slug))
        merge_slug = fresh.canonical_slug(ctx.canonical(body.other))
        if keep_slug == merge_slug:
            return {"slug": keep_slug, "merged": body.other, "already_merged": True}
        keep = await _person(ctx, keep_slug)
        merge = await _person(ctx, merge_slug)
        try:
            change = cur.merge_change(
                current,
                graph_iri,
                keep=keep,
                merge=merge,
                label=_publishable(body.label, "The label"),
                profile_name=_publishable(body.profile_name, "The profile name"),
                user_id=str(ctx.user_id),
            )
        except cur.CurationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await asyncio.to_thread(cur.record, graph_iri, change)
        return {"slug": keep.slug, "merged": merge.slug, "already_merged": False}

    return router


router = build_router()
