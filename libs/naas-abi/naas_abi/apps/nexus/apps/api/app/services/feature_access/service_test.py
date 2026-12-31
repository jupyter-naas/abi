"""Workspace settings > General › Features and Agents/Apps over a real IAM and a
SQLite database: each choice is what the workspace's allow-list, "<W> access",
offers; IAM decides every write as the caller, a Deny elsewhere still wins, and a
statement written on the policy's page is left alone.

Acme offers Chat and Files and the module acme.sales; its workspace Alpha offers Chat
and Files. Olivia owns both (in "Alpha admins", so she holds what Alpha offers); Bob,
Carol and Dave are members of Alpha, and "Alpha members" holds "Alpha access" as the
workspace group will (S2); Erin is given an admin role at Alpha by hand, outside the
groups, so she holds IAM's rights there and no feature; root is a platform admin."""

from __future__ import annotations

from datetime import datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.feature_access.adapters.secondary.postgres import (  # noqa: E501
    SqlFeaturePolicyStore,
)
from naas_abi.apps.nexus.apps.api.app.services.feature_access.port import FeatureChange
from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
    FeatureAccessService,
    OfferChange,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam, widen_above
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
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import OrganizationService
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (  # noqa: E501
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceCreateInput
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam import module_scopes
from naas_abi_core.services.iam.IAMPorts import (
    GrantNotHeldError,
    IAMNotFoundError,
    PermissionDeniedError,
)

NOW = datetime(2026, 1, 1)
FEATURES = ["chat", "files", "marketplace"]
ALPHA = workspace_container("acme", "alpha")
USE = "nexus:UseFeature"


def _features(*keys: str) -> dict:
    return {
        "version": "2026-10-13",
        "statements": [
            {
                "effect": "Allow",
                "actions": [USE],
                "resources": [f"${{scope}}/nexus:feature/{k}" for k in keys],
            }
        ],
    }


def _forget() -> None:
    CONTAINER_DEFAULTS._known.clear()
    CONTAINER_DEFAULTS._missing.clear()
    CONTAINER_DEFAULTS.session_factory = None


@pytest.fixture
def enabled_features() -> list[str]:
    """The deployment's features (a test class may enable more)."""
    return FEATURES


@pytest.fixture
def nexus(enabled_features):
    _forget()
    world = NexusIam(
        FeatureFlagsConfig(enabled_features=enabled_features), features_with_roles=False
    )
    with world.installed():
        yield world
    _forget()


@pytest.fixture
async def acme(nexus, nexus_db):
    """Acme and Alpha made as the routes make them, their offers set."""
    async with nexus_db() as db:
        for user_id in ("olivia", "bob", "carol", "dave", "frank", "erin", "root"):
            db.add(
                UserModel(
                    id=user_id,
                    email=f"{user_id}@example.com",
                    name=user_id.title(),
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        await db.flush()
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name="Acme", slug="acme", owner_id="olivia", now=NOW, org_id="acme"
        )
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        await workspaces.create_workspace(
            WorkspaceCreateInput(
                name="Alpha", slug="alpha", owner_id="olivia", organization_id="acme", id="alpha"
            )
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        org_record = await store.get(org_container("acme"))
        record = await store.get(ALPHA)
    for user_id in ("bob", "carol", "dave"):
        await MEMBERSHIPS.grant(user_id, "member", ALPHA)
    nexus.platform_admin("root")
    with use_call_context(NexusIam.context("root")):
        # Acme and its workspaces may use them ("<O> access").
        acme_offers = offer_document(Offer.of(modules=["acme.sales"], features=["chat", "files"]))
        layer = org_record.access_policy_id
        nexus.iam.update_policy(
            layer, expected_revision=nexus.iam.get_policy(layer).revision, document=acme_offers
        )
        access = nexus.iam.get_policy(record.access_policy_id)
        nexus.iam.update_policy(
            record.access_policy_id,
            expected_revision=access.revision,
            document=offer_document(Offer.of(features=["chat", "files"])),
        )
    # As the workspace group will (S2): everyone in Alpha holds what it offers.
    with as_service_account("api"):
        nexus.iam.attach_policy(record.access_policy_id, record.members_group_id, ALPHA)
    return record


@pytest.fixture
def audit() -> MemoryAudit:
    return MemoryAudit()


@pytest.fixture
def service(nexus_db, audit) -> FeatureAccessService:
    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
    )


def _uses(nexus: NexusIam, user: str, key: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        return nexus.iam.authorize(USE, nexus_resource("feature", container=ALPHA, id=key)).allowed


def _rows(state: dict) -> dict[str, dict]:
    return {row["key"]: row for row in state["features"]}


def _access(nexus: NexusIam, acme) -> object:
    with as_service_account("api"):
        return nexus.iam.get_policy(acme.access_policy_id)


@pytest.mark.asyncio
async def test_everyone_and_nobody_are_what_the_workspaces_access_policy_offers(
    nexus, acme, service, audit
):
    rows = _rows(await service.read("olivia", "alpha"))
    assert (rows["chat"]["choice"], rows["files"]["choice"]) == ("everyone", "everyone")
    assert rows["chat"]["policy"]["id"] == acme.access_policy_id
    assert all(_uses(nexus, user, "chat") for user in ("bob", "carol", "dave", "olivia"))

    state = await service.save(
        "olivia", "alpha", [FeatureChange("chat", "nobody"), FeatureChange("files", "everyone")]
    )
    assert state["errors"] == {}
    rows = _rows(state)
    assert (rows["chat"]["choice"], rows["files"]["choice"]) == ("nobody", "everyone")
    # One policy, the workspace's access: no "Feature · X" policy is made.
    assert offer_of(_access(nexus, acme).document).features == {"files"}
    assert not any(_uses(nexus, user, "chat") for user in ("bob", "dave"))
    # Olivia owns Acme: she holds its offer from above, as before.
    assert _uses(nexus, "olivia", "chat")
    assert audit.phases("feature-access.nobody") == ["requested", "succeeded"]
    with as_service_account("api"):
        names = {p.name for p in nexus.iam.list_policies(scope=ALPHA).items}
    assert not any(name.startswith("Feature · ") for name in names)

    state = await service.save("olivia", "alpha", [FeatureChange("chat", "everyone")])
    assert _rows(state)["chat"]["choice"] == "everyone" and _uses(nexus, "dave", "chat")


@pytest.mark.asyncio
async def test_each_feature_names_the_levels_that_get_it(nexus, acme, service):
    """Offered or not, a feature says whose level has it: what a deployment gives its
    Members and Viewers, every one for a workspace admin."""
    rows = _rows(await service.read("olivia", "alpha"))
    assert rows["chat"]["levels"] == ["admin", "member", "external_viewer"]
    await service.save("olivia", "alpha", [FeatureChange("chat", "nobody")])
    nexus.flags.level_features = {"member": ["apps"], "viewer": ["chat"]}
    rows = _rows(await service.read("olivia", "alpha"))
    assert rows["chat"]["choice"] == "nobody"
    assert rows["chat"]["levels"] == ["admin", "viewer", "external_viewer"]


@pytest.mark.asyncio
async def test_a_feature_given_brings_its_naas_abi_agent_and_takes_it_back(nexus, acme, service):
    """Access › Features: a feature given (Everyone) offers its Naas Abi agent with it (Files:
    the Files agent), taken back with it (Nobody)."""
    files_agent = ("naas_abi", "Files")
    await service.save("olivia", "alpha", [FeatureChange("files", "nobody")])
    # The organization does not offer it: the feature is given alone, without an error.
    state = await service.save("olivia", "alpha", [FeatureChange("files", "everyone")])
    assert state["errors"] == {}
    offer = offer_of(_access(nexus, acme).document)
    assert "files" in offer.features and files_agent not in offer.agents

    # Offered by the organization (naas_abi whole): it comes and goes with the feature. The
    # platform admin widens "<O> access": the organization's admins hold it, and grant only
    # what they hold.
    naas_abi = [OfferChange("agents", "naas_abi", "*", True)]
    with pytest.raises(GrantNotHeldError):
        await service.save_offer("olivia", org_container("acme"), naas_abi)
    await service.save_offer("root", org_container("acme"), naas_abi)
    await service.save("olivia", "alpha", [FeatureChange("files", "nobody")])
    assert files_agent not in offer_of(_access(nexus, acme).document).agents
    state = await service.save("olivia", "alpha", [FeatureChange("files", "everyone")])
    assert state["errors"] == {}
    assert files_agent in offer_of(_access(nexus, acme).document).agents


@pytest.mark.asyncio
async def test_a_cap_keeps_the_workspace_within_its_offer(nexus, acme, service, nexus_db):
    """Issue #1974: a level capped in "<W> access" is written beside the offer; the
    offer is still read, so what the workspace shows stays within it, the platform admin's
    view included, and the cap still denies what is above its level."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.user_features import user_feature_flags

    state = await service.save_levels(
        "olivia", "alpha", "service", {"service:triple_store": "read"}
    )
    assert {row["key"]: row["level"] for row in state["rows"]}["service:triple_store"] == "read"
    document = _access(nexus, acme).document
    assert offer_of(document).features == {"chat", "files"}

    CONTAINER_DEFAULTS.session_factory = nexus_db
    AUTHZ.forget_offers()
    try:
        offer = await AUTHZ.offer_of(ALPHA)
        assert offer is not None and offer.features == {"chat", "files"}
        flags = await user_feature_flags("root", [("acme", "alpha")], FEATURES)
        assert {key for key, on in flags["alpha"].items() if on} <= {"chat", "files", "settings"}
    finally:
        AUTHZ.forget_offers()
    with use_call_context(NexusIam.context("bob")):
        assert not nexus.iam.authorize(
            "triple_store:Insert", f"{ALPHA}/triple_store:graph/g"
        ).allowed


@pytest.mark.asyncio
async def test_only_is_refused_per_feature(nexus, acme, service):
    state = await service.save(
        "olivia",
        "alpha",
        [
            FeatureChange("chat", "only", (nexus.principal("bob"),)),
            FeatureChange("files", "nobody"),
        ],
    )
    assert "not a workspace setting" in state["errors"]["chat"]
    assert set(state["errors"]) == {"chat"}
    assert _rows(state)["chat"]["choice"] == "everyone"
    assert _rows(state)["files"]["choice"] == "nobody"


@pytest.mark.asyncio
async def test_a_newcomer_to_the_workspace_gets_what_it_offers(nexus, acme, service):
    assert not _uses(nexus, "frank", "chat")
    await MEMBERSHIPS.grant("frank", "member", ALPHA)
    assert _uses(nexus, "frank", "chat")
    await MEMBERSHIPS.revoke("frank", ALPHA)
    assert not _uses(nexus, "frank", "chat")


@pytest.mark.asyncio
async def test_a_caller_who_does_not_hold_the_feature_cannot_change_it(nexus, acme, service):
    await service.save("olivia", "alpha", [FeatureChange("chat", "nobody")])
    nexus.grant("erin", "admin", ALPHA)  # IAM's rights at Alpha, outside its groups: no feature
    rows = _rows(await service.read("erin", "alpha"))
    assert not rows["chat"]["editable"] and "do not hold Chat" in rows["chat"]["reason"]
    state = await service.save("erin", "alpha", [FeatureChange("chat", "everyone")])
    assert set(state["errors"]) == {"chat"}
    assert not _uses(nexus, "dave", "chat")
    # Not only this service's rule: IAM refuses her the widening itself.
    access = _access(nexus, acme)
    widened = offer_document(Offer.of(features=["chat", "files"]))
    with use_call_context(NexusIam.context("erin")), pytest.raises(PermissionDeniedError):
        nexus.iam.update_policy(
            acme.access_policy_id, expected_revision=access.revision, document=widened
        )


@pytest.mark.asyncio
async def test_a_feature_the_organization_does_not_offer_is_said_and_refused(nexus, acme, service):
    rows = _rows(await service.read("root", "alpha"))
    assert (rows["chat"]["offered"], rows["marketplace"]["offered"]) == (True, False)
    assert rows["marketplace"]["held"] and rows["marketplace"]["editable"]
    state = await service.save("root", "alpha", [FeatureChange("marketplace", "everyone")])
    assert "not offered in this workspace's organization" in state["errors"]["marketplace"]
    assert _rows(state)["marketplace"]["choice"] == "nobody"


@pytest.mark.asyncio
async def test_a_deny_elsewhere_wins_and_other_policies_are_listed(nexus, acme, service):
    dave = nexus.principal("dave")
    deny = {
        **_features("chat"),
        "statements": [{**_features("chat")["statements"][0], "effect": "Deny"}],
    }
    with use_call_context(NexusIam.context("root")):
        no_chat = nexus.iam.create_policy("No chat for Dave", deny, scope=ALPHA)
        nexus.iam.attach_policy(no_chat.id, dave, ALPHA)
        both = nexus.iam.create_policy(
            "Workspace features", _features("chat", "files"), scope=ALPHA
        )
        nexus.iam.attach_policy(both.id, acme.members_group_id, ALPHA)
    assert not _uses(nexus, "dave", "chat") and _uses(nexus, "carol", "chat")
    rows = _rows(await service.read("olivia", "alpha"))
    also = {(a["name"], a["effect"], a["attached"]) for a in rows["chat"]["also"]}
    assert {("No chat for Dave", "Deny", True), ("Workspace features", "Allow", True)} <= also
    # The workspace's access policy is the choice, never listed beside it.
    assert "Alpha access" not in {a["name"] for a in rows["chat"]["also"]}
    assert rows["chat"]["choice"] == "everyone" and rows["chat"]["editable"]


@pytest.mark.asyncio
async def test_a_feature_allowed_on_the_policy_page_is_shown_read_only(nexus, acme, service):
    access = _access(nexus, acme)
    document = offer_document(Offer.of(features=["files"]))
    document["statements"].append({**_features("chat")["statements"][0], "sid": "ByHand"})
    with use_call_context(NexusIam.context("root")):
        nexus.iam.update_policy(
            acme.access_policy_id, expected_revision=access.revision, document=document
        )
    row = _rows(await service.read("olivia", "alpha"))["chat"]
    assert row["choice"] == "everyone"
    assert row["hand_edited"] and not row["editable"] and "policy page" in row["reason"]
    state = await service.save("olivia", "alpha", [FeatureChange("chat", "nobody")])
    assert "chat" in state["errors"] and _uses(nexus, "dave", "chat")


@pytest.mark.asyncio
async def test_a_batch_naming_an_unknown_feature_or_nobody_changes_nothing(nexus, acme, service):
    for changes in (
        [FeatureChange("chat", "nobody"), FeatureChange("tasks", "everyone")],
        [FeatureChange("chat", "only")],
        [FeatureChange("chat", "everyone"), FeatureChange("chat", "nobody")],
    ):
        with pytest.raises(ValueError):
            await service.save("olivia", "alpha", changes)
    assert _rows(await service.read("olivia", "alpha"))["chat"]["choice"] == "everyone"
    assert await service.managed_among(["pol_none"]) == {}


@pytest.mark.asyncio
async def test_access_policies_still_marks_the_policies_an_older_general_wrote(
    nexus, acme, nexus_db, service, audit
):
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.service import IamAdminService

    with use_call_context(NexusIam.context("root")):
        older = nexus.iam.create_policy("Feature · Chat", _features("chat"), scope=ALPHA)
    await SqlFeaturePolicyStore(nexus_db).put("alpha", "chat", older.id)
    admin = IamAdminService(
        EngineIamGateway(), audit, managed_from=SqlFeaturePolicyStore(nexus_db).managed_among
    )
    listed = (await admin.list_policies("olivia", scope=ALPHA))["items"]
    marks = {p["id"]: p["managed_from"] for p in listed}
    assert marks[older.id] == "general"
    assert marks[acme.access_policy_id] is None


# -- agents, apps, workflows and pipelines ------------------------------------------------


def _uses_agent(nexus: NexusIam, user: str, module: str, name: str) -> bool:
    resource = module_scopes.scope_resource("agent", module, name, container=ALPHA)
    with use_call_context(NexusIam.context(user)):
        return nexus.iam.authorize("module:UseAgent", resource).allowed


@pytest.mark.asyncio
async def test_agents_and_apps_are_offered_in_the_workspaces_access_policy(
    nexus, acme, service, audit
):
    state = await service.read_offer("olivia", "alpha")
    assert state["editable"] and state["offered"]["agents"] == []
    assert not _uses_agent(nexus, "dave", "acme.sales", "SalesAgent")
    # The ceiling: what the organization offers, the settings show that alone (#1690).
    ceiling = state["ceiling"]
    assert ceiling is not None
    assert any(item["module"] == "acme.sales" for item in ceiling["agents"])
    assert not any(item["module"] == "other.module" for k in ceiling for item in ceiling[k])
    state = await service.save_offer(
        "olivia", "alpha", [OfferChange("agents", "acme.sales", "SalesAgent", True)]
    )
    assert state["offered"]["agents"] == [{"module": "acme.sales", "name": "SalesAgent"}]
    assert _uses_agent(nexus, "dave", "acme.sales", "SalesAgent")
    assert not _uses_agent(nexus, "dave", "acme.sales", "OtherAgent")
    assert audit.phases("workspace-offer.update") == ["requested", "succeeded"]
    # Features are kept: one policy, sections apart.
    assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}
    # Beyond what the organization offers: IAM refuses it (it would grant nothing),
    # nothing changes.
    with pytest.raises(ValueError, match="would grant nothing"):
        await service.save_offer(
            "olivia", "alpha", [OfferChange("agents", "other.module", "X", True)]
        )
    state = await service.save_offer(
        "olivia", "alpha", [OfferChange("agents", "acme.sales", "SalesAgent", False)]
    )
    assert state["offered"]["agents"] == []
    assert not _uses_agent(nexus, "dave", "acme.sales", "SalesAgent")


def _uses_source(nexus: NexusIam, user: str, source: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        resource = nexus_resource("search_source", container=ALPHA, id=source)
        return nexus.iam.authorize("nexus:UseSearchSource", resource).allowed


@pytest.mark.asyncio
async def test_search_sources_are_offered_in_the_workspaces_access_policy(
    nexus, acme, service, audit
):
    """Settings › Search writes the sources into "<W> access", as the caller: within
    the organization's offer, the other sections kept."""
    with use_call_context(NexusIam.context("root")):
        widen_above(
            nexus.iam,
            acme.access_policy_id,
            lambda document: with_offer(
                document,
                offer_of(document).merged(Offer.of(search_sources=["chat", "web.wikipedia"])),
            ),
        )
    assert not _uses_source(nexus, "dave", "web.wikipedia")
    state = await service.save_search_sources(
        "olivia", "alpha", {"web.wikipedia": True, "chat": True}
    )
    assert state["offered"]["search_sources"] == ["chat", "web.wikipedia"]
    assert _uses_source(nexus, "dave", "web.wikipedia")
    assert audit.phases("workspace-offer.search-sources") == ["requested", "succeeded"]
    assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}
    # Beyond the organization's offer: refused, nothing changes.
    with pytest.raises(ValueError, match="would grant nothing"):
        await service.save_search_sources("olivia", "alpha", {"web.duckduckgo": True})
    with pytest.raises(ValueError, match="Not a search source"):
        await service.save_search_sources("olivia", "alpha", {"web.bing": True})
    state = await service.save_search_sources("olivia", "alpha", {"web.wikipedia": False})
    assert state["offered"]["search_sources"] == ["chat"]
    assert not _uses_source(nexus, "dave", "web.wikipedia")


def _uses_model(nexus: NexusIam, user: str, model: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        resource = nexus_resource("model", container=ALPHA, id=model)
        return nexus.iam.authorize("nexus:UseModel", resource).allowed


@pytest.mark.asyncio
async def test_the_models_a_workspace_uses_are_its_offers(nexus, acme, service, audit):
    """The Models section: the models W uses (``*``: every one) and its default model,
    written into "<W> access" as the caller, within the organization's offer. A list
    needs its default; the other sections are kept."""
    with use_call_context(NexusIam.context("root")):
        widen_above(
            nexus.iam,
            acme.access_policy_id,
            lambda document: with_offer(
                document, offer_of(document).merged(Offer.of(models=["*"]))
            ),
        )
    state = await service.set_models("olivia", "alpha", ["qwen-3.8"], "qwen-3.8")
    assert state["models"] == {
        "offered": ["qwen-3.8"],
        "default": "qwen-3.8",
        "every": False,
        "available": [],
        # Its organization's access names every model (#1913).
        "ceiling": None,
        "every_closed_by": None,
        "closed": {},
    }
    assert audit.phases("workspace-offer.models") == ["requested", "succeeded"]
    assert _uses_model(nexus, "dave", "qwen-3.8")
    assert not _uses_model(nexus, "dave", "gpt-x")
    assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}
    with pytest.raises(ValueError, match="default"):
        await service.set_models("olivia", "alpha", ["qwen-3.8", "gpt-x"], None)
    state = await service.set_models("olivia", "alpha", ["*"], None)
    assert {k: state["models"][k] for k in ("offered", "default", "every")} == {
        "offered": ["*"],
        "default": None,
        "every": True,
    }
    assert _uses_model(nexus, "dave", "gpt-x")


# -- ontologies ---------------------------------------------------------------------------

# The deployment's ontology files, as Settings › Ontologies names them.
ONTOLOGY_FILES = [
    {"id": "core:bfo.ttl", "path": "/o/ontologies/modules/BFO.ttl", "name": "BFO core"},
    {"id": "core:agent.ttl", "path": "/o/ontologies/modules/Agent.ttl", "name": "Agent"},
    {"id": "acme.sales:sales.ttl", "path": "/o/ontologies/modules/Sales.ttl", "name": "Sales"},
]
# Who may assign every file to Alpha (``AssignOntology`` in Acme): its owner, root.
ASSIGNERS = ("olivia", "root")


async def ontology_catalog(user, workspace_id: str):
    """Every file, and those ``user`` may assign: the caller's own (``AssignOntology``)."""
    entries = [{**f, "module": f["id"].split(":")[0]} for f in ONTOLOGY_FILES]
    user_id = getattr(user, "id", user)
    return entries, {e["id"] for e in entries} if user_id in ASSIGNERS else set()


@pytest.fixture
def ontologies(nexus, acme, nexus_db, audit) -> FeatureAccessService:
    """The service with the deployment's ontology files; Acme allows every one (as
    ``ontologies_offer_v1`` writes it) and Alpha offers BFO by its seed's ref."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import ontologies_offer

    with use_call_context(NexusIam.context("root")):
        widen_above(
            nexus.iam,
            acme.access_policy_id,
            lambda document: ontologies_offer.with_ontologies(document, org_container("acme"), []),
        )
        access = nexus.iam.get_policy(acme.access_policy_id)
        nexus.iam.update_policy(
            access.id,
            expected_revision=access.revision,
            document=with_offer(
                access.document,
                offer_of(access.document).merged(Offer.of(ontologies=["Core:BFO.ttl"])),
            ),
        )
    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        ontology_catalog=ontology_catalog,
    )


def _ontology_rows(state: dict) -> dict[str, dict]:
    return {row["id"]: row for row in state["ontologies"]["rows"]}


class TestOntologies:
    """The offer's ontologies, on a deployment with the ontology feature (its levels
    use every file the offer names)."""

    @pytest.fixture
    def enabled_features(self) -> list[str]:
        return [*FEATURES, "ontology"]

    @pytest.mark.asyncio
    async def test_the_offer_reads_its_ontologies_and_what_the_caller_may_assign(
        self, nexus, acme, ontologies
    ):
        state = await ontologies.read_offer("olivia", "alpha")
        assert state["ontologies"]["offered"] == ["Core:BFO.ttl"]
        assert state["ontologies"]["error"] is None
        rows = _ontology_rows(state)
        # Every file of the deployment, by label; the offer's ref matched to its file.
        assert [row["label"] for row in state["ontologies"]["rows"]] == [
            "Agent",
            "BFO core",
            "Sales",
        ]
        assert rows["core:bfo.ttl"]["offered"] and not rows["core:agent.ttl"]["offered"]
        assert rows["core:bfo.ttl"]["module"] == "core"
        assert all(row["editable"] and row["assignable"] for row in rows.values())
        # A workspace's admin who may not assign: what is offered stays removable, the
        # others are read-only and say who gives them.
        await MEMBERSHIPS.grant("frank", "admin", ALPHA)
        rows = _ontology_rows(await ontologies.read_offer("frank", "alpha"))
        assert rows["core:bfo.ttl"]["editable"] and not rows["core:bfo.ttl"]["assignable"]
        assert not rows["core:agent.ttl"]["editable"]
        assert "AssignOntology" in rows["core:agent.ttl"]["reason"]

    @pytest.mark.asyncio
    async def test_an_offered_ref_outside_the_catalog_is_shown_and_can_be_removed(
        self, nexus, acme, ontologies
    ):
        with use_call_context(NexusIam.context("root")):
            access = nexus.iam.get_policy(acme.access_policy_id)
            nexus.iam.update_policy(
                access.id,
                expected_revision=access.revision,
                document=with_offer(
                    access.document,
                    offer_of(access.document).merged(Offer.of(ontologies=["gone:Old.ttl"])),
                ),
            )
        row = _ontology_rows(await ontologies.read_offer("olivia", "alpha"))["gone:Old.ttl"]
        assert row["offered"] and not row["available"] and row["editable"]
        state = await ontologies.save_ontologies("olivia", "alpha", {"gone:Old.ttl": False})
        assert state["ontologies"]["offered"] == ["Core:BFO.ttl"]

    @pytest.mark.asyncio
    async def test_an_admin_of_the_organization_adds_an_ontology_and_its_workspace_admin_removes_it(
        self, nexus, acme, ontologies, audit
    ):
        state = await ontologies.save_ontologies("olivia", "alpha", {"core:agent.ttl": True})
        assert state["ontologies"]["offered"] == ["Core:BFO.ttl", "core:agent.ttl"]
        assert _ontology_rows(state)["core:agent.ttl"]["offered"]
        assert audit.phases("workspace-offer.ontologies") == ["requested", "succeeded"]
        # The other sections are kept: one policy, sections apart.
        assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}
        # A workspace's admin may remove one (by its file, whatever ref named it), not add.
        await MEMBERSHIPS.grant("frank", "admin", ALPHA)
        state = await ontologies.save_ontologies("frank", "alpha", {"core:bfo.ttl": False})
        assert state["ontologies"]["offered"] == ["core:agent.ttl"]
        with pytest.raises(PermissionDeniedError, match="AssignOntology"):
            await ontologies.save_ontologies("frank", "alpha", {"core:bfo.ttl": True})
        assert offer_of(_access(nexus, acme).document).ontologies == {"core:agent.ttl"}

    @pytest.mark.asyncio
    async def test_the_platform_ontology_is_always_offered_and_never_written(
        self, nexus, acme, ontologies, monkeypatch
    ):
        """The platform ontology (#2234) is every workspace's: its row is offered and
        read only whatever the offer says, and naming it writes nothing in the offer."""
        platform = {
            "id": "naas_abi:platformontology.ttl",
            "path": "/o/naas_abi/ontologies/modules/PlatformOntology.ttl",
            "name": "Platform Ontology",
            "module": "naas abi",
            "platform": True,
        }

        async def catalog(user, workspace_id: str):
            entries, assignable = await ontology_catalog(user, workspace_id)
            return [*entries, platform], {*assignable, platform["id"]}

        monkeypatch.setattr(ontologies, "_ontology_catalog", catalog)
        row = _ontology_rows(await ontologies.read_offer("olivia", "alpha"))[platform["id"]]
        assert (row["offered"], row["editable"], row["platform"]) == (True, False, True)
        assert row["reason"] is None
        await ontologies.set_ontologies("olivia", "alpha", ["core:agent.ttl", platform["id"]])
        assert offer_of(_access(nexus, acme).document).ontologies == {"core:agent.ttl"}

    @pytest.mark.asyncio
    async def test_an_ontology_outside_the_catalog_or_no_change_is_refused(
        self, nexus, acme, ontologies
    ):
        with pytest.raises(ValueError, match="catalog"):
            await ontologies.save_ontologies("olivia", "alpha", {"nope:Nope.ttl": True})
        with pytest.raises(ValueError):
            await ontologies.save_ontologies("olivia", "alpha", {})
        # Taking back what is not offered changes nothing.
        state = await ontologies.save_ontologies("olivia", "alpha", {"core:agent.ttl": False})
        assert state["ontologies"]["offered"] == ["Core:BFO.ttl"]

    @pytest.mark.asyncio
    async def test_every_ontology_file_is_one_ref_and_taking_one_back_names_the_others(
        self, nexus, acme, ontologies
    ):
        """Every file, the ones added later too, as one ref (#2016)."""
        state = await ontologies.save_ontologies("olivia", "alpha", {"*": True})
        assert state["ontologies"]["every"] and state["ontologies"]["offered"] == ["*"]
        assert state["ontologies"]["every_closed_by"] is None
        assert offer_of(_access(nexus, acme).document).ontologies == {"*"}
        rows = _ontology_rows(state)
        assert set(rows) == {f["id"] for f in ONTOLOGY_FILES}
        assert all(row["offered"] and row["editable"] for row in rows.values())
        # Giving a file changes nothing; taking one back names the others.
        state = await ontologies.save_ontologies("olivia", "alpha", {"core:agent.ttl": True})
        assert state["ontologies"]["offered"] == ["*"]
        state = await ontologies.save_ontologies("olivia", "alpha", {"core:agent.ttl": False})
        assert not state["ontologies"]["every"]
        assert state["ontologies"]["offered"] == ["acme.sales:sales.ttl", "core:bfo.ttl"]
        # Every file off: no file named (naming each may not fit the policy).
        await ontologies.save_ontologies("olivia", "alpha", {"*": True})
        state = await ontologies.save_ontologies("olivia", "alpha", {"*": False})
        assert not state["ontologies"]["every"] and state["ontologies"]["offered"] == []

    @pytest.mark.asyncio
    async def test_every_ontology_file_keeps_a_created_ontology_beside_it(
        self, nexus, acme, ontologies
    ):
        """Every file is every file of the catalog: an ontology created in a workspace
        (#1718) stays given by its IRI, every file on, a file taken back, or off."""
        deals = "http://ontology.naas.ai/Deals"
        created = {
            "id": "workspace:deals",
            "path": deals,
            "name": "Deals",
            "module": "Workspace",
            "source": "workspace",
        }

        async def catalog(user, workspace_id: str):
            entries, assignable = await ontology_catalog(user, workspace_id)
            return [*entries, created], assignable | ({created["id"]} if assignable else set())

        ontologies._ontology_catalog = catalog

        def offered() -> frozenset[str]:
            return offer_of(_access(nexus, acme).document).ontologies

        await ontologies.set_ontologies("olivia", "alpha", ["Core:BFO.ttl", deals])
        state = await ontologies.save_ontologies("olivia", "alpha", {"*": True})
        assert offered() == {"*", deals}
        assert _ontology_rows(state)["workspace:deals"]["offered"]
        # A file of the catalog taken back names the others; the created one stays.
        await ontologies.save_ontologies("olivia", "alpha", {"core:agent.ttl": False})
        assert offered() == {"core:bfo.ttl", "acme.sales:sales.ttl", deals}
        # The created one taken back and given again, every file staying: by its IRI.
        await ontologies.save_ontologies("olivia", "alpha", {"*": True})
        await ontologies.save_ontologies("olivia", "alpha", {"workspace:deals": False})
        assert offered() == {"*"}
        state = await ontologies.save_ontologies("olivia", "alpha", {"workspace:deals": True})
        assert offered() == {"*", deals}
        # Every file off: no file of the catalog named, the created one kept.
        await ontologies.save_ontologies("olivia", "alpha", {"*": False})
        assert offered() == {deals}

    @pytest.mark.asyncio
    async def test_files_beyond_the_policy_limit_are_refused_with_the_reason(
        self, nexus, acme, ontologies
    ):
        """Naming each file may not fit IAM's 32 KB policy: said before writing (#2016)."""
        many = [f"acme.sales:{'x' * 80}{i}.ttl" for i in range(400)]
        with pytest.raises(ValueError, match="policy limit"):
            await ontologies.set_ontologies("olivia", "alpha", many)
        assert offer_of(_access(nexus, acme).document).ontologies == {"Core:BFO.ttl"}

    @pytest.mark.asyncio
    async def test_every_ontology_file_is_for_whoever_may_assign_each(
        self, nexus, acme, ontologies
    ):
        await MEMBERSHIPS.grant("frank", "admin", ALPHA)
        with pytest.raises(PermissionDeniedError, match="every ontology file"):
            await ontologies.save_ontologies("frank", "alpha", {"*": True})
        assert offer_of(_access(nexus, acme).document).ontologies == {"Core:BFO.ttl"}

    @pytest.mark.asyncio
    async def test_every_ontology_file_is_refused_below_an_organization_naming_some(
        self, nexus, acme, ontologies
    ):
        from dataclasses import replace

        from naas_abi.apps.nexus.apps.api.app.services.iam import ontologies_offer

        def name_some(document):
            rest = ontologies_offer.with_every_file(document, False)
            return with_offer(
                rest,
                replace(offer_of(rest), ontologies=frozenset({"core:bfo.ttl", "Core:BFO.ttl"})),
            )

        with use_call_context(NexusIam.context("root")):
            widen_above(nexus.iam, acme.access_policy_id, name_some)
        state = await ontologies.read_offer("olivia", "alpha")
        assert state["ontologies"]["every_closed_by"] is not None
        with pytest.raises(ValueError):
            await ontologies.save_ontologies("olivia", "alpha", {"*": True})
        assert offer_of(_access(nexus, acme).document).ontologies == {"Core:BFO.ttl"}

    @pytest.mark.asyncio
    async def test_a_member_cannot_change_the_ontologies(self, nexus, acme, ontologies):
        with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
            await ontologies.save_ontologies("dave", "alpha", {"core:bfo.ttl": False})
        assert offer_of(_access(nexus, acme).document).ontologies == {"Core:BFO.ttl"}


@pytest.mark.asyncio
async def test_the_offer_has_no_ontologies_where_the_deployment_lists_none(nexus, acme, service):
    assert (await service.read_offer("olivia", "alpha"))["ontologies"] is None


# -- the dataset namespaces a workspace (or an organization) does not use --------------

# ``timesheets`` and ``hr`` the deployment shares; ``sales`` no one's (given, or not used);
# ``lab`` Alpha's own (placed in it).
DATASET_TABLES = [
    ("timesheets", "hours"),
    ("timesheets", "days"),
    ("hr", "pay"),
    ("sales", "orders"),
    ("lab", "runs"),
]
SHARED_DATASETS = frozenset({"timesheets", "hr"})


@pytest.fixture
def datasets(nexus_db, audit) -> FeatureAccessService:
    from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import Owner

    async def dataset_catalog() -> list[tuple[str, str]]:
        return list(DATASET_TABLES)

    async def dataset_owners(namespaces: list[str]) -> dict[str, Owner | None]:
        return {ns: Owner("workspace", "alpha") if ns == "lab" else None for ns in namespaces}

    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        dataset_catalog=dataset_catalog,
        dataset_owners=dataset_owners,
        shared_datasets=lambda: SHARED_DATASETS,
        dataset_about=lambda names: {
            ns: {"label": "Hours", "description": "Time sheets, by week."}
            for ns in names
            if ns == "timesheets"
        },
    )


def _dataset_rows(state: dict) -> dict[str, dict]:
    return {row["namespace"]: row for row in state["rows"]}


class TestDatasets:
    @pytest.mark.asyncio
    async def test_another_workspaces_or_persons_namespace_is_never_used_nor_given(
        self, nexus, acme, datasets
    ):
        from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import Owner

        others = {"beta_lab": Owner("workspace", "beta"), "notes_bob": Owner("user", "bob")}

        async def catalog() -> list[tuple[str, str]]:
            return [*DATASET_TABLES, ("beta_lab", "runs"), ("notes_bob", "todo")]

        async def owners(namespaces: list[str]) -> dict[str, Owner | None]:
            return {ns: others.get(ns) for ns in namespaces}

        datasets._dataset_catalog = catalog
        datasets._dataset_owners = owners
        rows = _dataset_rows(await datasets.read_datasets("root", "alpha"))
        for namespace, source in (("beta_lab", "workspace"), ("notes_bob", "person")):
            row = rows[namespace]
            assert (row["source"], row["offered"], row["givable"]) == (source, False, False)
            assert not any(d["givable"] for d in row["datasets"])
            with pytest.raises(ValueError, match="another"):
                await datasets.set_datasets("root", "alpha", {namespace: True})

    @pytest.mark.asyncio
    async def test_every_shared_namespace_is_offered_until_the_workspace_closes_it(
        self, nexus, acme, datasets, audit
    ):
        state = await datasets.read_datasets("olivia", "alpha")
        assert state["editable"] and state["error"] is None and state["gives"]
        assert state["access_policy"]["id"] == acme.access_policy_id
        assert [row["namespace"] for row in state["rows"]] == ["hr", "lab", "sales", "timesheets"]
        rows = _dataset_rows(state)
        assert (rows["timesheets"]["tables"], rows["hr"]["tables"]) == (2, 1)
        # Each namespace lists its datasets, A to Z, each offered or not (Settings › Datasets
        # unfolds them, as a module its items).
        assert [d["name"] for d in rows["timesheets"]["datasets"]] == ["days", "hours"]
        assert all(d["offered"] and d["editable"] for d in rows["timesheets"]["datasets"])
        assert [d["name"] for d in rows["hr"]["datasets"]] == ["pay"]
        shared = [rows["hr"], rows["timesheets"]]
        assert all(r["source"] == "shared" and r["offered"] and r["editable"] for r in shared)
        # Its own namespace is always used; one no one shares or gives it is not.
        assert (rows["lab"]["source"], rows["lab"]["offered"], rows["lab"]["editable"]) == (
            "own",
            True,
            False,
        )
        assert (rows["sales"]["source"], rows["sales"]["offered"]) == (None, False)
        # What the deployment says of a namespace comes with its row.
        assert (rows["timesheets"]["label"], rows["timesheets"]["description"]) == (
            "Hours",
            "Time sheets, by week.",
        )
        assert (rows["hr"]["label"], rows["hr"]["description"]) == (None, None)

        state = await datasets.set_datasets("olivia", "alpha", {"hr": False})
        assert not _dataset_rows(state)["hr"]["offered"]
        assert offer_of(_access(nexus, acme).document).datasets_closed == {"hr"}
        # One policy, sections apart: the features are kept.
        assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}
        assert audit.phases("workspace-offer.datasets") == ["requested", "succeeded"]

        # Reopening lifts a Deny of the workspace's bound: the platform admin's alone (IAM),
        # as for the Maps items a workspace closes.
        with pytest.raises(PermissionDeniedError):
            await datasets.set_datasets("olivia", "alpha", {"hr": True})
        state = await datasets.set_datasets("root", "alpha", {"HR": True})
        assert _dataset_rows(state)["hr"]["offered"]
        assert offer_of(_access(nexus, acme).document).datasets_closed == frozenset()

    @pytest.mark.asyncio
    async def test_another_policy_of_the_workspace_closes_namespaces_for_its_holders(
        self, nexus, acme, datasets
    ):
        """The Policy picker on another policy: the namespaces it closes are its own, within
        what "<W> access" uses (a namespace the workspace closes stays closed there)."""
        grants = _grants(nexus)
        await datasets.set_datasets("olivia", "alpha", {"timesheets": False})
        state = await datasets.read_datasets("olivia", "alpha", grants.id)
        assert state["policy"]["id"] == grants.id and state["editable"]
        assert state["access_policy"]["id"] == acme.access_policy_id
        rows = _dataset_rows(state)
        assert rows["timesheets"]["closed_above"] and not rows["timesheets"]["editable"]
        assert rows["hr"]["offered"] and rows["hr"]["editable"]

        state = await datasets.set_datasets("olivia", "alpha", {"hr": False}, grants.id)
        assert not _dataset_rows(state)["hr"]["offered"]
        with as_service_account("api"):
            assert offer_of(nexus.iam.get_policy(grants.id).document).datasets_closed == {"hr"}
        assert offer_of(_access(nexus, acme).document).datasets_closed == {"timesheets"}
        with pytest.raises(ValueError, match="open it there first"):
            await datasets.set_datasets("olivia", "alpha", {"timesheets": True}, grants.id)

    @pytest.mark.asyncio
    async def test_what_the_organization_closes_no_workspace_reopens(self, nexus, acme, datasets):
        # The platform admin closes a namespace in "<O> access", for every workspace.
        org = org_container("acme")
        state = await datasets.set_datasets("root", org, {"timesheets": False})
        assert not _dataset_rows(state)["timesheets"]["offered"]

        row = _dataset_rows(await datasets.read_datasets("olivia", "alpha"))["timesheets"]
        assert not row["offered"] and row["closed_above"] and not row["editable"]
        assert "Acme access" in row["reason"]
        with pytest.raises(ValueError, match="Acme access"):
            await datasets.set_datasets("olivia", "alpha", {"timesheets": True})

    @pytest.mark.asyncio
    async def test_a_given_namespace_gone_from_the_deployment_is_still_listed(
        self, nexus, acme, datasets
    ):
        await datasets.set_datasets("root", "alpha", {"archive": True})
        row = _dataset_rows(await datasets.read_datasets("olivia", "alpha"))["archive"]
        assert (row["tables"], row["available"], row["given"]) == (0, False, True)

    @pytest.mark.asyncio
    async def test_only_who_holds_a_namespace_gives_it_and_an_admin_takes_it_back(
        self, nexus, acme, datasets, audit
    ):
        """#1935: a namespace no one shares is used where an offer gives it. Giving is
        IAM's held check (the platform admin); taking back is a narrowing, the workspace
        admin's."""
        row = _dataset_rows(await datasets.read_datasets("olivia", "alpha"))["sales"]
        assert row["editable"] and not row["givable"]
        with pytest.raises(PermissionDeniedError):
            await datasets.set_datasets("olivia", "alpha", {"sales": True})
        assert offer_of(_access(nexus, acme).document).datasets == frozenset()

        assert _dataset_rows(await datasets.read_datasets("root", "alpha"))["sales"]["givable"]
        state = await datasets.set_datasets("root", "alpha", {"sales": True})
        row = _dataset_rows(state)["sales"]
        assert (row["source"], row["given"], row["offered"]) == ("given", True, True)
        assert offer_of(_access(nexus, acme).document).datasets == {"sales"}
        # The shared ones stay shared: reopened where closed, never given.
        assert offer_of(_access(nexus, acme).document).datasets_closed == frozenset()

        state = await datasets.set_datasets("olivia", "alpha", {"sales": False})
        assert not _dataset_rows(state)["sales"]["offered"]
        assert offer_of(_access(nexus, acme).document).datasets == frozenset()
        # One dataset of a namespace no one shares is given alone too.
        await datasets.set_datasets("root", "alpha", {"sales/orders": True})
        row = _dataset_rows(await datasets.read_datasets("olivia", "alpha"))["sales"]
        assert row["offered"] and not row["given"]
        assert [d["given"] for d in row["datasets"]] == [True]
        # Its own namespace is no row to change.
        with pytest.raises(ValueError, match="own"):
            await datasets.set_datasets("olivia", "alpha", {"lab": False})

    @pytest.mark.asyncio
    async def test_a_namespace_is_offered_whole_or_dataset_by_dataset(self, nexus, acme, datasets):
        state = await datasets.set_datasets("olivia", "alpha", {"timesheets/hours": False})
        row = _dataset_rows(state)["timesheets"]
        assert row["offered"]  # the namespace stays, one of its datasets goes
        assert {d["name"]: d["offered"] for d in row["datasets"]} == {"days": True, "hours": False}
        assert offer_of(_access(nexus, acme).document).datasets_closed == {"timesheets/hours"}

        # Closing the namespace covers its datasets, nothing to pick in it; the dataset's own
        # closure stays (taking it out would lift a Deny). Changing a Deny "<W> access" already
        # carries is refused to whoever it restricts (IAM), so the platform admin closes it here.
        state = await datasets.set_datasets("root", "alpha", {"timesheets": False})
        assert offer_of(_access(nexus, acme).document).datasets_closed == {
            "timesheets",
            "timesheets/hours",
        }
        row = _dataset_rows(state)["timesheets"]
        assert not row["offered"]
        assert not any(d["offered"] or d["editable"] for d in row["datasets"])
        # A dataset of a closed namespace is not reopened alone.
        with pytest.raises(ValueError, match="namespace"):
            await datasets.set_datasets("olivia", "alpha", {"timesheets/days": True})

        # Reopening the namespace offers it whole.
        state = await datasets.set_datasets("root", "alpha", {"timesheets": True})
        assert offer_of(_access(nexus, acme).document).datasets_closed == frozenset()
        assert all(d["offered"] for d in _dataset_rows(state)["timesheets"]["datasets"])

    @pytest.mark.asyncio
    async def test_a_dataset_the_organization_closes_no_workspace_reopens(
        self, nexus, acme, datasets
    ):
        org = org_container("acme")
        await datasets.set_datasets("root", org, {"hr/pay": False})
        row = _dataset_rows(await datasets.read_datasets("olivia", "alpha"))["hr"]
        assert row["offered"] and not row["closed_above"]
        (pay,) = row["datasets"]
        assert not pay["offered"] and pay["closed_above"] and not pay["editable"]
        with pytest.raises(ValueError, match="Acme access"):
            await datasets.set_datasets("olivia", "alpha", {"hr/pay": True})

    @pytest.mark.asyncio
    async def test_a_namespace_must_be_named_and_plain(self, nexus, acme, datasets):
        for changes in ({}, {"a/b/c": False}, {"a/": False}, {"*": False}, {" hr": False}):
            with pytest.raises(ValueError):
                await datasets.set_datasets("olivia", "alpha", changes)

    @pytest.mark.asyncio
    async def test_a_member_cannot_close_a_namespace(self, nexus, acme, datasets):
        assert not (await datasets.read_datasets("dave", "alpha"))["editable"]
        with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
            await datasets.set_datasets("dave", "alpha", {"hr": False})
        assert offer_of(_access(nexus, acme).document).datasets_closed == frozenset()


@pytest.mark.asyncio
async def test_the_datasets_say_so_where_the_deployment_lists_none(nexus, acme, service):
    state = await service.read_datasets("olivia", "alpha")
    assert state["rows"] == [] and "no dataset" in state["error"]


# -- the vector collections a workspace (or an organization) does not use --------------

VECTOR_COLLECTIONS = ["docs", "archive"]


@pytest.fixture
def vectors(nexus_db, audit) -> FeatureAccessService:
    async def vector_catalog() -> list[str]:
        return list(VECTOR_COLLECTIONS)

    return FeatureAccessService(
        EngineIamGateway(),
        SqlFeaturePolicyStore(nexus_db),
        audit,
        container_of=AUTHZ.container_of,
        defaults_of=CONTAINER_DEFAULTS.record_of,
        features=lambda: FEATURES,
        vector_catalog=vector_catalog,
    )


def _vector_rows(state: dict) -> dict[str, dict]:
    return {row["collection"]: row for row in state["rows"]}


class TestVectors:
    @pytest.mark.asyncio
    async def test_a_collection_is_used_where_given_and_only_who_holds_it_gives_it(
        self, nexus, acme, vectors, audit
    ):
        state = await vectors.read_vectors("olivia", "alpha")
        assert state["editable"] and state["error"] is None and state["gives"]
        assert [row["collection"] for row in state["rows"]] == ["archive", "docs"]
        assert all(
            not r["offered"] and r["editable"] and r["available"] and not r["givable"]
            for r in state["rows"]
        )
        # Giving is IAM's held check: the platform admin's, not the workspace admin's.
        with pytest.raises(PermissionDeniedError):
            await vectors.set_vectors("olivia", "alpha", {"docs": True})
        assert _vector_rows(await vectors.read_vectors("root", "alpha"))["docs"]["givable"]
        state = await vectors.set_vectors("root", "alpha", {"docs": True})
        assert _vector_rows(state)["docs"]["offered"] and _vector_rows(state)["docs"]["given"]
        assert offer_of(_access(nexus, acme).document).vectors == {"docs"}
        # One policy, sections apart: the features are kept.
        assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}
        assert audit.phases("workspace-offer.vectors") == [
            "requested",
            "failed",
            "requested",
            "succeeded",
        ]

        # Taking it back is a narrowing: the workspace admin's.
        state = await vectors.set_vectors("olivia", "alpha", {"docs": False})
        assert not _vector_rows(state)["docs"]["offered"]
        assert offer_of(_access(nexus, acme).document).vectors == frozenset()
        assert offer_of(_access(nexus, acme).document).vectors_closed == frozenset()

    @pytest.mark.asyncio
    async def test_what_the_organization_closes_no_workspace_reopens(self, nexus, acme, vectors):
        org = org_container("acme")
        state = await vectors.set_vectors("root", org, {"docs": False})
        assert not _vector_rows(state)["docs"]["offered"]

        row = _vector_rows(await vectors.read_vectors("olivia", "alpha"))["docs"]
        assert not row["offered"] and row["closed_above"] and not row["editable"]
        assert "Acme access" in row["reason"]
        with pytest.raises(ValueError, match="Acme access"):
            await vectors.set_vectors("olivia", "alpha", {"docs": True})

    @pytest.mark.asyncio
    async def test_a_given_collection_gone_from_the_deployment_is_still_listed(
        self, nexus, acme, vectors
    ):
        await vectors.set_vectors("root", "alpha", {"old_index": True})
        row = _vector_rows(await vectors.read_vectors("olivia", "alpha"))["old_index"]
        assert (row["available"], row["given"], row["offered"]) == (False, True, True)

    @pytest.mark.asyncio
    async def test_a_collection_must_be_named_and_plain(self, nexus, acme, vectors):
        for changes in ({}, {"a/b": False}, {"*": False}, {" docs": False}):
            with pytest.raises(ValueError):
                await vectors.set_vectors("olivia", "alpha", changes)

    @pytest.mark.asyncio
    async def test_a_member_cannot_close_a_collection(self, nexus, acme, vectors):
        assert not (await vectors.read_vectors("dave", "alpha"))["editable"]
        with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
            await vectors.set_vectors("dave", "alpha", {"docs": False})
        assert offer_of(_access(nexus, acme).document).vectors_closed == frozenset()


