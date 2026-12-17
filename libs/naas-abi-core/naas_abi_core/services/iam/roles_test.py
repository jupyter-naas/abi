import inspect

import pytest
from naas_abi_proto.iam.v1 import iam_pb2 as pb

from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    CatalogError,
    CatalogRegistry,
    PlatformAccess,
    ResourceType,
)
from naas_abi_core.services.iam.iam_catalog import CATALOG as IAM

# What naas_abi declares: the flags say what the roles leave out.
NEXUS = ActionCatalog(
    service="nexus",
    version=1,
    resource_types=(
        ResourceType("workspace", container=True, platform_companions=True),
        ResourceType("feature", policy_only=True),
        ResourceType("conversation", id="path", personal=True),
        ResourceType("organization", container=True, no_membership_roles=True),
        ResourceType("provider_model", placement="platform"),
    ),
    actions=(
        ActionSpec("GetWorkspace", "read", ("workspace",)),
        ActionSpec("CreateWorkspace", "write", ("workspace",), creates=True),
        ActionSpec("UpdateWorkspace", "admin", ("workspace",)),
        ActionSpec(
            "DeleteWorkspace", "admin", ("workspace",), owner_only=True, deletes=True
        ),
        ActionSpec("UseFeature", "read", ("feature",)),
        ActionSpec("GetConversation", "read", ("conversation",)),
        ActionSpec("CreateOrganization", "write", ("organization",), creates=True),
        ActionSpec("ListProviderModels", "list", ("provider_model",)),
    ),
    platform_access=(
        PlatformAccess(("organization/*",), self_=("CreateOrganization",)),
        PlatformAccess(("provider_model/*",), viewer=("ListProviderModels",)),
    ),
)


def registry() -> CatalogRegistry:
    found = CatalogRegistry()
    found.register(IAM)
    found.register(NEXUS)
    return found


def actions_of(policy) -> set[str]:
    return {a for s in policy.document.statements for a in s.actions}


def resources_of(policy) -> set[str]:
    return {r for s in policy.document.statements for r in s.resources}


def test_roles_are_cumulative_by_level():
    found = registry()
    viewer, member, admin, owner = (roles.role_policy(r, found) for r in roles.ROLES)
    assert (
        actions_of(viewer)
        <= actions_of(member)
        <= actions_of(admin)
        <= actions_of(owner)
    )
    assert "nexus:GetWorkspace" in actions_of(viewer)
    assert "nexus:UpdateWorkspace" in actions_of(admin)
    assert "nexus:UpdateWorkspace" not in actions_of(member)


def test_no_role_reaches_a_policy_only_type_and_owner_only_actions_are_the_owners():
    found = registry()
    for role in roles.ROLES:
        policy = roles.role_policy(role, found)
        assert "nexus:UseFeature" not in actions_of(policy)
        assert not any("feature" in r for r in resources_of(policy))
    assert "nexus:DeleteWorkspace" not in actions_of(
        roles.role_policy(roles.ADMIN, found)
    )
    assert "nexus:DeleteWorkspace" in actions_of(roles.role_policy(roles.OWNER, found))


def test_personal_types_are_reached_through_their_owner():
    viewer = roles.role_policy(roles.VIEWER, registry())
    assert "${scope}/nexus:conversation/${principal.id}" in resources_of(viewer)
    assert "${scope}/nexus:conversation/${principal.id}/*" in resources_of(viewer)
    assert "${scope}/nexus:conversation/*" not in resources_of(viewer)


def test_a_container_that_takes_its_parent_roles_is_reached_from_the_parent():
    found = registry()
    found.register(
        ActionCatalog(
            "plan",
            1,
            resource_types=(
                ResourceType(
                    "board",
                    container=True,
                    parents=("nexus:workspace",),
                    parent_roles=True,
                ),
                ResourceType("card"),
                ResourceType("draft", id="path", personal=True),
            ),
            actions=(
                ActionSpec("CreateBoard", "admin", ("board",), creates=True),
                ActionSpec("GetBoard", "read", ("board",)),
                ActionSpec("GetCard", "read", ("card",)),
                ActionSpec("GetDraft", "read", ("draft",)),
            ),
        )
    )
    viewer = resources_of(roles.role_policy(roles.VIEWER, found))
    assert {
        "${scope}",
        "${scope}/plan:board/*",
        "${scope}/plan:card/*",
        "${scope}/plan:board/*/plan:card/*",
        "${scope}/plan:draft/${principal.id}",
        "${scope}/plan:board/*/plan:draft/${principal.id}/*",
    } <= viewer
    # Nexus's own containers take nothing of it.
    assert not any(r.startswith("${scope}/nexus:workspace/") for r in viewer)


