"""The version history of a workspace's ontologies (#2200): each saved change a version
(who, when, what), never changed; none for a save that changes nothing; a first version
for an ontology older than the history; saves one at a time, a stale one refused; any
version read, downloaded, compared and restored (a new version, the later ones kept); the
ontology's access rules on all of them; deleting an ontology retires its history, purged
30 days later.

The world of ``ontology_create_test`` (``conftest``): a real IAM, the embedded Oxigraph, the
real ontology service and offers, the history in a SQLite Nexus database. ``member``
writes in ``ws-1``; ``member2`` reads in ``ws-2`` what ``ws-1`` gives it; ``other`` is in
``ws-9`` (another organization)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_slots import (  # noqa: E501
    MemorySlots,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import client
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.ontology import history as history_module
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary.ontology__primary_adapter__socket import (  # noqa: E501
    followed_ontologies,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_versions_sql import (  # noqa: E501
    decode,
    encode,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.history import OntologyHistory, utc_now
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    OntologyChangedError,
    OntologyVersionNotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_create_test import (
    World,
    _url,
    _user,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_maintain_test import (
    SOURCE,
    ZOO,
    editable,
    ex,
    imported,
    parsed,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    CHECKPOINT_EVERY,
    NewVersion,
    is_checkpoint,
    rebuild,
)
from naas_abi_core.engine.call_context import as_service_account
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS


def history(world: World):
    assert world.service.history is not None
    return world.service.history


async def versions(world: World, iri: str = ZOO):
    entry = await editable(world, iri)
    items, _total = await world.service.list_versions(entry)
    return items


async def content(world: World, number: int, iri: str = ZOO) -> Graph:
    entry = await editable(world, iri)
    found = {v.number: v for v in await versions(world, iri)}
    return await history(world).content(entry, found[number])


async def maintained(world: World) -> None:
    """``member`` imports the zoo, then corrects Cat, deletes Food and renames it."""
    with world.acting("member"):
        await imported(world)
        target = await editable(world)
        await world.service.update_term(target, str(ex("Cat")), label="House cat")
        await world.service.delete_term(target, str(ex("Food")))
        await world.service.update_ontology(target, label="City zoo")


# -- each saved change, a version -------------------------------------------------------------


@pytest.mark.asyncio
async def test_each_saved_change_is_a_version_with_its_author_and_date(world):
    started = utc_now() - timedelta(seconds=1)
    await maintained(world)
    found = await versions(world)
    assert [(v.number, v.action, v.author_id) for v in found] == [
        (4, "renamed", "member"),
        (3, "deleted", "member"),
        (2, "updated", "member"),
        (1, "imported", "member"),
    ]
    assert [(v.subject, v.subject_label) for v in found[1:3]] == [
        (str(ex("Food")), "Food"),
        (str(ex("Cat")), "House cat"),
    ]
    assert all(started <= v.created_at <= utc_now() for v in found)
    # Each its own stable id; the latest is what the next save names.
    assert len({v.id for v in found}) == 4
    assert (await world.service.head_version(await editable(world))).number == 4


@pytest.mark.asyncio
async def test_a_saved_version_never_changes_and_rebuilds_what_was_saved(world):
    await maintained(world)
    assert isomorphic(await content(world, 1), parsed(SOURCE))
    second = await content(world, 2)
    assert (ex("Cat"), RDFS.label, Literal("House cat", lang="en")) in second
    assert (ex("Food"), RDF.type, OWL.Class) in second
    # The latest is the content, blank nodes and all.
    assert set(await content(world, 4)) == set(world.graph(ZOO))
    # Later changes leave an earlier version as it was.
    target = await editable(world)
    with world.acting("member"):
        await world.service.delete_term(target, str(ex("Cat")))
    assert isomorphic(await content(world, 1), parsed(SOURCE))
    assert isomorphic(await content(world, 2), second)


@pytest.mark.asyncio
async def test_saving_with_no_change_creates_no_version(world):
    await imported(world)
    target = await editable(world)
    _item, changed = await world.service.update_term(target, str(ex("Keeper")), label="Keeper")
    assert not changed
    _entry, changed = await world.service.update_ontology(target, label="Zoo")
    assert not changed
    assert [v.number for v in await versions(world)] == [1]


@pytest.mark.asyncio
async def test_an_ontology_made_in_nexus_starts_at_its_header(world):
    made = await world.create("member", "ws-1", "Sales", description="Deals")
    target = await editable(world, made.iri)
    with world.acting("member"):
        await world.service.add_class(target, "Deal", None, None)
    found = await versions(world, made.iri)
    assert [(v.number, v.action, v.subject_label) for v in found] == [
        (2, "added", "Deal"),
        (1, "created", ""),
    ]
    first = await content(world, 1, made.iri)
    assert (URIRef(made.iri), RDF.type, OWL.Ontology) in first
    assert not list(first.subjects(RDF.type, OWL.Class))


@pytest.mark.asyncio
async def test_an_ontology_older_than_the_history_gets_its_content_as_version_one(world):
    kept, world.service.history = world.service.history, None
    await imported(world)  # saved before the history existed
    world.service.history = kept
    found = await versions(world)
    assert [(v.number, v.action, v.author_id) for v in found] == [(1, "baseline", "member")]
    assert isomorphic(await content(world, 1), parsed(SOURCE))
    target = await editable(world)
    await world.service.update_term(target, str(ex("Cat")), label="Tom's kind")
    assert [v.number for v in await versions(world)] == [2, 1]


# -- saves at the same time ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_saves_at_once_are_both_kept_one_after_the_other(world):
    await imported(world)
    target = await editable(world)
    await asyncio.gather(
        world.service.update_term(target, str(ex("Cat")), label="Kitten"),
        world.service.update_term(target, str(ex("Keeper")), label="Zookeeper"),
    )
    graph = world.graph(ZOO)
    assert graph.value(ex("Cat"), RDFS.label) is not None
    assert (ex("Cat"), RDFS.label, Literal("Kitten", lang="en")) in graph
    assert (ex("Keeper"), RDFS.label, Literal("Zookeeper")) in graph
    assert [v.number for v in await versions(world)] == [3, 2, 1]
    assert set(await content(world, 3)) == set(graph)


@pytest.mark.asyncio
async def test_a_save_from_a_version_that_is_no_longer_the_latest_is_refused(world):
    await imported(world)
    target = await editable(world)
    await world.service.update_term(target, str(ex("Cat")), label="Kitten", base_version=1)
    before = set(world.graph(ZOO))
    for stale in (
        world.service.update_term(target, str(ex("Cat")), label="Lion", base_version=1),
        world.service.delete_term(target, str(ex("Food")), base_version=1),
        world.service.update_ontology(target, label="Other", base_version=1),
        world.service.add_class(target, "Bird", None, None, base_version=1),
    ):
        with pytest.raises(OntologyChangedError):
            await stale
    assert set(world.graph(ZOO)) == before
    assert [v.number for v in await versions(world)] == [2, 1]


@pytest.mark.asyncio
async def test_another_process_saving_the_same_number_first_is_refused(world):
    """Across API processes the version number is the claim."""
    await imported(world)
    store = history(world)._versions
    claim = NewVersion(
        number=2,
        author_id="member",
        created_at=utc_now(),
        action="updated",
        triples=1,
        removed=Graph(),
        added=Graph(),
    )
    await store.append(ZOO, "ws-1", claim)
    with pytest.raises(OntologyChangedError):
        await store.append(ZOO, "ws-1", claim)


def _process(world: World, slots: MemorySlots) -> OntologyHistory:
    """The history as another API process sees it: the same database, the same
    coordination store (``slots``), its own memory."""
    store = history(world)._versions
    return OntologyHistory(store, history(world)._read, slots=lambda: slots)


@pytest.mark.asyncio
async def test_saves_from_two_api_processes_apply_one_after_the_other(world):
    await imported(world)
    target = await editable(world)
    shared = MemorySlots()
    order: list[str] = []

    async def save(process: OntologyHistory, name: str, hold: float) -> None:
        async with process.writing(target):
            order.append(f"{name} in")
            await asyncio.sleep(hold)
            order.append(f"{name} out")

    await asyncio.gather(
        save(_process(world, shared), "a", 0.2), save(_process(world, shared), "b", 0)
    )
    assert order == ["a in", "a out", "b in", "b out"]
    # Given back: a later save holds it at once.
    await save(_process(world, shared), "c", 0)


@pytest.mark.asyncio
async def test_a_save_waiting_too_long_for_another_is_refused(world, monkeypatch):
    await imported(world)
    target = await editable(world)
    shared = MemorySlots()
    monkeypatch.setattr(history_module, "WAIT_SECONDS", 0.1)
    held = asyncio.Event()

    async def long_save() -> None:
        async with _process(world, shared).writing(target):
            held.set()
            await asyncio.sleep(0.5)

    saving = asyncio.create_task(long_save())
    await held.wait()
    with pytest.raises(OntologyChangedError, match="being saved by someone else"):
        async with _process(world, shared).writing(target):
            pass
    await saving


@pytest.mark.asyncio
async def test_a_save_goes_on_when_the_coordination_store_cannot_be_reached(world):
    await imported(world)
    target = await editable(world)

    class Unreachable(MemorySlots):
        def acquire(self, pool, size, ttl_seconds):
            raise ConnectionError("key-value store down")

    process = OntologyHistory(
        history(world)._versions, history(world)._read, slots=lambda: Unreachable()
    )
    async with process.writing(target):
        pass


@pytest.mark.asyncio
async def test_a_save_answers_its_own_version_never_a_later_one(world):
    """What the caller names next is what it saved, even when another save lands before
    it answers; a save that changes nothing answers the version it found."""
    await imported(world)
    target = await editable(world)

    async def save(iri: str, label: str, wait: float) -> int | None:
        await world.service.update_term(target, iri, label=label)
        await asyncio.sleep(wait)
        return world.service.saved_version(target)

    mine, theirs = await asyncio.gather(
        save(str(ex("Cat")), "Kitten", 0.2), save(str(ex("Keeper")), "Zookeeper", 0)
    )
    assert (mine, theirs) == (2, 3)

    async def unchanged() -> int | None:
        await world.service.update_term(target, str(ex("Cat")), label="Kitten")
        return world.service.saved_version(target)

    assert await asyncio.create_task(unchanged()) == 3


@pytest.mark.asyncio
async def test_each_saved_version_is_told_to_the_ontologys_readers(world, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary import (
        ontology_versions_socket as socket,
    )
    from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime

    with world.acting("member"):
        await imported(world)
    target = await editable(world)
    emit = AsyncMock()
    monkeypatch.setattr(runtime.sio, "emit", emit)
    monkeypatch.setattr(history(world), "_announce", socket.announce_to_readers)
    with world.acting("member"):
        await world.service.update_term(target, str(ex("Cat")), label="Kitten")
        await world.service.update_term(target, str(ex("Cat")), label="Kitten")
    emit.assert_awaited_once()
    event, data = emit.await_args.args
    assert event == "ontology.version"
    assert emit.await_args.kwargs == {"room": socket.ontology_room(ZOO)}
    assert data["ontology"] == ZOO and data["version"] == 2 and data["action"] == "updated"
    # Who saved it, as the history lists it.
    listed = (await versions(world))[0]
    assert (data["author_id"], data["author_name"]) == ("member", listed.author_name)

    async def broken(ontology, version) -> None:
        raise RuntimeError("no socket")

    # Telling never undoes a save.
    monkeypatch.setattr(history(world), "_announce", broken)
    await world.service.update_term(target, str(ex("Cat")), label="Lion")
    assert [v.number for v in await versions(world)][0] == 3
    # What a page that was away compares with (``follow_ontologies``).
    assert await history(world).latest([ZOO, "https://example.org/none"]) == {ZOO: 3}


@pytest.mark.asyncio
async def test_a_change_made_outside_nexus_is_held_whole_by_the_next_version(world):
    await imported(world)
    with as_service_account("api"):
        world.store.insert(Graph().add((ex("Bird"), RDF.type, OWL.Class)), graph_name=URIRef(ZOO))
    target = await editable(world)
    await world.service.update_term(target, str(ex("Cat")), label="Kitten")
    latest = (await versions(world))[0]
    assert latest.checkpoint
    assert set(await content(world, 2)) == set(world.graph(ZOO))


# -- compared, downloaded, restored -----------------------------------------------------------


@pytest.mark.asyncio
async def test_two_versions_compare_by_the_terms_added_removed_and_changed(world):
    await maintained(world)
    target = await editable(world)
    with world.acting("member"):
        await world.service.add_class(target, "Bird", "Has feathers", None)
    found = {v.number: v for v in await versions(world)}
    compared = await world.service.compare_versions(target, found[5].id, found[1].id)
    assert [t.iri for t in compared.added] == [str(ex("Bird"))]
    assert [(t.iri, t.type) for t in compared.removed] == [(str(ex("Food")), "entity")]
    changed = {t.iri: t for t in compared.changed}
    # Its label, and the restriction naming Food that Food's deletion took from it.
    assert changed[str(ex("Cat"))].properties == (str(RDFS.label), str(RDFS.subClassOf))
    assert changed[ZOO].type == "ontology"
    # Against the version before, by default.
    last = await world.service.compare_versions(target, found[5].id)
    assert (last.base.number, [t.label for t in last.added], last.removed, last.changed) == (
        4,
        ["Bird"],
        [],
        [],
    )
    first = await world.service.compare_versions(target, found[1].id)
    # Its seven terms and its header.
    assert first.base is None and len(first.added) == 8
    with pytest.raises(OntologyVersionNotFoundError):
        await world.service.compare_versions(target, "nope")


@pytest.mark.asyncio
async def test_a_version_downloads_as_turtle(world):
    await maintained(world)
    target = await editable(world)
    first = (await versions(world))[-1]
    export = await world.service.version_turtle(target, first.id)
    assert export.filename == "zoo-v1.ttl"
    assert isomorphic(Graph().parse(data=export.content.decode(), format="turtle"), parsed(SOURCE))


@pytest.mark.asyncio
async def test_restoring_the_first_version_gives_back_the_import_and_keeps_the_later_ones(world):
    await maintained(world)
    target = await editable(world)
    first = (await versions(world))[-1]
    with world.acting("member"):
        restored, changed = await world.service.restore_version(target, first.id, base_version=4)
    assert changed
    assert isomorphic(world.graph(ZOO), parsed(SOURCE))
    found = await versions(world)
    assert [(v.number, v.action, v.restored_from, v.author_id) for v in found[:1]] == [
        (5, "restored", 1, "member")
    ]
    assert [v.number for v in found] == [5, 4, 3, 2, 1]
    # The catalog entry follows the header restored.
    assert restored.label == "Zoo"
    assert world.service._registry.get(ZOO).label == "Zoo"
    # Restoring what it holds already changes nothing.
    _same, changed = await world.service.restore_version(target, first.id)
    assert not changed
    assert len(await versions(world)) == 5
    # A later version restores just as well.
    renamed = next(v for v in found if v.number == 4)
    await world.service.restore_version(target, renamed.id)
    assert set(world.graph(ZOO)) == set(await content(world, 4))


@pytest.mark.asyncio
async def test_restoring_an_ontology_made_in_nexus_keeps_one_modified_date(world):
    made = await world.create("member", "ws-1", "Sales")
    target = await editable(world, made.iri)
    await world.service.add_class(target, "Deal", None, None)
    first = (await versions(world, made.iri))[-1]
    await world.service.restore_version(target, first.id)
    graph = world.graph(made.iri)
    assert not list(graph.subjects(RDF.type, OWL.Class))
    assert len(list(graph.objects(URIRef(made.iri), DCTERMS.modified))) == 1


# -- deleting, purging ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deleting_an_ontology_retires_its_history_purged_30_days_later(world):
    await maintained(world)
    old = await versions(world)
    await world.service.delete_ontology(await editable(world))
    store = history(world)._versions
    assert await store.head(ZOO) is None
    assert await history(world).latest([ZOO]) == {}
    # Imported again: a history of its own.
    await imported(world)
    assert [(v.number, v.action) for v in await versions(world)] == [(1, "imported")]
    assert await store.get(ZOO, old[0].id) is None
    # Kept 30 days, then purged.
    assert await history(world).purge(utc_now() + timedelta(days=29)) == 0
    assert await history(world).purge(utc_now() + timedelta(days=31)) == 1
    assert [v.number for v in await versions(world)] == [1]


# -- 1,000 versions ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_thousand_versions_list_by_pages_and_each_rebuilds_from_a_checkpoint(world):
    store = history(world)._versions
    iri = "https://example.org/long"
    content = Graph().add((URIRef(iri), RDF.type, OWL.Ontology))
    for number in range(1, 1001):
        term = URIRef(f"{iri}/T{number}")
        added = Graph().add((term, RDF.type, OWL.Class))
        if is_checkpoint(number):
            content += added
            payload = Graph()
            payload += content
        else:
            content += added
            payload = added
        await store.append(
            iri,
            "ws-1",
            NewVersion(
                number=number,
                author_id="member",
                created_at=datetime(2026, 1, 1) + timedelta(minutes=number),
                action="added",
                triples=len(content),
                removed=Graph(),
                added=payload,
                checkpoint=is_checkpoint(number),
            ),
        )
    first, total = await store.page(iri, limit=50)
    assert total == 1000
    assert [v.number for v in first] == list(range(1000, 950, -1))
    seen, before = [], None
    while True:
        page, _total = await store.page(iri, before=before, limit=200)
        if not page:
            break
        seen += [v.number for v in page]
        before = page[-1].number
    assert seen == list(range(1000, 0, -1))
    chain = await store.contents(iri, 999)
    assert len(chain) <= CHECKPOINT_EVERY and chain[0].checkpoint
    assert len(rebuild(chain)) == 1 + 999
    # Compared with the version before (read with it), and with one before its checkpoint.
    long = SimpleNamespace(iri=iri, label="Long")
    target, before, early = [await store.numbered(iri, n) for n in (999, 998, 10)]
    assert (await history(world).compare(long, target.id)).base.number == 998
    assert len((await history(world).compare(long, target.id, before.id)).added) == 1
    assert len((await history(world).compare(long, target.id, early.id)).added) == 989


def test_stored_triples_keep_their_blank_nodes_from_one_version_to_the_next():
    node = BNode("abc")
    graph = Graph().add((ex("Cat"), RDFS.subClassOf, node)).add((node, RDF.type, OWL.Restriction))
    assert set(decode(encode(graph))) == set(graph)
    assert len(decode(encode(Graph()))) == 0


# -- the routes ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_history_routes_list_compare_download_and_restore(world, routes):
    await maintained(world)
    AUTHZ.forget_offers()
    async with client(routes, "member") as http_client:
        listed = await http_client.get(_url("/versions", ontology=ZOO, limit="3"))
        assert listed.status_code == 200, listed.text
        page = listed.json()
        assert [v["number"] for v in page["items"]] == [4, 3, 2]
        assert (page["total"], page["latest"], page["next_before"]) == (4, 4, 2)
        assert page["items"][0]["created_at"].endswith(("Z", "+00:00"))
        rest = await http_client.get(_url("/versions", ontology=ZOO, before="2"))
        assert [v["number"] for v in rest.json()["items"]] == [1]
        assert rest.json()["next_before"] is None
        first = rest.json()["items"][0]["id"]
        compared = await http_client.get(
            _url("/versions/compare", ontology=ZOO, target=page["items"][0]["id"], base=first)
        )
        assert compared.status_code == 200, compared.text
        assert [t["label"] for t in compared.json()["removed"]] == ["Food"]
        download = await http_client.get(_url("/versions/export", ontology=ZOO, version=first))
        assert download.status_code == 200, download.text
        assert 'filename="zoo-v1.ttl"' in download.headers["content-disposition"]
        assert isomorphic(Graph().parse(data=download.text, format="turtle"), parsed(SOURCE))
        # A change from an older version is refused; from the latest, saved.
        stale = await http_client.patch(
            _url("/terms"),
            json={"ontology": ZOO, "iri": str(ex("Cat")), "label": "Lion", "base_version": 3},
        )
        assert stale.status_code == 409
        saved = await http_client.patch(
            _url("/terms"),
            json={"ontology": ZOO, "iri": str(ex("Cat")), "label": "Lion", "base_version": 4},
        )
        assert (saved.status_code, saved.json()["version"]) == (200, 5)
        # A term added answers its version too: the next change names it.
        added = await http_client.post(
            _url("/entity"), json={"ontology": ZOO, "name": "Bird", "base_version": 5}
        )
        assert (added.status_code, added.json()["version"]) == (200, 6), added.text
        restored = await http_client.post(
            _url("/versions/restore", ontology=ZOO, version=first), json={"base_version": 6}
        )
        assert restored.status_code == 200, restored.text
        assert (restored.json()["changed"], restored.json()["version"]) == (True, 7)
        missing = await http_client.get(_url("/versions/export", ontology=ZOO, version="nope"))
        assert missing.status_code == 404
        module = await http_client.get(_url("/versions", ontology=world.module))
        assert module.status_code == 404
    assert isomorphic(world.graph(ZOO), parsed(SOURCE))
    assert routes.state.recorded[-1] == ("ws-1", "updated", "ontology", ZOO)


@pytest.mark.asyncio
async def test_the_history_follows_the_ontologys_access(world, routes):
    await imported(world)
    await MEMBERSHIPS.grant("member", "admin", world.nexus.containers["ws-2"])
    await world.offers.give_ontology(_user("member"), "ws-2", ZOO)
    AUTHZ.forget_offers()
    first = (await versions(world))[0].id

    def calls(workspace: str):
        return (
            ("get", _url("/versions", workspace, ontology=ZOO), None),
            ("get", _url("/versions/compare", workspace, ontology=ZOO, target=first), None),
            ("get", _url("/versions/export", workspace, ontology=ZOO, version=first), None),
            ("post", _url("/versions/restore", workspace, ontology=ZOO, version=first), {}),
        )

    async def answers(user: str, workspace: str) -> list[int]:
        found = []
        async with client(routes, user) as http_client:
            for method, url, body in calls(workspace):
                kwargs = {"json": body} if body is not None else {}
                response = await http_client.request(method.upper(), url, **kwargs)
                found.append(response.status_code)
        return found

    # A workspace given it to read reads its history, and restores nothing.
    assert await answers("member2", "ws-2") == [200, 200, 200, 409]
    # Its pages follow the ontology's new versions; a workspace that does not read it, not.
    assert await followed_ontologies(world.service, "member2", "ws-2") == [ZOO]
    assert await followed_ontologies(world.service, "other", "ws-9") == []
    # A reader of the workspace that made it may not restore (IAM).
    assert (await answers("viewer", "ws-1"))[3] == 403
    # A workspace that does not read it: not found there.
    assert await answers("other", "ws-9") == [404, 404, 404, 404]
    # Given back: who lost the ontology lost its history too.
    await world.offers.take_ontology(_user("member"), "ws-2", ZOO)
    AUTHZ.forget_offers()
    assert await answers("member2", "ws-2") == [404, 404, 404, 404]
    assert await followed_ontologies(world.service, "member2", "ws-2") == []
    assert [v.number for v in await versions(world)] == [1]
