from __future__ import annotations

import datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.models import (
    AgentConfigModel,
    AppConfigModel,
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import with_every_file
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer, offer_document
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__postgres import (  # noqa: E501
    IdentitySourceSecondaryAdapterPostgres,
    offered,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import IdentityOffer
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.policy import POLICY_VERSION
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

T0 = datetime.datetime(2026, 5, 1, 9, 30)
T1 = datetime.datetime(2026, 5, 2, 9, 30)

_TABLES = (
    UserModel,
    OrganizationModel,
    WorkspaceModel,
    AppConfigModel,
    AgentConfigModel,
)


@pytest.mark.asyncio
async def test_load_snapshot_reads_every_identity_table(tmp_path, nexus_iam) -> None:
    # Roles are IAM's: the snapshot mirrors its attachments, not the old rows.
    nexus_iam.grant("usr-2", "admin", nexus_iam.org("org-1"))
    nexus_iam.grant("usr-2", "admin", nexus_iam.workspace("org-1", "ws-1"))
    # A role in one of the org's workspaces only: linked to the org, no org role.
    nexus_iam.grant("usr-3", "viewer", nexus_iam.workspace("org-1", "ws-1"))
    nexus_iam.platform_admin("usr-1")
    # An organization that allows its workspaces everything but one feature.
    allowed = Offer.of(
        features=["files", "chat"], modules=["bob", "acme.crm"], ontologies=["*"], models=["*"]
    )
    policy_id = nexus_iam.grouped_org("org-1").access_policy_id
    with as_service_account("api"):
        policy = nexus_iam.iam.get_policy(policy_id)
        nexus_iam.iam.update_policy(
            policy_id, expected_revision=policy.revision, document=offer_document(allowed)
        )
    nexus_iam.grouped_workspace(
        "org-1",
        "ws-1",
        offer=Offer.of(
            features=["files", "chat", "maps"],
            agents=[("bob", "BobAgent")],
            modules=["acme.crm"],
            ontologies=["naas_abi:BFO7Buckets.ttl"],
            ontologies_org=["http://ontology.naas.ai/Fleet"],
            models=["*"],
            graphs_read=["abi:triple_store:graph/http%3A%2F%2Fex.org%2Fg"],
        ),
    )
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}")
    async with engine.begin() as conn:
        for model in _TABLES:
            await conn.run_sync(model.__table__.create)
    session = async_sessionmaker(engine, expire_on_commit=False)()
    session.add_all(
        [
            UserModel(
                id="usr-1",
                email="alice@example.com",
                name="Alice",
                organization="Acme",
                job_title="CTO",
                is_superadmin=True,
                created_at=T0,
            ),
            UserModel(id="usr-2", email="bob@example.com", name="Bob", created_at=T1),
            OrganizationModel(
                id="org-1",
                name="Acme Group",
                slug="acme-group",
                owner_id="usr-1",
                primary_color="#0057B8",
                created_at=T0,
            ),
            WorkspaceModel(
                id="ws-1",
                name="Acme",
                slug="acme",
                owner_id="usr-1",
                organization_id="org-1",
                background_image_url="bg.webp",
                created_at=T0,
            ),
            AppConfigModel(id="app-1", workspace_id="ws-1", app_id="external.acme:web"),
            AgentConfigModel(
                id="agc-1",
                workspace_id="ws-1",
                name="Bob",
                class_name="BobAgent",
                module_path="bob",
                is_default=1,
            ),
            # Another agent of the workspace's roster: not the default, so not mirrored.
            AgentConfigModel(
                id="agc-2",
                workspace_id="ws-1",
                name="Abi",
                class_name="AbiAgent",
                module_path="naas_abi",
                is_default=0,
            ),
        ]
    )
    await session.commit()

    snapshot = await IdentitySourceSecondaryAdapterPostgres(session).load_snapshot()
    await session.close()
    await engine.dispose()

    alice = snapshot.users[0]
    assert (alice.id, alice.name, alice.email, alice.created_at) == (
        "usr-1",
        "Alice",
        "alice@example.com",
        T0,
    )
    assert (alice.organization, alice.job_title, alice.is_superadmin) == ("Acme", "CTO", True)
    assert [u.id for u in snapshot.users] == ["usr-1", "usr-2"]

    [org] = snapshot.organizations
    assert (org.id, org.slug, org.owner_id, org.profile["primary_color"]) == (
        "org-1",
        "acme-group",
        "usr-1",
        "#0057B8",
    )
    assert [(m.organization_id, m.user_id, m.role) for m in snapshot.organization_memberships] == [
        ("org-1", "usr-2", "admin"),
        ("org-1", "usr-3", None),
    ]

    [ws] = snapshot.workspaces
    assert (ws.id, ws.slug, ws.organization_id, ws.owner_id) == ("ws-1", "acme", "org-1", "usr-1")
    assert ws.settings["background_image_url"] == "bg.webp"
    assert [(m.workspace_id, m.user_id, m.role) for m in snapshot.memberships] == [
        ("ws-1", "usr-2", "admin"),
        ("ws-1", "usr-3", "viewer"),
    ]
    assert [(a.workspace_id, a.app_id) for a in snapshot.app_configs] == [
        ("ws-1", "external.acme:web")
    ]
    # Only the workspace's default agent: one row per agent per workspace would make
    # the graph scale with workspaces x agents (25k rows on 115 workspaces).
    [agent] = snapshot.agent_configs
    assert (agent.id, agent.class_name, agent.is_default) == ("agc-1", "BobAgent", True)

    assert snapshot.offers == [
        IdentityOffer(
            workspace_id="ws-1",
            features=("chat", "files"),
            agents=(("acme.crm", "*"), ("bob", "BobAgent")),
            apps=(("acme.crm", "*"),),
            ontologies=("http://ontology.naas.ai/Fleet", "naas_abi:BFO7Buckets.ttl"),
            models=("*",),
            graphs=("http://ex.org/g",),
        )
    ]


CONTAINER = workspace_container("org-1", "ws-1")


def _access(every_file: bool = False, **offer) -> dict:
    return with_every_file(offer_document(Offer.of(**offer)), every_file)


def test_what_the_organization_does_not_allow_is_not_offered() -> None:
    access = _access(
        features=["chat", "files"],
        agents=[("bob", "BobAgent"), ("naas_abi", "AbiAgent")],
        ontologies=["a:one.ttl", "a:two.ttl"],
        models=["*"],
    )
    # An organization allowing every ontology file keeps the rest of its limits.
    above = _access(True, features=["chat"], modules=["bob"], models=["gpt-5"])
    offer = offered([access, above], CONTAINER)

    assert offer.features == {"chat"}
    assert offer.agents == {("bob", "BobAgent")}
    assert offer.ontologies == {"a:one.ttl", "a:two.ttl"}
    assert offer.models == {"*"}  # every model the organization allows
    assert offered([access], CONTAINER).features == {"chat", "files"}


def test_a_policy_that_is_no_allow_list_yet_says_nothing() -> None:
    wildcard = {
        "version": POLICY_VERSION,
        "statements": [{"effect": "Allow", "actions": ["*"], "resources": ["*"]}],
    }
    assert offered([wildcard], CONTAINER) is None