def test_a_part_of_one_service_holds_the_resources_of_another():
    """A role attached at the parent reaches the resources another catalog places in a
    part (a work project holds the agent sessions of its runs)."""
    found = registry()
    found.register(
        ActionCatalog(
            "plan",
            1,
            resource_types=(
                ResourceType(
                    "board",
                    container=True,
                    parents=("nexus:workspace",),
                    parent_roles=True,
                ),
            ),
            actions=(
                ActionSpec("CreateBoard", "admin", ("board",), creates=True),
                ActionSpec("GetBoard", "read", ("board",)),
            ),
        )
    )
    found.register(
        ActionCatalog(
            "chat",
            1,
            resource_types=(ResourceType("thread", id="path", personal=True),),
            actions=(
                ActionSpec("GetThread", "read", ("thread",)),
                ActionSpec("StartThread", "write", ("thread",), creates=True),
            ),
        )
    )
    member = roles.role_policy(roles.MEMBER, found)
    reached = {
        r
        for s in member.document.statements
        if "chat:StartThread" in s.actions
        for r in s.resources
    }
    assert {
        "${scope}/chat:thread/${principal.id}",
        "${scope}/plan:board/*/chat:thread/${principal.id}/*",
    } <= reached
    # Through its owner only, as at the parent.
    assert not any(r.endswith("chat:thread/*") for r in resources_of(member))


def test_the_work_account_reads_and_cancels_the_sessions_of_runs_and_reads_pull_requests_only():
    policy = roles.work_policy()
    assert roles.SERVICE_ACCOUNTS[roles.WORK_ACCOUNT] == roles.WORK == policy.id
    sessions, accounts, forge, scan = policy.document.statements
    assert (sessions.effect, set(sessions.actions), sessions.resources) == (
        "Allow",
        {
            "agent_session:GetSession",
            "agent_session:ReadEvents",
            "agent_session:Cancel",
            "agent_session:CloseSession",  # the Master of a person who left
        },
        ("abi:*/work:project/*/agent_session:session/*",),
    )
    # And the accounts of its agents, by their form only.
    assert (accounts.sid, accounts.effect, set(accounts.actions)) == (
        "AgentAccounts",
        "Allow",
        {
            "iam:CreateAgentAccount",
            "iam:UpdateAgentAccount",
            "iam:DeleteAgentAccount",
        },
    )
    assert accounts.resources == (
        "abi:iam:agent_account/coordinator/*",
        "abi:iam:agent_account/thread/*",
        "abi:iam:agent_account/master/*",
    )
    # The pull request refresh reads the forge, and writes nothing there.
    assert (forge.effect, set(forge.actions)) == (
        "Allow",
        {
            "source_control:GetProposal",
            "source_control:ListChecks",
            "source_control:ListBranches",
            "source_control:GetDiff",
        },
    )
    # The landing's secret check is its own: scan only, never Get or Use (no value leaves the secret service).
    assert (scan.sid, scan.effect, scan.actions, scan.resources) == (
        "LandingSecretScan",
        "Allow",
        ("secret:Scan",),
        ("abi:secret:secret/*", "abi:*/secret:secret/*"),
    )
    assert roles.WORK in {p.id for p in roles.builtin_policies(registry())}


def test_admins_grant_roles_below_owner_only():
    admin = roles.role_policy(roles.ADMIN, registry())
    sids = ("AdminGrantsRolesBelowOwner", "AdminAttachesCustomerPolicies")
    grants = {s.sid: s for s in admin.document.statements if s.sid in sids}
    assert set(grants[sids[0]].resources) == {
        "${scope}/iam:attachment/builtin.admin/*",
        "${scope}/iam:attachment/builtin.member/*",
        "${scope}/iam:attachment/builtin.viewer/*",
    }
    # Customer policies (pol_…), never another managed one (owner, features).
    assert grants[sids[1]].resources == ("${scope}/iam:attachment/pol_*/*",)
    # Nothing else of admin's names the attachment type with an admin action.
    others = [s for s in admin.document.statements if s.sid not in sids]
    assert not any(
        "iam:AttachPolicy" in s.actions or "iam:DetachPolicy" in s.actions
        for s in others
    )
    owner = roles.role_policy(roles.OWNER, registry())
    assert {"iam:AttachPolicy", "iam:DetachPolicy"} <= actions_of(owner)


