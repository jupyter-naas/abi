"""The datasets and vector collections a workspace is given (#1935): the ``GivenDatasets``
and ``GivenVectors`` sections of "<W> access". What they give reaches the workspace's
people, within their level there, while they belong to it; only who holds a name gives
it (IAM's held check), a workspace's admin takes it back.

A real IAM (``NexusIam``) with an organization and two workspaces made as Nexus makes
them, memberships given through ``MEMBERSHIPS``, the offer written through the offer
service as the caller. Nothing is mocked."""

from __future__ import annotations

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    FeatureAccessService,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import given_datasets, given_vectors
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_document,
    offer_of,
    with_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.testing import MemoryAudit
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, PermissionDeniedError
from naas_abi_core.services.iam.policy import MAX_PATTERNS

OFFER = Offer.of(features=["datasets", "vectors", "chat"])
SALES = nexus_resource("dataset", id=["sales"])
ORDERS = nexus_resource("dataset", id=["sales", "orders"])
DOCS = nexus_resource("vector_collection", id="docs")


# -- the sections ------------------------------------------------------------------------


def test_a_given_namespace_names_itself_and_its_datasets_and_reads_back():
    document = offer_document(Offer.of(features=["datasets"], datasets=["sales", "hr/pay"]))
    (given,) = [s for s in document["statements"] if s["sid"] == given_datasets.GIVEN_SID]
    assert given["effect"] == "Allow"
    assert given["actions"] == list(given_datasets.ACTIONS)
    # Absolute names: a given statement, IAM's (no ``${scope}``).
    assert given["resources"] == [
        nexus_resource("dataset", id=["hr"]),
        nexus_resource("dataset", id=["hr", "pay"]),
        SALES,
        f"{SALES}/*",
    ]
    # And the kernel's names of the same: the dataset service decides every read too.
    (data,) = [s for s in document["statements"] if s["sid"] == given_datasets.DATA_SID]
    assert data["actions"] == list(given_datasets.DATA_ACTIONS)
    assert data["resources"] == [
        "abi:dataset:dataset/hr/pay",
        "abi:dataset:dataset/sales/*",
        "abi:dataset:namespace/hr",
        "abi:dataset:namespace/sales",
    ]
    assert offer_of(document).datasets == frozenset({"sales", "hr/pay"})


def test_a_given_collection_is_its_absolute_name_and_reads_back():
    document = offer_document(Offer.of(features=["vectors"], vectors=["docs"]))
    (given,) = [s for s in document["statements"] if s["sid"] == given_vectors.GIVEN_SID]
    assert (given["effect"], given["resources"]) == ("Allow", [DOCS])
    (data,) = [s for s in document["statements"] if s["sid"] == given_vectors.DATA_SID]
    assert data["resources"] == [
        "abi:vector_store:collection/docs",
        "abi:vector_store:vector/docs/*",
    ]
    assert offer_of(document).vectors == frozenset({"docs"})


def test_giving_past_the_pattern_limit_writes_parts_and_keeps_the_rest():
    many = [f"ns{i:03}" for i in range(MAX_PATTERNS)]  # two names each
    statements = given_datasets.statements(given=many, closed=["hr"])
    assert [s["sid"] for s in statements] == [
        "GivenDatasets",
        "GivenDatasets2",
        "GivenDatasetData",
        "GivenDatasetData2",
        "OfferDatasetsDeny",
    ]
    document = with_offer(offer_document(OFFER), Offer.of(features=OFFER.features, datasets=many))
    assert offer_of(document).datasets == frozenset(many)
    assert offer_of(document).features == OFFER.features
    collections = [f"c{i:03}" for i in range(MAX_PATTERNS + 1)]
    assert [s["sid"] for s in given_vectors.statements(given=collections)] == [
        "GivenVectors",
        "GivenVectors2",
        "GivenVectorData",
        "GivenVectorData2",
        "GivenVectorData3",
    ]


# -- what IAM decides --------------------------------------------------------------------


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-1", "Acme")
        alpha = nexus.grouped_workspace("org-1", "ws-1", "Alpha", offer=OFFER)
        beta = nexus.grouped_workspace("org-1", "ws-2", "Beta", offer=OFFER)
        for person in ("member", "viewer", "wadmin", "late", "stranger", "beta"):
            nexus.user(person)
        nexus.platform_admin("root")
        nexus.W = alpha.container  # type: ignore[attr-defined]
        nexus.alpha = alpha  # type: ignore[attr-defined]
        nexus.W2 = beta.container  # type: ignore[attr-defined]
        yield nexus
    CONTAINER_DEFAULTS.forget_grouped()