@pytest.mark.asyncio
async def test_the_vectors_say_so_where_the_deployment_lists_none(nexus, acme, service):
    state = await service.read_vectors("olivia", "alpha")
    assert state["rows"] == [] and "no vector collection" in state["error"]


# -- another policy of the workspace, edited as Features and Modules edit "<W> access" ----


def _grants(nexus: NexusIam) -> object:
    """A policy Alpha owns beside its offer, granting Files."""
    with use_call_context(NexusIam.context("root")):
        return nexus.iam.create_policy(
            "Analysts grants", offer_document(Offer.of(features=["files"])), scope=ALPHA
        )


@pytest.mark.asyncio
async def test_features_read_and_save_another_policy_of_the_workspace(nexus, acme, service):
    grants = _grants(nexus)
    state = await service.read("olivia", "alpha", grants.id)
    assert state["policy"]["name"] == "Analysts grants"
    assert state["access_policy"]["name"] == "Alpha access"
    # "<W> access" first, then the workspace's other policies.
    names = [p["name"] for p in state["policies"]]
    assert names[0] == "Alpha access" and "Analysts grants" in names
    rows = _rows(state)
    assert rows["chat"]["choice"] == "nobody" and rows["chat"]["editable"]
    # Its ceiling is the workspace's offer: Alpha does not offer the marketplace.
    assert rows["marketplace"]["offered"] is False
    assert "Alpha access" in {a["name"] for a in rows["chat"]["also"]}

    saved = await service.save("olivia", "alpha", [FeatureChange("chat", "everyone")], grants.id)
    assert saved["errors"] == {}
    assert _rows(saved)["chat"]["choice"] == "everyone"
    with as_service_account("api"):
        assert offer_of(nexus.iam.get_policy(grants.id).document).features == {"chat", "files"}
    # "<W> access" is left as it was.
    assert offer_of(_access(nexus, acme).document).features == {"chat", "files"}

    # Even the platform admin, who holds it: the workspace's offer allows it first.
    refused = await service.save(
        "root", "alpha", [FeatureChange("marketplace", "everyone")], grants.id
    )
    assert "Alpha access allows it first" in refused["errors"]["marketplace"]