def test_statements_carry_valid_sids_and_stay_within_limits():
    import re

    for policy in roles.builtin_policies(registry()):
        assert len(policy.document.statements) <= 100
        sids = [s.sid for s in policy.document.statements]
        assert len(set(sids)) == len(sids), policy.id
        for statement in policy.document.statements:
            assert statement.sid and re.match(r"^[A-Za-z0-9]{1,64}$", statement.sid)
            assert len(statement.actions) <= 100


def test_platform_and_self_policies_name_registered_actions_only():
    found = registry()
    self_policy = next(p for p in roles.builtin_policies(found) if p.id == roles.SELF)
    assert actions_of(self_policy) == {
        "iam:GetPrincipal",
        "iam:RevokeTokens",
        "iam:ListKeys",
        "iam:CreateKey",
        "iam:RevokeKey",
        "nexus:CreateOrganization",
    }


def test_engine_and_api_hold_enumerated_statements_only():
    by_id = {p.id: p for p in roles.builtin_policies(registry())}
    for policy_id in (roles.ENGINE, roles.API):
        statements = by_id[policy_id].document.statements
        assert statements
        for statement in statements:
            assert statement.sid, policy_id
            assert statement.actions != ("*",), (policy_id, statement.sid)
            assert "*" not in statement.actions
        assert not any("TRANSITIONAL" in s.description for s in [by_id[policy_id]])
    api_services = {
        a.split(":")[0] for s in by_id[roles.API].document.statements for a in s.actions
    }
    assert "identity" in api_services and "nexus" in api_services
    # Nexus does not administer IAM: only the memberships, scopes and placements.
    assert not any(
        a == "iam:*" for s in by_id[roles.API].document.statements for a in s.actions
    )
    assert any(
        a == "iam:*" for s in by_id[roles.ENGINE].document.statements for a in s.actions
    )


def _platform(policy_id: str, found: CatalogRegistry):
    return next(p for p in roles.builtin_policies(found) if p.id == policy_id)


def test_a_catalogs_platform_access_joins_the_platform_policies():
    found = registry()
    self_policy = _platform(roles.SELF, found)
    viewer = _platform(roles.PLATFORM_VIEWER, found)
    member = _platform(roles.PLATFORM_MEMBER, found)
    assert "nexus:CreateOrganization" in actions_of(self_policy)
    assert "abi:nexus:organization/*" in resources_of(self_policy)
    for policy in (viewer, member):
        assert "nexus:ListProviderModels" in actions_of(policy)
        assert "abi:nexus:provider_model/*" in resources_of(policy)
    assert "nexus:ListProviderModels" not in actions_of(self_policy)


def test_the_platform_companions_reach_no_shared_object_storage_folder():
    """A role's platform companions reach the person's own objects (``my-drive``,
    ``users``), never ``naas_abi/platform-drive``: Platform Files is granted by a
    policy only, the object storage's ``*Object`` with it."""
    from naas_abi_core.services.object_storage.iam_catalog import CATALOG as OBJECTS

    found = registry()
    found.register(OBJECTS)
    for policy_id in (roles.PLATFORM_VIEWER, roles.PLATFORM_MEMBER):
        resources = resources_of(_platform(policy_id, found))
        assert (
            "abi:object_storage:object/naas_abi/my-drive/${principal.id}/*" in resources
        )
        assert "abi:object_storage:object/users/${principal.id}/*" in resources
        assert not any("platform-drive" in resource for resource in resources), (
            policy_id
        )
    for row in roles.PLATFORM_TYPES:
        assert not any("platform-drive" in resource for resource in row.resources)