@pytest_asyncio.fixture
async def team(world):
    await MEMBERSHIPS.grant("member", "member", world.W)
    await MEMBERSHIPS.grant("viewer", "viewer", world.W)
    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    await MEMBERSHIPS.grant("beta", "member", world.W2)
    return world


class _NoStore:
    async def managed_among(self, policy_ids):  # noqa: ANN001 - unused here
        return {}


@pytest.fixture
def offers() -> FeatureAccessService:
    return FeatureAccessService(
        EngineIamGateway(),
        _NoStore(),  # type: ignore[arg-type]
        MemoryAudit(),
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: ["datasets", "vectors", "chat"],
    )


def _may(world, user: str, action: str, resource: str) -> bool:
    qualified = action if ":" in action else f"nexus:{action}"
    with use_call_context(NexusIam.context(user)):
        return world.iam.authorize(qualified, resource).allowed


def _reads(world, user: str) -> dict[str, bool]:
    """Nexus's decisions and the kernel's (the dataset service, the vector store)."""
    return {
        "namespace": _may(world, user, "ListDatasets", SALES),
        "dataset": _may(world, user, "QueryDataset", ORDERS),
        "collection": _may(world, user, "SearchVectorCollection", DOCS),
        "kernel dataset": _may(world, user, "dataset:Query", "abi:dataset:dataset/sales/orders"),
        "kernel collection": _may(
            world, user, "vector_store:Search", "abi:vector_store:collection/docs"
        ),
    }


ALL = dict.fromkeys(
    ("namespace", "dataset", "collection", "kernel dataset", "kernel collection"), True
)
NONE = dict.fromkeys(ALL, False)


async def _give(offers, user: str, workspace: str = "ws-1") -> None:
    await offers.set_datasets(user, workspace, {"sales": True})
    await offers.set_vectors(user, workspace, {"docs": True})


@pytest.mark.asyncio
async def test_nothing_is_open_by_default_and_a_gift_reaches_the_workspaces_people(team, offers):
    for user in ("member", "viewer", "wadmin", "beta", "stranger"):
        assert _reads(team, user) == NONE, user
    await _give(offers, "root")
    for user in ("member", "viewer", "wadmin"):
        assert _reads(team, user) == ALL, user
    # Not another workspace's people, nor a stranger's.
    assert _reads(team, "beta") == NONE
    assert _reads(team, "stranger") == NONE


@pytest.mark.asyncio
async def test_joining_or_leaving_the_workspace_gives_or_takes_it_at_the_next_decision(
    team, offers
):
    await _give(offers, "root")
    assert _reads(team, "late") == NONE
    await MEMBERSHIPS.grant("late", "member", team.W)
    assert _reads(team, "late") == ALL
    await MEMBERSHIPS.revoke("late", team.W)
    assert _reads(team, "late") == NONE
    await MEMBERSHIPS.revoke("member", team.W)
    assert _reads(team, "member") == NONE


@pytest.mark.asyncio
async def test_a_given_statement_gives_no_more_than_the_persons_level(team):
    # Written by hand, every Nexus action on the collection: still a member's level.
    with as_service_account("api"):
        policy = team.iam.get_policy(team.alpha.access_policy_id)
        document = with_offer(policy.document, offer_of(policy.document))
        statements = [
            *document["statements"],
            {"sid": "GivenVectors", "effect": "Allow", "actions": ["nexus:*"], "resources": [DOCS]},
        ]
        team.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document={**document, "statements": statements},
        )
    assert _may(team, "member", "SearchVectorCollection", DOCS)
    assert not _may(team, "member", "DeleteVectorCollection", DOCS)
    assert not _may(team, "viewer", "DeleteVectorCollection", DOCS)


@pytest.mark.asyncio
async def test_only_who_holds_it_gives_it_and_a_workspace_admin_takes_it_back(team, offers):
    with pytest.raises(PermissionDeniedError):
        await offers.set_datasets("wadmin", "ws-1", {"sales": True})
    with pytest.raises(PermissionDeniedError):
        await offers.set_vectors("wadmin", "ws-1", {"docs": True})
    assert _reads(team, "member") == NONE

    await _give(offers, "root")
    await offers.set_datasets("wadmin", "ws-1", {"sales": False})
    await offers.set_vectors("wadmin", "ws-1", {"docs": False})
    with as_service_account("api"):
        offer = offer_of(team.iam.get_policy(team.alpha.access_policy_id).document)
    assert (offer.datasets, offer.vectors) == (frozenset(), frozenset())
    assert _reads(team, "member") == NONE
    # A member changes nothing (nor reads "<W> access": not found).
    with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
        await offers.set_datasets("member", "ws-1", {"sales": True})
