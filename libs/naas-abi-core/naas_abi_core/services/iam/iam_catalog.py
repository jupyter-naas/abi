"""IAM's own catalog and the seals.

IAM authorizes its own operations with these actions, like any other service.
Four resource types are named in a container: ``attachment``, in its
attachment's scope's container, ``policy`` and ``group``, in the container that
owns them, so the admins of a container manage its roles, policies and groups, and
``view_as``, the person a view is made of, in the container the view is of.
The platform's own are named at the platform, where no ``${scope}`` reaches
them. Every other type is platform-level.
"""

from __future__ import annotations

from naas_abi_core.services.document.iam_catalog import SEALS as DOCUMENT_SEALS
from naas_abi_core.services.iam.agent_accounts import SEALS as AGENT_ACCOUNT_SEALS
from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)
from naas_abi_core.services.iam.IAMPorts import Seal
from naas_abi_core.services.secret.iam_catalog import SEALS as SECRET_SEALS
from naas_abi_core.services.triple_store.iam_catalog import SEALS as GRAPH_SEALS

SERVICE = "iam"
SUBJECT_PREFIX = "abi.iam.v1"
# The records of the administration changes made to IAM (``IAMChangeEventOntology``, #1866),
# and of its own changes no administrator makes (``IAMEventOntology``, #1868).
EVENTS = "http://ontology.naas.ai/abi/iam/"