def test_a_modules_catalog_declares_no_platform_access():
    with pytest.raises(CatalogError, match="platform access"):
        ActionCatalog(
            service="acme",
            version=1,
            resource_types=(ResourceType("deal"),),
            actions=(ActionSpec("GetDeal", "read", ("deal",)),),
            module="acme",
            platform_access=(PlatformAccess(("deal/*",), viewer=("GetDeal",)),),
        )


@pytest.mark.parametrize(
    "access, error",
    [
        (PlatformAccess(("ghost/*",), viewer=("GetWorkspace",)), "not <type>/<id>"),
        (PlatformAccess(("workspace",), viewer=("GetWorkspace",)), "not <type>/<id>"),
        (PlatformAccess(("workspace/*",), viewer=("Nope",)), "unknown action"),
    ],
)
def test_platform_access_names_this_catalogs_types_and_actions(access, error):
    with pytest.raises(CatalogError, match=error):
        ActionCatalog(
            service="acme",
            version=1,
            resource_types=(ResourceType("workspace"),),
            actions=(ActionSpec("GetWorkspace", "read", ("workspace",)),),
            platform_access=(access,),
        )


def test_only_an_admin_action_is_owner_only():
    with pytest.raises(CatalogError, match="owner-only"):
        ActionCatalog(
            service="acme",
            version=1,
            resource_types=(ResourceType("workspace"),),
            actions=(
                ActionSpec("GetWorkspace", "read", ("workspace",), owner_only=True),
            ),
        )


def test_only_a_container_type_keeps_out_the_roles_at_my_workspaces():
    with pytest.raises(CatalogError, match="only a container type keeps out"):
        ActionCatalog(
            service="acme",
            version=1,
            resource_types=(ResourceType("workspace", no_membership_roles=True),),
            actions=(ActionSpec("GetWorkspace", "read", ("workspace",)),),
        )


def test_the_flags_survive_the_catalog_format_and_the_wire():
    from naas_abi_core.services.iam.adapters import iam_nats_codec as codec

    assert ActionCatalog.from_dict(NEXUS.to_dict(stored=True)) == NEXUS
    # The stored form has the format; read back from a store without one, it
    # is an older writer's.
    assert "format" not in NEXUS.to_dict()
    flags = ActionCatalog(
        service="nexus",
        version=1,
        resource_types=(ResourceType("feature", policy_only=True),),
        actions=(ActionSpec("UseFeature", "read", ("feature",)),),
    )
    assert ActionCatalog.from_dict(flags.to_dict(), stored=True).format == 1
    assert codec.catalog_from_pb(codec.catalog_to_pb(NEXUS)) == NEXUS


def test_a_stored_catalog_before_container_paths_reads_its_container_as_an_id_prefix():
    """Formats 1 and 2 called ``id_prefix`` ``container``."""
    stored = {
        "service": "document",
        "version": 1,
        "format": 2,
        "resource_types": [{"name": "namespace", "id": "path", "container": True}],
        "actions": [{"name": "Find", "level": "read", "resource_types": ["namespace"]}],
    }
    namespace = ActionCatalog.from_dict(stored, stored=True).resource_types[0]
    assert (namespace.id_prefix, namespace.container) == (True, False)
    # Written now, ``container`` is the new flag and ``id_prefix`` its own.
    types = [{"name": "namespace", "id": "path", "id_prefix": True}]
    fresh = ActionCatalog.from_dict(
        {**stored, "format": 3, "resource_types": types}, stored=True
    )
    assert fresh.resource_types[0] == namespace


def test_a_catalog_over_nats_keeps_its_container_flag_whatever_its_format():
    """Field 9 is set by writers of today only, whatever the ``format`` they
    send (none, from a module's SDK); an older writer's field 4, then
    ``container``, is read as ``id_prefix``."""
    from naas_abi_core.services.iam.adapters import iam_nats_codec as codec

    message = codec.catalog_to_pb(NEXUS)
    message.format = 0
    read = codec.catalog_from_pb(message)
    assert [t.container for t in read.resource_types] == [
        t.container for t in NEXUS.resource_types
    ]
    old = pb.ActionCatalog(
        service="document",
        version=1,
        resource_types=[pb.ResourceType(name="namespace", id="path", id_prefix=True)],
        actions=[
            pb.ActionSpec(name="Find", level="read", resource_types=["namespace"])
        ],
    )
    namespace = codec.catalog_from_pb(old).resource_types[0]
    assert (namespace.id_prefix, namespace.container) == (True, False)