@pytest.mark.asyncio
async def test_modules_read_and_save_another_policy_of_the_workspace(nexus, acme, service):
    grants = _grants(nexus)
    state = await service.read_offer("olivia", "alpha", grants.id)
    assert state["policy"]["id"] == grants.id and state["editable"]
    change = OfferChange("agents", "acme.sales", "*", True)
    saved = await service.save_offer("olivia", "alpha", [change], grants.id)
    assert saved["offered"]["agents"] == [{"module": "acme.sales", "name": "*"}]
    with as_service_account("api"):
        assert offer_of(nexus.iam.get_policy(grants.id).document).agents == {("acme.sales", "*")}
    assert offer_of(_access(nexus, acme).document).agents == frozenset()


@pytest.mark.asyncio
async def test_search_sources_models_and_files_save_another_policy_of_the_workspace(
    nexus, acme, service
):
    """The settings column's Policy picker drives every page under Features: Search's
    sources, Models and Files write the policy picked (``policy_id``) as Modules does,
    "<W> access" left as it was."""
    widened = Offer.of(search_sources=["chat"], models=["*"])
    with use_call_context(NexusIam.context("root")):
        widen_above(
            nexus.iam,
            acme.access_policy_id,
            lambda document: with_offer(document, offer_of(document).merged(widened)),
        )
        policy = _access(nexus, acme)
        nexus.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(policy.document, offer_of(policy.document).merged(widened)),
        )
    before = offer_of(_access(nexus, acme).document)
    grants = _grants(nexus)

    state = await service.save_search_sources("olivia", "alpha", {"chat": True}, grants.id)
    assert state["policy"]["id"] == grants.id
    assert state["offered"]["search_sources"] == ["chat"]
    state = await service.set_models("olivia", "alpha", ["qwen-3.8"], "qwen-3.8", grants.id)
    assert state["policy"]["id"] == grants.id
    assert state["models"]["offered"] == ["qwen-3.8"]
    state = await service.set_files("olivia", "alpha", {"system_files": "off"}, grants.id)
    assert state["policy"]["id"] == grants.id

    with as_service_account("api"):
        granted = offer_of(nexus.iam.get_policy(grants.id).document)
    assert granted.search_sources == {"chat"}
    assert granted.models == {"qwen-3.8"} and granted.default_model == "qwen-3.8"
    assert offer_of(_access(nexus, acme).document) == before


