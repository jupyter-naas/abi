"""Who reads the platform's graphs, decided by a real IAM."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__iam import (  # noqa: E501
    SID,
    PlatformGraphAccessSecondaryAdapterIam,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import PlatformGraph
from naas_abi.apps.nexus.graph_policy_config import (
    PLATFORM_GRAPH,
    organization_graph,
    workspace_graph,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.triple_store.iam_catalog import SERVICE
from rdflib import URIRef


def _graph(org: str | None, label: str = "") -> PlatformGraph:
    uri = PLATFORM_GRAPH if org is None else organization_graph(org)
    return PlatformGraph(URIRef(uri), label or (org or "Platform"), "", org)


PLATFORM, ACME, GLOBEX = _graph(None), _graph("acme"), _graph("globex")
WS = PlatformGraph(URIRef(workspace_graph("ws")), "Ws", "", "acme", "ws")
EVERY = [str(g.uri) for g in (PLATFORM, ACME, GLOBEX, WS)]


@pytest.fixture
def iam(nexus_iam):
    """Two organizations; in Acme an admin, an owner, and a workspace that reads all of
    its organization's graphs, with a member and an admin of its own."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.given_graphs import read_all_names

    for org in ("acme", "globex"):
        nexus_iam.grouped_org(org)
    container = nexus_iam.workspace("acme", "ws")
    nexus_iam.grouped_workspace(
        "acme", "ws", offer=Offer.of(features=["graph"], graphs_all=read_all_names(container))
    )
    nexus_iam.platform_admin("root")
    return nexus_iam


def _join(nexus_iam, user: str, group: str) -> None:
    # Past the service's check that the person belongs to the container already.
    nexus_iam.iam.store.add_group_member(group, nexus_iam.principal(user))
    nexus_iam.iam._changed()


def _leave(nexus_iam, user: str, group: str) -> None:
    nexus_iam.iam.store.remove_group_member(group, nexus_iam.principal(user))
    nexus_iam.iam._changed()


def _readable(user: str) -> set[str]:
    listed = graph_iam.allowed("ListGraphs", EVERY, user=user)
    queried = graph_iam.allowed("Query", EVERY, user=user)
    assert listed == queried
    return queried


def _policies(nexus_iam) -> list:
    with as_service_account("api"):
        found = nexus_iam.iam.list_policies(limit=500).items
    return [p for p in found if any(s.sid == SID for s in p.document.statements)]


@pytest.mark.asyncio
async def test_the_admins_read_the_graph_about_what_they_administer_and_no_one_else(iam) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
        org_container,
        workspace_container,
    )

    acme = await CONTAINER_DEFAULTS.record_of(org_container("acme"))
    globex = await CONTAINER_DEFAULTS.record_of(org_container("globex"))
    workspace = await CONTAINER_DEFAULTS.record_of(workspace_container("acme", "ws"))
    _join(iam, "alice", acme.admins_group_id)
    _join(iam, "carol", globex.admins_group_id)
    _join(iam, "bob", acme.members_group_id)
    _join(iam, "dora", workspace.members_group_id)
    _join(iam, "erin", workspace.admins_group_id)
    access = PlatformGraphAccessSecondaryAdapterIam()

    await access.allow([PLATFORM, ACME, GLOBEX, WS])

    # Its organization's admins administer the workspace too.
    assert _readable("alice") == {str(ACME.uri), str(WS.uri)}
    assert _readable("erin") == {str(WS.uri)}
    assert _readable("carol") == {str(GLOBEX.uri)}
    assert _readable("root") == set(EVERY)
    # A member of Acme, one of a workspace reading every graph of Acme.
    for user in ("bob", "dora", "stranger"):
        assert _readable(user) == set()
    for action in ("Insert", "Remove", "ClearGraph", "DropGraph"):
        for user in ("alice", "erin", "root"):
            assert graph_iam.allowed(action, EVERY, user=user) == set()

    # Alice is no longer an admin of Acme, Bob is; Erin no longer one of the workspace.
    _leave(iam, "erin", workspace.admins_group_id)
    _leave(iam, "alice", acme.admins_group_id)
    _join(iam, "bob", acme.admins_group_id)
    await access.allow([PLATFORM, ACME, GLOBEX, WS])
    assert _readable("alice") == _readable("erin") == set()
    assert _readable("bob") == {str(ACME.uri), str(WS.uri)}


@pytest.mark.asyncio
async def test_an_explicit_deny_still_wins(iam) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container

    acme = await CONTAINER_DEFAULTS.record_of(org_container("acme"))
    _join(iam, "alice", acme.admins_group_id)
    await PlatformGraphAccessSecondaryAdapterIam().allow([ACME])
    iam.deny("alice", [f"{SERVICE}:*"], [graph_iam.graph_name(str(ACME.uri))], None)

    assert _readable("alice") == set()


@pytest.mark.asyncio
async def test_allowing_again_changes_nothing_and_follows_the_organizations(iam) -> None:
    access = PlatformGraphAccessSecondaryAdapterIam()
    await access.allow([PLATFORM, ACME, GLOBEX])
    before = {(p.id, p.revision) for p in _policies(iam)}
    assert len(before) == 2

    await access.allow([PLATFORM, ACME, GLOBEX])
    assert {(p.id, p.revision) for p in _policies(iam)} == before

    # Globex is deleted, Acme renamed.
    await access.allow([PLATFORM, _graph("acme", "Acme Group")])
    [policy] = _policies(iam)
    assert policy.name == "Acme Group knowledge graph"
    assert policy.id in {id for id, _ in before}


@pytest.mark.asyncio
async def test_a_graph_placed_in_a_workspace_is_not_the_platforms(iam) -> None:
    access = PlatformGraphAccessSecondaryAdapterIam()
    uris = [ACME.uri, GLOBEX.uri]
    assert await access.foreign(uris) == set()

    with as_service_account("api"):
        iam.iam.put_placement(
            SERVICE, graph_iam.graph_id(str(ACME.uri)), iam.workspace("acme", "ws")
        )
    assert await access.foreign(uris) == {ACME.uri}
