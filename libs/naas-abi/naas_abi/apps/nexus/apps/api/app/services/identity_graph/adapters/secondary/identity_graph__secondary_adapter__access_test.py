"""What each person's graph is made from (#2347): a real IAM, with a workspace whose groups,
levels and offer are made as Nexus makes them. Nothing is mocked."""

from __future__ import annotations

import datetime

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults
from naas_abi.apps.nexus.apps.api.app.services.iam.given_graphs import read_all_names
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.model_sets import (
    ensure_model_policies,
    model_resource,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam, widen_org
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Known, Offer
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary import (
    identity_graph__secondary_adapter__access as access,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__postgres import (  # noqa: E501
    offer_in_graph,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityMembership,
    IdentityOrganization,
    IdentityOrganizationMembership,
    IdentitySnapshot,
    IdentityUser,
    IdentityWorkspace,
    PersonAccess,
    PlatformSnapshot,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.names import PLATFORM, resource_name

T0 = datetime.datetime(2026, 5, 1, 9, 30)
FLEET, SECRET = "http://ontology.naas.ai/graph/fleet", "http://ontology.naas.ai/graph/secret"
FEATURES = ["chat", "apps", "graph", "ontology"]
OFFER = Offer.of(
    agents=[("people", "a"), ("crm", "*")],
    apps=[("people", "app1")],
    ontologies=["people:Fleet.ttl"],
    models=["*"],
    features=FEATURES,
)
LEVELS = {"viewer": "viewer", "member": "member", "wadmin": "admin"}


@pytest_asyncio.fixture
async def world(monkeypatch):
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():

        async def deployment_known() -> Known:
            return Known(
                models=frozenset({"acme-large", "acme-small"}),
                items={"agents": frozenset({("crm", "open"), ("crm", "secret"), ("hr", "x")})},
            )

        monkeypatch.setattr(access, "deployment_known", deployment_known)
        with as_service_account("api"):
            ensure_model_policies(nexus.iam, ["acme-small"], [])
        org = nexus.grouped_org("org-1", "Acme")
        with as_service_account("api"):
            widen_org(nexus.iam, org, OFFER)
        workspace = nexus.grouped_workspace("org-1", "ws-1", "Alpha", offer=OFFER)
        for person in LEVELS:
            nexus.user(person)
            await MEMBERSHIPS.grant(person, LEVELS[person], workspace.container)
        nexus.user("oadmin")
        await MEMBERSHIPS.grant("oadmin", "admin", org_container("org-1"))
        nexus.W = workspace.container  # type: ignore[attr-defined]
        nexus.access_policy = workspace.access_policy_id  # type: ignore[attr-defined]
        yield nexus


def _snapshot(offer: Offer = OFFER) -> IdentitySnapshot:
    people = (*LEVELS, "oadmin")
    return IdentitySnapshot(
        users=[IdentityUser(p, p.title(), f"{p}@example.org", T0) for p in people],
        organizations=[IdentityOrganization("org-1", "Acme", "acme", None, T0)],
        workspaces=[IdentityWorkspace("ws-1", "Alpha", None, T0, organization_id="org-1")],
        organization_memberships=[
            IdentityOrganizationMembership("om", "org-1", "oadmin", "admin", T0)
        ],
        memberships=[
            IdentityMembership(f"m-{p}", "ws-1", p, level, T0) for p, level in LEVELS.items()
        ],
        offers=[offer_in_graph("ws-1", offer)],
        platform=PlatformSnapshot(host="h", applied_at=T0, enabled_features=FEATURES),
    )


async def _read(offer: Offer = OFFER) -> dict[str, PersonAccess]:
    found = await access.PersonAccessSecondaryAdapterIam().access(_snapshot(offer))
    return {p.user_id: p for p in found}


@pytest.mark.asyncio
async def test_each_person_uses_what_their_level_gives_of_the_offer(world) -> None:
    people = await _read()

    def used(person: str) -> tuple:
        (offer,) = people[person].usable
        return offer.agents, offer.apps, offer.ontologies, offer.models, offer.own_graphs

    every_agent, app = (("crm", "*"), ("people", "a")), (("people", "app1"),)
    fleet = ("people:Fleet.ttl",)
    assert used("viewer") == ((), app, (), (), True)
    # "Every model" is a Member's own set, by name; an admin's is every one.
    assert used("member") == (every_agent, app, fleet, ("acme-small",), True)
    assert used("wadmin") == (every_agent, app, fleet, ("*",), True)
    assert people["member"].usable[0].features == ("apps", "chat", "graph", "ontology")


@pytest.mark.asyncio
async def test_a_refused_item_and_a_closed_graph_are_not_theirs(world) -> None:
    world.deny("member", ["module:UseAgent"], ["${scope}/module:agent/people/a"], world.W)
    world.deny("member", ["triple_store:Query"], ["${scope}/triple_store:graph/x"], world.W)
    (offer,) = (await _read())["member"].usable

    assert offer.agents == (("crm", "*"),)
    # Some of the workspace's graphs, no longer every one.
    assert offer.own_graphs is False


@pytest.mark.asyncio
async def test_what_is_offered_whole_is_named_when_one_of_it_is_refused(world) -> None:
    world.deny("wadmin", ["module:UseAgent"], ["${scope}/module:agent/crm/secret"], world.W)
    world.deny("wadmin", ["model_registry:Chat"], [model_resource("acme-large")], PLATFORM)
    (offer,) = (await _read())["wadmin"].usable

    assert offer.agents == (("crm", "open"), ("people", "a"))
    assert offer.models == ("acme-small",)


@pytest.mark.asyncio
async def test_every_graph_of_the_organization_is_theirs_until_one_is_refused(world) -> None:
    org = org_container("org-1")
    offer = OFFER.merged(Offer.of(graphs_all=read_all_names(org)))
    with as_service_account("api"):
        container_defaults.widen_offer(world.iam, world.access_policy, offer)
    assert (await _read(offer))["member"].usable[0].every_graph is True

    world.deny("member", ["triple_store:Query"], [f"{org}/triple_store:graph/x"], org)
    assert (await _read(offer))["member"].usable[0].every_graph is False


@pytest.mark.asyncio
async def test_a_given_graph_is_theirs_when_iam_lets_them_read_it(world) -> None:
    """The snapshot says both given; IAM was told of one."""
    given = resource_name("triple_store", "graph", FLEET, kind="opaque")
    offer = OFFER.merged(Offer.of(graphs_read=[given]))
    with as_service_account("api"):
        container_defaults.widen_offer(world.iam, world.access_policy, offer)
    said = offer.merged(
        Offer.of(graphs_read=[resource_name("triple_store", "graph", SECRET, kind="opaque")])
    )
    people = await _read(said)
    assert people["member"].usable[0].graphs == (FLEET,)


@pytest.mark.asyncio
async def test_each_right_says_where_it_comes_from_and_how_far_it_goes(world) -> None:
    people = await _read()
    member = people["member"].workspaces["ws-1"]

    assert {(s.policy, s.group) for s in member.sources} == {
        ("builtin.member", "Members"),
        ("Member access", "Members"),
    }
    by = {s.policy: set(s.actions) for s in member.sources}
    assert "nexus:ListFiles" in by["builtin.member"]
    assert by["Member access"] >= {"module:UseAgent", "nexus:UseFeature"}
    # Every right comes from somewhere.
    assert set().union(*by.values()) == set(member.actions)
    assert "nexus:ListFiles" in member.everywhere
    assert {"module:UseAgent", "nexus:DeleteConversation"} <= set(member.on_some)
    assert not set(member.everywhere) & set(member.on_some)

    wadmin = people["wadmin"].workspaces["ws-1"]
    assert ("builtin.admin", "Alpha admins") in {(s.policy, s.group) for s in wadmin.sources}
    organization = people["oadmin"].organizations["org-1"]
    assert ("builtin.admin", "Acme admins") in {(s.policy, s.group) for s in organization.sources}