def _action(
    name: str,
    level: str,
    types: tuple[str, ...],
    *operations: str,
    creates: bool = False,
    events: tuple[str, ...] = (),
) -> ActionSpec:
    subjects = tuple(f"{SUBJECT_PREFIX}.{operation}" for operation in operations)
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=types,
        creates=creates,
        subjects=subjects,
        events=event_types(EVENTS, *events),
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    # 2: SubmitManifest, and the subjects of keys and manifests.
    # 3: RevokeTokens, and the exchange of tokens.
    # 4: ClaimPendingGrants, and the subjects of pending grants and IdP group
    # bindings.
    # 5: policies and groups are placed at the scope that owns them.
    # 6: organisation and workspace sets (GetSet, PutSet).
    # 7: no more sets (the store's migration takes their actions out of the
    # policies that named them).
    # 8: container paths: the registry of containers (``container``) and the
    # rewrite of the names before them (RewriteNames); PutScope and
    # DeleteScope authorize nothing but the reading of the legacy sets.
    # 9: viewing as a principal (``view_as``, ViewAs), in process only.
    # 10: renaming a group (UpdateGroup).
    # 11: membership and level groups: marking one (mark_group, UpdateGroup),
    # a principal's memberships and a container's members (GetGroup).
    # 12: the accounts of the work service's agents (``agent_account``,
    # ``agent_accounts.py``): CreateAgentAccount, UpdateAgentAccount,
    # DeleteAgentAccount, in process only, sealed to ``work``.
    # 13: 12 with the audit events of IAM's own actions (``ActionSpec.events``,
    # ``event_types``), which came from the other side of a merge.
    # 14: the agent accounts' actions name their event, ``ServiceAccountChange``,
    # which IAM emits itself.
    version=14,
    resource_types=(
        ResourceType("principal", id="opaque", placement="platform"),
        ResourceType(
            "group",
            id="opaque",
            placement="placed",
            description="group/<group id>, at the scope that owns it.",
        ),
        ResourceType(
            "policy",
            id="opaque",
            placement="placed",
            description="policy/<policy id>, at the scope that owns it.",
        ),
        ResourceType(
            "attachment",
            id="path",
            placement="placed",
            description="attachment/<policy id>/<principal id>, at its scope.",
        ),
        ResourceType(
            "view_as",
            id="opaque",
            placement="placed",
            description="view_as/<principal id>, in the container the view is of.",
        ),
        ResourceType("key", id="path", placement="platform", personal=True),
        ResourceType("manifest", id="opaque", placement="platform"),
        ResourceType("placement", id="path", placement="platform"),
        ResourceType(
            "scope",
            id="path",
            placement="platform",
            description="Deprecated: the orgs and workspaces before container paths.",
        ),
        ResourceType(
            "container",
            id="path",
            placement="platform",
            description="container/<service>/<type>/<id>: IAM's record of a container.",
        ),
        ResourceType("catalog", id="opaque", placement="platform"),
        ResourceType("audience", id="opaque", placement="platform"),
        ResourceType(
            "agent_account",
            id="path",
            placement="platform",
            description=(
                "agent_account/<form>/<organisation>/<person>[/<key>]: the account of "
                "a coordinator, a thread's agent or a Master, by its name. Sealed to "
                "the work service's account."
            ),
        ),
    ),
    actions=(
        _action("ListPrincipals", "list", ("principal",), "list_principals"),
        _action("ListGroups", "list", ("group",), "list_groups"),
        _action(
            "ListPolicies", "list", ("policy",), "list_policies", "list_sub_policies"
        ),
        _action(
            "ListAttachments",
            "list",
            ("attachment",),
            "list_attachments",
            "list_pending_grants",
            "list_idp_bindings",
        ),
        _action("ListKeys", "list", ("key",), "list_keys"),
        _action("ListManifests", "list", ("manifest",), "list_manifests"),
        _action("ListPlacements", "list", ("placement",), "list_placements"),
        _action(
            "GetPrincipal", "read", ("principal",), "get_principal", "resolve_user"
        ),
        _action(
            "GetGroup",
            "read",
            ("group",),
            "get_group",
            "list_principal_groups",
            "list_memberships",
            "list_container_members",
        ),
        _action("GetPolicy", "read", ("policy",), "get_policy"),
        _action("GetManifest", "read", ("manifest",), "get_manifest"),
        _action("Explain", "read", ("principal",), "explain"),
        _action("Simulate", "read", ("principal",)),
        _action("ExchangeToken", "write", ("audience",), "exchange_token"),
        _action(
            "RevokeTokens",
            "admin",
            ("principal",),
            "revoke_tokens",
            events=("TokenRevocation",),
        ),
        _action(
            "CreateUser",
            "admin",
            ("principal",),
            "ensure_user",
            creates=True,
            events=("PrincipalChange",),
        ),
        _action(
            "CreateServiceAccount",
            "admin",
            ("principal",),
            "create_service_account",
            creates=True,
            events=("ServiceAccountChange",),
        ),
        _action(
            "DeletePrincipal",
            "admin",
            ("principal",),
            "delete_principal",
            events=("PrincipalChange",),
        ),
        _action(
            "SuspendPrincipal",
            "admin",
            ("principal",),
            "suspend_principal",
            events=("PrincipalChange",),
        ),
        _action(
            "ResumePrincipal",
            "admin",
            ("principal",),
            "resume_principal",
            events=("PrincipalChange",),
        ),
        _action("LinkUser", "admin", ("principal",), events=("PrincipalChange",)),
        # Seeing the product as another person, read-only: decided by
        # ``IAMService.view_as_verdict`` with the rule that the person holds no
        # more than the viewer. In process only: no subject.
        _action("ViewAs", "admin", ("view_as",), events=("ViewAsSession",)),
        _action(
            "CreateGroup",
            "admin",
            ("group",),
            "create_group",
            creates=True,
            events=("GroupChange",),
        ),
        _action(
            "UpdateGroup",
            "admin",
            ("group",),
            "update_group",
            "mark_group",
            events=("GroupChange",),
        ),
        _action(
            "DeleteGroup", "admin", ("group",), "delete_group", events=("GroupChange",)
        ),
        _action(
            "AddGroupMember",
            "admin",
            ("group",),
            "add_group_member",
            events=("GroupMembershipChange",),
        ),
        _action(
            "RemoveGroupMember",
            "admin",
            ("group",),
            "remove_group_member",
            events=("GroupMembershipChange",),
        ),
        _action(
            "MapIdpGroup",
            "admin",
            ("group",),
            "map_idp_group",
            events=("GroupMembershipChange",),
        ),
        _action(
            "UnmapIdpGroup",
            "admin",
            ("group",),
            "unmap_idp_group",
            events=("GroupMembershipChange",),
        ),
        _action(
            "CreatePolicy",
            "admin",
            ("policy",),
            "create_policy",
            creates=True,
            events=("PolicyChange",),
        ),
        _action(
            "UpdatePolicy",
            "admin",
            ("policy",),
            "update_policy",
            events=("PolicyChange",),
        ),
        _action(
            "DeletePolicy",
            "admin",
            ("policy",),
            "delete_policy",
            events=("PolicyChange",),
        ),
        # An invitation is an attachment to someone who has not signed in yet,
        # and a bound IdP group holds one through an ABI group: both need the
        # right to attach (or detach) that policy at that scope, no more.
        _action(
            "AttachPolicy",
            "admin",
            ("attachment",),
            "attach_policy",
            "attachable_policies",
            "create_pending_grant",
            "bind_idp_group",
            events=("PolicyAttachmentChange",),
        ),
        _action(
            "DetachPolicy",
            "admin",
            ("attachment",),
            "detach_policy",
            "revoke_pending_grant",
            "unbind_idp_group",
            events=("PolicyAttachmentChange",),
        ),
        # The identity service, at a user's sign-in: grants an invitation named.
        _action(
            "ClaimPendingGrants",
            "admin",
            ("principal",),
            "claim_pending_grants",
        ),
        _action(
            "CreateKey",
            "admin",
            ("key",),
            "create_key",
            creates=True,
            events=("ServiceAccountChange",),
        ),
        _action(
            "RevokeKey",
            "admin",
            ("key",),
            "revoke_key",
            events=("ServiceAccountChange",),
        ),
        # A module submits its own manifest (builtin.module_bootstrap).
        _action(
            "SubmitManifest",
            "write",
            ("manifest",),
            "submit_manifest",
            events=("ManifestSubmitted",),
        ),
        _action(
            "ApproveManifest",
            "admin",
            ("manifest",),
            "approve_manifest",
            events=("ManifestApproval",),
        ),
        _action(
            "RejectManifest",
            "admin",
            ("manifest",),
            "reject_manifest",
            events=("ManifestApproval",),
        ),
        _action("PutPlacement", "admin", ("placement",), "put_placement"),
        _action("DeletePlacement", "admin", ("placement",), "delete_placement"),
        # Deprecated: kept so a policy naming them never blocks the catalog;
        # DeleteScope reads the legacy sets (IAMService.legacy_scope_sets).
        _action("PutScope", "admin", ("scope",)),
        _action("DeleteScope", "admin", ("scope",)),
        _action("RewriteNames", "admin", ("container",)),
        _action("RegisterCatalog", "admin", ("catalog",), "register_catalog"),
        # In process only: the work service makes and changes its agents' accounts.
        _action(
            "CreateAgentAccount",
            "admin",
            ("agent_account",),
            creates=True,
            events=("ServiceAccountChange",),
        ),
        _action(
            "UpdateAgentAccount",
            "admin",
            ("agent_account",),
            events=("ServiceAccountChange",),
        ),
        _action(
            "DeleteAgentAccount",
            "admin",
            ("agent_account",),
            events=("ServiceAccountChange",),
        ),
    ),
)

# Sealed in code, each next to its service: no policy, no API and
# no OBO user opens them.
SEALS: tuple[Seal, ...] = (
    *DOCUMENT_SEALS,
    *SECRET_SEALS,
    *AGENT_ACCOUNT_SEALS,
    *GRAPH_SEALS,
)