@pytest.mark.asyncio
async def test_a_policy_of_another_scope_is_not_edited_here(nexus, acme, service):
    with use_call_context(NexusIam.context("root")):
        elsewhere = nexus.iam.create_policy(
            "Org grants", _features("chat"), scope=org_container("acme")
        )
    with pytest.raises(IAMNotFoundError):
        await service.read("olivia", "alpha", elsewhere.id)
    with pytest.raises(IAMNotFoundError):
        await service.save_offer(
            "olivia", "alpha", [OfferChange("agents", "acme.sales", "*", True)], elsewhere.id
        )
    with pytest.raises(IAMNotFoundError):
        await service.set_files("olivia", "alpha", {"system_files": "off"}, elsewhere.id)


# -- a save answers no state to a caller who may not change the policy (#1342) -----------


async def _edited(nexus: NexusIam, acme, target: str) -> object:
    """The policy a save on ``target`` edits: "Alpha access" or "Acme access"."""
    record = acme if target == "alpha" else await CONTAINER_DEFAULTS.record_of(target)
    with as_service_account("api"):
        return nexus.iam.get_policy(record.access_policy_id)


def _names_nothing(refused: pytest.ExceptionInfo, policy) -> None:
    text = str(refused.value)
    assert policy.name not in text and policy.id not in text, text
    assert "access" not in text.lower(), text


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["alpha", org_container("acme")])
async def test_a_save_by_a_caller_who_may_not_change_the_policy_is_refused_first(
    nexus, acme, service, audit, target
):
    """Dave, a member of Alpha (not its admin) and of no organization role, may not change
    "Alpha access" or "Acme access": a save that changes nothing, or that its rows refuse
    before IAM is asked, is 403 too, and answers nothing of the policy."""
    policy = await _edited(nexus, acme, target)
    for change in (
        FeatureChange("marketplace", "nobody"),
        FeatureChange("chat", "only", (nexus.principal("bob"),)),
        FeatureChange("chat", "nobody"),
    ):
        with pytest.raises(PermissionDeniedError) as refused:
            await service.save("dave", target, [change])
        _names_nothing(refused, policy)
    assert (await _edited(nexus, acme, target)).revision == policy.revision
    assert audit.records == []


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["alpha", org_container("acme")])
async def test_an_ontologies_save_by_a_caller_who_may_not_change_the_policy_is_refused_first(
    nexus, acme, ontologies, audit, target
):
    """The same for the ontology files: a file the workspace does not offer, taken back (a
    no-op), or one of no file of the deployment, is 403 before the catalog is read."""
    policy = await _edited(nexus, acme, target)
    for changes in ({"nope": False}, {"nope": True}, {"core:bfo.ttl": False}):
        with pytest.raises(PermissionDeniedError) as refused:
            await ontologies.save_ontologies("dave", target, changes)
        _names_nothing(refused, policy)
    assert (await _edited(nexus, acme, target)).revision == policy.revision
    assert audit.records == []