def test_core_roles_name_no_nexus_action_or_type():
    """naas_abi is a module: its catalog's flags say what the roles leave out
    (``builtin.api``, Nexus's own account, aside)."""
    assert not any(row.service == "nexus" for row in roles.PLATFORM_TYPES)
    source = inspect.getsource(roles).replace(
        '_everything_of("NexusOwnActions", "nexus")', ""
    )
    assert "nexus:" not in source
    assert '"nexus"' not in source
    assert "feature" not in source.replace("builtin.features.", "")


# -- roles per container ---------------------------------------------------------


def _statements_with(policy, action: str) -> list:
    return [s for s in policy.document.statements if action in s.actions]


def test_a_container_type_is_decided_at_the_container_and_created_in_it():
    """The actions on a container type cover the container the role is
    attached at, ``${scope}``; its create action ``${scope}/<svc>:<type>/*``,
    the containers of that type made in it."""
    found = registry()
    for role in roles.ROLES:
        policy = roles.role_policy(role, found)
        for statement in _statements_with(policy, "nexus:GetWorkspace"):
            assert statement.resources == ("${scope}",)
        for statement in _statements_with(policy, "nexus:CreateWorkspace"):
            assert "${scope}/nexus:workspace/*" in statement.resources
            assert "${scope}" not in statement.resources
        # Neither form reaches a container below the one it is attached at.
        assert "${scope}/nexus:workspace/*" not in {
            r
            for s in policy.document.statements
            if "nexus:GetWorkspace" in s.actions
            for r in s.resources
        }
    viewer = roles.role_policy(roles.VIEWER, found)
    assert _statements_with(viewer, "nexus:GetWorkspace")
    assert not _statements_with(viewer, "nexus:CreateWorkspace")
    member = roles.role_policy(roles.MEMBER, found)
    assert _statements_with(member, "nexus:CreateWorkspace")
    owner = roles.role_policy(roles.OWNER, found)
    assert _statements_with(owner, "nexus:DeleteWorkspace")[0].resources == (
        "${scope}",
    )


def test_a_role_names_what_sits_in_its_container_never_the_platform():
    found = registry()
    for role in roles.ROLES:
        for resource in resources_of(roles.role_policy(role, found)):
            assert resource == "${scope}" or resource.startswith("${scope}/"), (
                role,
                resource,
            )


def test_the_platform_policies_grant_no_model():
    """Models come from model-set policies (Nexus's "Models · <set>"), never from
    being a workspace's viewer or member."""
    from naas_abi_core.services.model_registry.iam_catalog import CATALOG as MODELS

    found = registry()
    found.register(MODELS)
    for policy_id in (roles.PLATFORM_VIEWER, roles.PLATFORM_MEMBER, roles.SELF):
        policy = _platform(policy_id, found)
        assert not {a for a in actions_of(policy) if a.startswith("model_registry:")}
        assert not {r for r in resources_of(policy) if "model_registry:" in r}


def test_self_grants_join_the_self_policy_and_read_back():
    found = registry()
    grants = [roles.SelfGrant("nexus:CreateWorkspace", ("abi:nexus:workspace/*",))]
    nexus = ActionCatalog(
        service="nexus",
        version=2,
        resource_types=NEXUS.resource_types,
        actions=NEXUS.actions,
        platform_access=(),
    )
    found.register(nexus)
    self_policy = next(
        p
        for p in roles.builtin_policies(found, self_grants=grants)
        if p.id == roles.SELF
    )
    assert "nexus:CreateWorkspace" in actions_of(self_policy)
    assert "abi:nexus:workspace/*" in resources_of(self_policy)
    assert "nexus:CreateOrganization" not in actions_of(self_policy)
    assert roles.stored_self_grants(self_policy) == grants
    # An action no registered catalog declares is not granted.
    unknown = [roles.SelfGrant("nexus:Nothing", ("abi:nexus:workspace/*",))]
    self_policy = next(
        p
        for p in roles.builtin_policies(found, self_grants=unknown)
        if p.id == roles.SELF
    )
    assert "nexus:Nothing" not in actions_of(self_policy)