# -- access levels: a cap in "<W> access", a grant in another policy ---------------------


def _may(nexus: NexusIam, user: str, action: str, resource: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        return nexus.iam.authorize(action, resource).allowed


@pytest.mark.asyncio
async def test_a_cap_in_the_offer_keeps_everyone_to_a_level(nexus, acme, service):
    view = nexus_resource("view", container=ALPHA, id="v1")
    assert _may(nexus, "carol", "nexus:CreateView", view)
    state = await service.read_levels("olivia", "alpha", "feature")
    assert state["mode"] == "cap" and state["editable"]
    rows = {r["name"]: r for r in state["rows"]}
    # Only the features the deployment enables; no cap: their highest level.
    assert set(rows) <= set(FEATURES)
    assert rows["chat"]["level"] == rows["chat"]["choices"][-1]

    saved = await service.save_levels(
        "olivia", "alpha", "service", {"service:triple_store": "read"}
    )
    assert {r["name"]: r["level"] for r in saved["rows"]}["triple_store"] == "read"
    with as_service_account("api"):
        document = nexus.iam.get_policy(acme.access_policy_id).document
    caps = [s for s in document.statements if (s.sid or "").startswith("AccessLevelCap")]
    assert caps and all(s.effect == "Deny" for s in caps)
    # The offer's own sections are kept as they were.
    assert offer_of(document).features == {"chat", "files"}

    with pytest.raises(ValueError):
        await service.save_levels(
            "olivia", "alpha", "service", {"service:triple_store": "everything"}
        )


@pytest.mark.asyncio
async def test_a_cap_on_a_feature_denies_its_actions_above_the_level(nexus, acme, service):
    from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels

    view = nexus_resource("view", container=ALPHA, id="v1")
    assert _may(nexus, "carol", "nexus:CreateView", view)
    with use_call_context(NexusIam.context("root")):
        access = nexus.iam.get_policy(acme.access_policy_id)
        nexus.iam.update_policy(
            access.id,
            expected_revision=access.revision,
            document=access_levels.with_levels(access.document, "cap", {"feature:graph": "read"}),
        )
    # A Member still reads (below the cap), and no longer writes (above it).
    assert _may(nexus, "carol", "nexus:GetView", view)
    assert not _may(nexus, "carol", "nexus:CreateView", view)


@pytest.mark.asyncio
async def test_another_policy_grants_a_level_to_its_holders(nexus, acme, service):
    grants = _grants(nexus)
    state = await service.read_levels("root", "alpha", "service", grants.id)
    assert state["mode"] == "grant"
    assert {r["name"]: r["level"] for r in state["rows"]}["secret"] == "none"
    saved = await service.save_levels(
        "root", "alpha", "service", {"service:secret": "read"}, grants.id
    )
    assert {r["name"]: r["level"] for r in saved["rows"]}["secret"] == "read"
    with as_service_account("api"):
        document = nexus.iam.get_policy(grants.id).document
    granted = [s for s in document.statements if (s.sid or "").startswith("AccessLevelGrant")]
    assert granted and granted[0].effect == "Allow"
    # "<W> access" holds no cap for it.
    with as_service_account("api"):
        access_doc = nexus.iam.get_policy(acme.access_policy_id).document
    assert not [s for s in access_doc.statements if (s.sid or "").startswith("AccessLevel")]


# -- Organization › Access: the same reads and writes on "<O> access" ---------------------


@pytest.mark.asyncio
async def test_the_organization_pages_edit_its_offer_and_reach_its_workspaces(nexus, acme, service):
    acme_org = org_container("acme")
    state = await service.read("root", acme_org)
    assert state["access_policy"]["name"] == state["policy"]["name"]
    assert state["policies"][0]["id"] == state["access_policy"]["id"]
    rows = _rows(state)
    assert rows["chat"]["choice"] == "everyone" and rows["chat"]["offered"]

    # The platform admin takes chat out of "<O> access": Alpha may not offer it any more.
    saved = await service.save("root", acme_org, [FeatureChange("chat", "nobody")])
    assert saved["errors"] == {} and _rows(saved)["chat"]["choice"] == "nobody"
    assert _rows(await service.read("olivia", "alpha"))["chat"]["offered"] is False

    # A cap in "<O> access" reaches the people of its workspaces (its Denies are their bound's).
    view = nexus_resource("view", container=ALPHA, id="v1")
    assert _may(nexus, "carol", "nexus:CreateView", view)
    capped = await service.save_levels("root", acme_org, "feature", {"feature:graph": "read"})
    assert capped["mode"] == "cap"
    assert not _may(nexus, "carol", "nexus:CreateView", view)

    offer = await service.read_offer("root", acme_org)
    assert offer["policy"]["id"] == state["access_policy"]["id"]
    assert offer["offered"]["agents"] == [{"module": "acme.sales", "name": "*"}]


def test_a_feature_brings_its_office_agent_and_agents_brings_abi():
    from naas_abi.apps.nexus.apps.api.app.services.feature_access.service import (
        ABI_AGENT,
        feature_agents,
        with_feature,
    )

    assert feature_agents("files") == [("naas_abi", "Files")]
    assert ABI_AGENT in feature_agents("agents") and (
        "naas_abi",
        "Agent Catalog",
    ) in feature_agents("agents")
    assert feature_agents("chat") == []
    given = with_feature(Offer(), "agents", True)
    assert "agents" in given.features and ABI_AGENT in given.agents
    taken = with_feature(given, "agents", False)
    assert "agents" not in taken.features and ABI_AGENT not in taken.agents
    # The platform's offer is features alone.
    assert with_feature(Offer(), "files", True, agents=False).agents == frozenset()


@pytest.mark.asyncio
async def test_a_level_capped_above_is_the_rows_ceiling(nexus, acme, service):
    """A policy of the workspace offers no level above "<W> access"'s cap (#1690)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels

    with use_call_context(NexusIam.context("root")):
        access = nexus.iam.get_policy(acme.access_policy_id)
        nexus.iam.update_policy(
            access.id,
            expected_revision=access.revision,
            document=access_levels.with_levels(
                access.document, "cap", {"service:triple_store": "read"}
            ),
        )
    grants = _grants(nexus)
    state = await service.read_levels("root", "alpha", "service", grants.id)
    rows = {r["name"]: r for r in state["rows"]}
    assert rows["triple_store"]["ceiling"] == "read"
    # Not capped above: its own highest level.
    assert rows["secret"]["ceiling"] == rows["secret"]["choices"][-1]


@pytest.mark.asyncio
async def test_offers_of_the_retired_tasks_feature_only_still_load_after_the_start(
    nexus, acme, service
):
    """Workspace Tasks was removed. Acme and Alpha offered only ``tasks``, and "Feature ·
    Tasks" (owned by Alpha) is held by its members there. The start strips the feature
    (``retired_actions``): every policy stays where it is attached and named (Alpha's
    record, Acme's, the parent of Alpha's offer), granting nothing, and the
    organization's and the workspace's pages still read them."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import retired_actions

    with use_call_context(NexusIam.context("root")):
        access = nexus.iam.get_policy(acme.access_policy_id)
        org_id = access.parent_id
        org = nexus.iam.get_policy(org_id)
        nexus.iam.update_policy(
            org_id,
            expected_revision=org.revision,
            document=offer_document(Offer.of(features=["tasks"])),
        )
        nexus.iam.update_policy(
            acme.access_policy_id,
            expected_revision=access.revision,
            document=offer_document(Offer.of(features=["tasks"])),
        )
        board = nexus.iam.create_policy("Feature · Tasks", _features("tasks"), scope=ALPHA).id
    with as_service_account("api"):
        nexus.iam.attach_policy(board, acme.members_group_id, ALPHA)

    with as_service_account("engine"):
        declared = [
            catalog.qualified(a.name)
            for catalog in nexus.iam.list_catalogs()
            for a in catalog.actions
        ]
        report = retired_actions.strip_policies(nexus.iam, declared)
    assert report.failed == {}
    assert {org_id, acme.access_policy_id, board} <= set(report.emptied)

    with as_service_account("api"):
        for policy_id in (org_id, acme.access_policy_id):
            assert offer_of(nexus.iam.get_policy(policy_id).document).is_empty()
        assert nexus.iam.get_policy(acme.access_policy_id).parent_id == org_id
        assert board in {a.policy_id for a in nexus.iam.list_attachments(policy_id=board)}

    rows = _rows(await service.read("olivia", "alpha"))
    assert "tasks" not in rows
    assert all(row["choice"] == "nobody" for row in rows.values())
    assert (await service.read_offer("olivia", "alpha"))["policy"]["id"] == acme.access_policy_id
    acme_org = org_container("acme")
    assert (await service.read("root", acme_org))["access_policy"]["id"] == org_id
    assert (await service.read_offer("root", acme_org))["policy"]["id"] == org_id
