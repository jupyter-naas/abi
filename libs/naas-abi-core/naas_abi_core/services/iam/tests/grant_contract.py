"""Grant only what you hold: the acceptance scenarios, run in process
(``IAMService_grants_test.py``) and over NATS
(``IAMSecondaryAdapterNATSClient_test.py``).

``as_user(record, scope=None)`` is a context manager yielding the
``IIAMService`` a call makes as that user, narrowed by ``scope`` (a token's
``abi_scope``) when given; the setup is the engine's, on ``iam`` directly.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType
from naas_abi_core.services.iam.IAMPorts import (
    ActionOrigin,
    GrantableAction,
    GrantNotHeldError,
    IAMNotFoundError,
    IIAMService,
    PrincipalRecord,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import anywhere, matches
from naas_abi_core.services.iam.tests.iam_harness import NEXUS as CONTAINERS
from naas_abi_core.services.iam.tests.iam_harness import (
    below,
    document,
    org,
    statement,
    workspace,
)

ORG = "org-1"
WS1, WS2 = workspace("ws-1", ORG), workspace("ws-2", ORG)
ORG_SCOPE, ORG_WIDE = org(ORG), below(ORG)
QUERY, INSERT = "triple_store:Query", "triple_store:Insert"
GRAPHS = "${scope}/triple_store:graph/*"

# Nexus's containers (the organisation and its workspaces) and its feature
# type, as Nexus registers them: a policy grants a feature, no role.
NEXUS = ActionCatalog(
    service="nexus",
    version=CONTAINERS.version + 1,
    resource_types=(
        *CONTAINERS.resource_types,
        ResourceType("feature", id="opaque", policy_only=True),
    ),
    actions=(*CONTAINERS.actions, ActionSpec("UseFeature", "read", ("feature",))),
)


def features(*keys: str) -> dict:
    """A workspace's "Features of <role>": ``UseFeature`` on ``keys`` at its scope."""
    return reader(
        ["nexus:UseFeature"], [f"${{scope}}/nexus:feature/{key}" for key in keys]
    )


AsUser = Callable[..., AbstractContextManager[IIAMService]]


def reader(actions: Sequence[str] = (QUERY,), resources: Sequence[str] = (GRAPHS,)):
    return document(statement("Allow", list(actions), list(resources)))


@dataclass
class Team:
    owner: PrincipalRecord  # owner of ws-1
    admin: PrincipalRecord  # admin of ws-1
    org_admin: PrincipalRecord  # admin of the org, mirrored below it
    member: PrincipalRecord  # member of ws-1
    colleague: PrincipalRecord  # member of ws-2
    root: PrincipalRecord  # the platform admin


def team(iam: IAMService) -> Team:
    with as_service_account("engine"):
        iam.register_catalog(NEXUS)
    with as_service_account("api"):
        iam.register_container("nexus", "organization", ORG)
        for ws in ("ws-1", "ws-2"):
            iam.register_container("nexus", "workspace", ws, parent=ORG_SCOPE)
    with as_service_account("engine"):
        users = {
            name: iam.ensure_user("https://idp.example", name)
            for name in ("owner", "admin", "org-admin", "member", "colleague", "root")
        }
        iam.attach_policy(roles.OWNER, users["owner"].id, WS1)
        iam.attach_policy(roles.ADMIN, users["admin"].id, WS1)
        iam.attach_policy(roles.ADMIN, users["org-admin"].id, ORG_SCOPE)
        iam.attach_policy(roles.ADMIN, users["org-admin"].id, ORG_WIDE)
        iam.attach_policy(roles.MEMBER, users["member"].id, WS1)
        iam.attach_policy(roles.MEMBER, users["colleague"].id, WS2)
        iam.attach_policy(roles.PLATFORM_ADMIN, users["root"].id)
    return Team(
        users["owner"],
        users["admin"],
        users["org-admin"],
        users["member"],
        users["colleague"],
        users["root"],
    )


def custom(iam: IAMService, name: str, *statements: dict, scope: str | None = WS1):
    """A user holding one custom policy, attached at ``scope`` with a viewer's
    role there (unscoped: alone)."""
    with as_service_account("engine"):
        user = iam.ensure_user("https://idp.example", name)
        policy = iam.create_policy(name, document(*statements))
        iam.attach_policy(policy.id, user.id, scope)
        if scope is not None:
            iam.attach_policy(roles.VIEWER, user.id, scope)
    return user


def refused(call: Callable[[], Any], *named: str) -> GrantNotHeldError:
    with pytest.raises(GrantNotHeldError) as found:
        call()
    for part in named:
        assert part in str(found.value), str(found.value)
    return found.value


def run_narrower_admin_writes_wider_policy(iam: IAMService, as_user: AsUser) -> None:
    team(iam)
    editor = custom(
        iam,
        "editor",
        statement(
            "Allow",
            ["iam:CreatePolicy", "iam:UpdatePolicy", "iam:GetPolicy"],
            ["${scope}/iam:policy/*"],
        ),
        statement("Allow", [QUERY], [GRAPHS]),
    )
    with as_user(editor) as session:
        policy = session.create_policy("readers", reader(), scope=WS1)
        refused(
            lambda: session.create_policy("writers", reader([INSERT]), scope=WS1),
            INSERT,
            f"{WS1}/triple_store:graph/*",
        )
        # A wildcard expands to what the catalog has: Insert among it.
        refused(
            lambda: session.create_policy("all", reader(["triple_store:*"]), scope=WS1),
            "triple_store:",
        )
        refused(
            lambda: session.update_policy(
                policy.id, expected_revision=1, document=reader([QUERY, INSERT])
            ),
            INSERT,
            policy.id,
        )
        # A Deny needs no cover.
        session.update_policy(
            policy.id,
            expected_revision=1,
            document=document(
                statement("Allow", [QUERY], [GRAPHS]),
                statement(
                    "Deny", ["triple_store:*"], ["${scope}/triple_store:graph/hr*"]
                ),
            ),
        )


def run_admin_cannot_make_itself_owner(iam: IAMService, as_user: AsUser) -> None:
    """The escalation #373 opened: a policy that attaches owner, made and
    attached by an admin of the workspace or of the org."""
    t = team(iam)
    escalate = document(
        statement(
            "Allow",
            ["iam:AttachPolicy"],
            ["${scope}/iam:attachment/builtin.owner/*"],
        )
    )
    for who, scope in ((t.admin, WS1), (t.org_admin, ORG_SCOPE)):
        with as_user(who) as session, pytest.raises(GrantNotHeldError) as found:
            session.create_policy("esc", escalate, scope=scope)
        assert "attachment/builtin.owner/*" in str(found.value)
    with as_service_account("engine"):
        # Made by someone who may: an admin still cannot attach it to itself.
        made = iam.create_policy("esc", escalate, scope=WS1)
    with as_user(t.admin) as session:
        refused(lambda: session.attach_policy(made.id, t.admin.id, WS1), made.id)
    with as_user(t.owner) as session:
        session.attach_policy(made.id, t.admin.id, WS1)  # the owner holds it


def run_owner_grants_a_feature_it_lacks(iam: IAMService, as_user: AsUser) -> None:
    t = team(iam)
    with as_service_account("engine"):
        iam.register_catalog(NEXUS)
        chat_of_owner = iam.create_policy(
            "Features of owner", features("chat"), scope=WS1
        )
        iam.attach_policy(chat_of_owner.id, t.owner.id, WS1)
        every_feature = iam.create_policy(
            "every feature",
            reader(["nexus:UseFeature"], ["${scope}/nexus:feature/*"]),
        )
    with as_user(t.owner) as session:
        refused(
            lambda: session.create_policy(
                "features",
                reader(["nexus:UseFeature"], ["${scope}/nexus:feature/*"]),
                scope=WS1,
            ),
            "nexus:UseFeature",
            f"{WS1}/nexus:feature/*",
        )
        refused(
            lambda: session.attach_policy(every_feature.id, t.member.id, WS1),
            "nexus:UseFeature",
        )
        chat = session.create_policy(
            "chat",
            reader(["nexus:UseFeature"], ["${scope}/nexus:feature/chat"]),
            scope=WS1,
        )
        session.attach_policy(chat.id, t.member.id, WS1)


def run_narrowed_key_grants_no_write(iam: IAMService, as_user: AsUser) -> None:
    """A key that reads (plus the right to attach) cannot grant a write role."""
    t = team(iam)
    read_only = [
        {
            "effect": "Allow",
            "actions": ["*:List*", "*:Get*", "*:Query*", "*:Read*", "iam:AttachPolicy"],
            "resources": ["*"],
        }
    ]
    with as_user(t.admin, scope=read_only) as session:
        refused(
            lambda: session.attach_policy(roles.MEMBER, t.colleague.id, WS1),
            "scope of your credential",
        )
        session.attach_policy(roles.VIEWER, t.colleague.id, WS1)
    with as_user(t.admin) as session:
        session.attach_policy(roles.MEMBER, t.colleague.id, WS1)


def run_group_member_exceeds_adder(iam: IAMService, as_user: AsUser) -> None:
    """The second escalation #373 opened: owner attached to a group the admin
    may add itself to."""
    t = team(iam)
    with as_service_account("engine"):
        owners = iam.create_group("owners", scope=WS1)
        iam.attach_policy(roles.OWNER, owners.id, WS1)
        readers = iam.create_group("readers", scope=WS1)
        iam.attach_policy(
            iam.create_policy("r", reader(), scope=WS1).id, readers.id, WS1
        )
    with as_user(t.admin) as session:
        refused(
            lambda: session.add_group_member(owners.id, t.admin.id),
            "builtin.owner",
            WS1,
        )
        session.add_group_member(readers.id, t.member.id)
    with as_service_account("engine"):
        assert iam.list_group_members(owners.id) == []
    with as_user(t.owner) as session:
        session.add_group_member(owners.id, t.admin.id)


def run_group_feature_policy_is_checked(iam: IAMService, as_user: AsUser) -> None:
    """No role brings a feature: a group's feature policy is an attachment like
    any other, so whoever adds a member holds what it grants."""
    t = team(iam)
    with as_service_account("engine"):
        iam.register_catalog(NEXUS)
        of_owner = iam.create_policy(
            "Features of owner", features("chat", "billing"), scope=WS1
        )
        of_member = iam.create_policy("Features of member", features("chat"), scope=WS1)
        iam.attach_policy(of_owner.id, t.owner.id, WS1)
        iam.attach_policy(of_member.id, t.admin.id, WS1)
        chat = iam.create_group("chat", scope=WS1)
        iam.attach_policy(roles.MEMBER, chat.id, WS1)
        iam.attach_policy(of_member.id, chat.id, WS1)
        billing = iam.create_group("billing", scope=WS1)
        iam.attach_policy(roles.MEMBER, billing.id, WS1)
    with as_user(t.owner) as session:
        session.attach_policy(of_owner.id, billing.id, WS1)
    with as_user(t.admin) as session:
        session.add_group_member(chat.id, t.member.id)
        refused(
            lambda: session.add_group_member(billing.id, t.member.id),
            of_owner.id,
            f"{WS1}/nexus:feature/billing",
        )
    with as_user(t.owner) as session:
        session.add_group_member(billing.id, t.member.id)


def _inviter(iam: IAMService):
    """May attach member at ws-1, holds a viewer's reach."""
    return custom(
        iam,
        "inviter",
        statement(
            "Allow",
            ["iam:AttachPolicy"],
            [
                "${scope}/iam:attachment/builtin.member/*",
                "${scope}/iam:attachment/builtin.viewer/*",
            ],
        ),
    )


def run_invitation_to_a_role_the_inviter_lacks(
    iam: IAMService, as_user: AsUser
) -> None:
    t = team(iam)
    inviter = _inviter(iam)
    with as_user(inviter) as session:
        refused(
            lambda: session.create_pending_grant(
                "builtin", "eve@example.com", roles.MEMBER, WS1
            ),
            roles.MEMBER,
        )
        session.create_pending_grant("builtin", "eve@example.com", roles.VIEWER, WS1)
    with as_user(t.admin) as session:
        session.create_pending_grant("builtin", "eve@example.com", roles.MEMBER, WS1)


def run_idp_binding(iam: IAMService, as_user: AsUser) -> None:
    t = team(iam)
    inviter = _inviter(iam)
    with as_user(inviter) as session:
        refused(
            lambda: session.bind_idp_group("acme", "Sales", roles.MEMBER, WS1),
            roles.MEMBER,
        )
    with as_service_account("engine"):
        # Refused before the group is made: nothing is left behind.
        assert iam.list_idp_bindings() == []
        assert iam.resolve_idp_groups("acme", ["Sales"]) == []
    with as_user(t.admin) as session:
        binding = session.bind_idp_group("acme", "Sales", roles.MEMBER, WS1)
    with as_user(inviter) as session:
        # Bound already: binding it again grants nothing, so nothing to hold.
        again = session.bind_idp_group("acme", "Sales", roles.MEMBER, WS1)
        assert again.attachment_id == binding.attachment_id


def run_delegated_approver(iam: IAMService, as_user: AsUser) -> None:
    team(iam)
    approver = custom(
        iam,
        "approver",
        statement(
            "Allow",
            ["iam:ApproveManifest", "iam:GetManifest", "iam:ListManifests"],
            ["abi:iam:manifest/*"],
        ),
        statement("Allow", [QUERY], ["abi:triple_store:graph/*"]),
        scope=None,
    )
    with as_service_account("engine"):
        account = iam.create_service_account("module/acme/people")
    manifest = document(
        statement("Allow", [QUERY, INSERT], ["abi:triple_store:graph/${module.id}-*"])
    )
    with use_call_context(
        CallContext(
            principal=Principal(
                id=account.id, kind="service_account", name=account.name
            )
        )
    ):
        iam.submit_manifest("people", "acme", manifest)
    with as_user(approver) as session:
        refused(
            lambda: session.approve_manifest(account.id),
            INSERT,
            "abi:triple_store:graph/people-*",
        )
        approved = session.approve_manifest(
            account.id,
            document=document(
                statement("Allow", [QUERY], ["abi:triple_store:graph/${module.id}-*"])
            ),
        )
        assert approved.status == "approved"


def run_bus_wildcards_are_checked(iam: IAMService, as_user: AsUser) -> None:
    """The bus has no catalog, yet the broker turns ``bus:*``, ``*`` and
    ``*:Publish`` into publishing and consuming a topic: each is checked as the
    bus's names are."""
    team(iam)
    approvals = ["iam:ApproveManifest", "iam:GetManifest", "iam:ListManifests"]
    payments = "abi:bus:topic/payments"
    approver = custom(
        iam,
        "approver",
        statement("Allow", approvals, ["abi:iam:manifest/*"]),
        scope=None,
    )
    bus_holder = custom(
        iam,
        "bus holder",
        statement("Allow", approvals, ["abi:iam:manifest/*"]),
        statement("Allow", ["*"], [payments]),  # a policy names the bus so
        scope=None,
    )
    with as_service_account("engine"):
        account = iam.create_service_account("module/acme/payments")
    with use_call_context(
        CallContext(
            principal=Principal(
                id=account.id, kind="service_account", name=account.name
            )
        )
    ):
        iam.submit_manifest(
            "payments", "acme", document(statement("Allow", ["*"], [payments]))
        )
    variants = (["*"], ["bus:*"], ["*:Publish", "*:Consume"], ["b*:*"])
    with as_user(approver) as session:

        def approve(actions: list[str]) -> Callable[[], Any]:
            return lambda: session.approve_manifest(
                account.id, document=document(statement("Allow", actions, [payments]))
            )

        for actions in variants:
            refused(approve(actions), "bus:", payments)
        refused(lambda: session.approve_manifest(account.id), "bus:Publish", payments)
    with as_user(bus_holder) as session:
        approved = session.approve_manifest(
            account.id, document=document(statement("Allow", ["bus:*"], [payments]))
        )
        assert approved.status == "approved"


def run_bus_topics_are_compared_as_the_broker_grants_them(
    iam: IAMService, as_user: AsUser
) -> None:
    """The broker grants the decoded topic: a raw ``:`` or a percent-encoded
    spelling of a topic is checked as that topic."""
    team(iam)
    approvals = ["iam:ApproveManifest", "iam:GetManifest", "iam:ListManifests"]
    approver = custom(
        iam,
        "approver",
        statement("Allow", approvals, ["abi:iam:manifest/*"]),
        scope=None,
    )
    guarded = custom(
        iam,
        "guarded",
        statement("Allow", approvals, ["abi:iam:manifest/*"]),
        statement("Allow", ["*"], ["abi:bus:topic/*"]),
        statement("Deny", ["*"], ["abi:bus:topic/payments"]),
        scope=None,
    )
    with as_service_account("engine"):
        account = iam.create_service_account("module/acme/topics")
    with use_call_context(
        CallContext(
            principal=Principal(
                id=account.id, kind="service_account", name=account.name
            )
        )
    ):
        iam.submit_manifest(
            "topics",
            "acme",
            document(statement("Allow", ["*"], ["abi:bus:topic/*"])),
        )

    def approve(
        session: IIAMService, actions: list[str], topic: str
    ) -> Callable[[], Any]:
        return lambda: session.approve_manifest(
            account.id,
            document=document(statement("Allow", actions, [f"abi:bus:topic/{topic}"])),
        )

    with as_user(approver) as session:
        for actions in (["bus:Publish", "bus:Consume"], ["bus:*"], ["*"]):
            refused(approve(session, actions, "a:b"), "bus:", "topic/a%3Ab")
        # A variable no module fills, a raw ":" around it: still a topic.
        refused(
            approve(session, ["bus:Publish"], "payments.x:${principal.id}"),
            "bus:Publish",
            "topic/payments.x%3A${principal.id}",
        )
    with as_user(guarded) as session:
        refused(approve(session, ["*"], "pay%6Dents"), "bus:", "Deny")
        refused(approve(session, ["*"], "payments"), "bus:", "Deny")
        # A topic's stream holds its sub-topics: a Deny of it refuses them.
        refused(approve(session, ["*"], "payments.eu"), "bus:", "Deny")
    hierarchy = custom(
        iam,
        "hierarchy",
        statement("Allow", approvals, ["abi:iam:manifest/*"]),
        statement("Allow", ["*"], ["abi:bus:topic/*"]),
        statement("Deny", ["*"], ["abi:bus:topic/payments*"]),
        scope=None,
    )
    with as_user(hierarchy) as session:
        refused(approve(session, ["*"], "pay%6Dents.${principal.id}"), "bus:", "Deny")
    with as_user(guarded) as session:
        assert approve(session, ["*"], "orders")().status == "approved"


def run_a_topic_names_only_module_variables(iam: IAMService, as_user: AsUser) -> None:
    """The broker substitutes nothing: a manifest's topic may name its module
    (bound when approved), never a variable left as written."""
    team(iam)
    approver = custom(
        iam,
        "approver",
        statement(
            "Allow",
            ["iam:ApproveManifest", "iam:GetManifest", "iam:ListManifests"],
            ["abi:iam:manifest/*"],
        ),
        statement("Allow", ["*"], ["abi:bus:topic/*"]),
        scope=None,
    )
    with as_service_account("engine"):
        account = iam.create_service_account("module/acme/feeds")
    module = CallContext(
        principal=Principal(id=account.id, kind="service_account", name=account.name)
    )
    with use_call_context(module), pytest.raises(ValueError, match="names a variable"):
        iam.submit_manifest(
            "feeds",
            "acme",
            document(statement("Allow", ["*"], ["abi:bus:topic/x.${principal.id}"])),
        )
    with use_call_context(module):
        iam.submit_manifest(
            "feeds",
            "acme",
            document(statement("Allow", ["*"], ["abi:bus:topic/${module.id}.events"])),
        )
    with as_user(approver) as session:
        assert session.approve_manifest(account.id).status == "approved"
    with as_service_account("engine"):
        topics = iam.broker_grants(account.id).bus_topics
    assert len(topics) == 1 and topics[0].endswith(".events"), topics
    assert "${" not in topics[0]


def run_built_in_roles_keep_working(iam: IAMService, as_user: AsUser) -> None:
    t = team(iam)
    with as_service_account("engine"):
        extra = iam.ensure_user("https://idp.example", "extra")
    with as_user(t.admin) as session:
        session.attach_policy(roles.MEMBER, extra.id, WS1)
        session.attach_policy(roles.VIEWER, t.colleague.id, WS1)
        session.attach_policy(roles.ADMIN, t.colleague.id, WS1)
    with as_user(t.owner) as session:
        session.attach_policy(roles.OWNER, extra.id, WS1)
    with as_user(t.org_admin) as session:
        # Through the role below the org, in each workspace of the org.
        session.attach_policy(roles.ADMIN, extra.id, WS2)
        session.attach_policy(roles.MEMBER, t.member.id, WS2)
        session.attach_policy(roles.MEMBER, extra.id, ORG_SCOPE)


def run_grantable(iam: IAMService, as_user: AsUser) -> None:
    t = team(iam)
    lister = custom(
        iam,
        "lister",
        statement("Allow", ["iam:ListPolicies"], anywhere("iam:policy/*")),
        scope=None,
    )
    with as_user(t.root) as session:
        found = _actions(session.grantable(WS1))
        assert found[QUERY] == ("${scope}/*",)
        assert found["iam:AttachPolicy"] == ("${scope}/*",)
    with as_user(t.admin) as session:
        found = _actions(session.grantable(WS1))
        assert found[INSERT] == ("${scope}/triple_store:graph/*",)
        assert "iam:CreatePolicy" in found
        assert all(
            r.startswith("${scope}/iam:attachment/builtin.")
            or r == "${scope}/iam:attachment/pol_*/*"
            for r in found["iam:AttachPolicy"]
        )
        assert (
            "${scope}/iam:attachment/builtin.owner/*" not in found["iam:AttachPolicy"]
        )
        assert _actions(session.grantable(WS2)).get(INSERT) is None
    with as_user(lister) as session:
        # Written for every container: at ws-1 and in what ws-1 holds.
        assert _actions(session.grantable(WS1)) == {
            "iam:ListPolicies": ("${scope}/iam:policy/*", "${scope}/*/iam:policy/*")
        }


def run_effective_actions(iam: IAMService, as_user: AsUser) -> None:
    """What a principal may do at a container is what ``explain`` says of every
    action there: roles, a custom policy, a group, a Deny."""
    t = team(iam)
    with as_service_account("engine"):
        readers = iam.create_group("readers")
        iam.attach_policy(iam.create_policy("reads", reader()).id, readers.id, WS1)
        in_group = iam.ensure_user("https://idp.example", "in-group")
        iam.add_group_member(readers.id, in_group.id)
        barred = iam.ensure_user("https://idp.example", "barred")
        iam.attach_policy(roles.ADMIN, barred.id, WS1)
        iam.attach_policy(
            iam.create_policy(
                "no-secrets",
                document(
                    statement(
                        "Deny",
                        ["triple_store:DropGraph"],
                        ["${scope}/triple_store:graph/*"],
                    ),
                    statement("Deny", [INSERT], ["${scope}/triple_store:graph/closed"]),
                ),
            ).id,
            barred.id,
            WS1,
        )
    people = [*vars(t).values(), in_group, barred]
    resources = _samples(iam, WS1)
    for person in people:
        with as_service_account("engine"):
            found = iam.effective_actions(WS1, principal_id=person.id)
            told = {(a, r) for a, r in resources if _holds(found, WS1, a, r)}
            explained = {
                (a, r)
                for a, r in resources
                if iam.explain(a, r, principal_id=person.id).allowed
            }
        assert told == explained, person.subject
        with as_user(person) as session:
            # One's own, by either way to ask.
            assert session.effective_actions(WS1) == found
            assert session.effective_actions(WS1, principal_id=person.id) == found
    with as_user(barred) as session:
        found = session.effective_actions(WS1)
        assert "triple_store:DropGraph" not in _actions(found)
        assert _holds(found, WS1, INSERT, f"{WS1}/triple_store:graph/open")
        assert not _holds(found, WS1, INSERT, f"{WS1}/triple_store:graph/closed")
    # About someone else, the admins of the scope only; to anyone else nobody is there.
    with as_user(t.admin) as session:
        assert _actions(session.effective_actions(WS1, principal_id=t.member.id))
        with pytest.raises(IAMNotFoundError):
            session.effective_actions(WS2, principal_id=t.member.id)
    with as_user(t.member) as session, pytest.raises(IAMNotFoundError):
        session.effective_actions(WS1, principal_id=t.admin.id)


def run_effective_actions_say_where_they_come_from(
    iam: IAMService, as_user: AsUser
) -> None:
    """With ``origins``: the policies that each allow an action there by themselves, and
    the group each was reached through, as ``explain`` names them; and whether the action
    is allowed on everything there or on some things only."""
    t = team(iam)
    with as_service_account("engine"):
        readers = iam.create_group("readers")
        reads = iam.create_policy("reads", reader())
        iam.attach_policy(reads.id, readers.id, WS1)
        iam.add_group_member(readers.id, t.member.id)
        # Elsewhere: it gives nothing at ws-1.
        elsewhere = iam.create_policy("elsewhere", reader())
        iam.attach_policy(elsewhere.id, t.member.id, WS2)
    one_graph = custom(
        iam,
        "one-graph",
        statement("Allow", [INSERT], ["${scope}/triple_store:graph/open"]),
    )
    # The same rights through another policy: never answered with the first one's.
    twin = custom(
        iam,
        "twin",
        statement("Allow", [INSERT], ["${scope}/triple_store:graph/open"]),
    )
    barred = custom(
        iam,
        "barred",
        statement("Allow", [INSERT], [GRAPHS]),
        statement("Deny", [INSERT], ["${scope}/triple_store:graph/closed"]),
    )
    # What is in the workspace, not the workspace itself.
    inside = custom(
        iam,
        "inside",
        statement("Allow", ["nexus:GetWorkspace"], [f"{WS1}/*"]),
        scope=None,
    )
    # No container sits in a workspace, and what sits at the platform alone does not.
    resources = [
        (action, resource)
        for action, resource in _samples(iam, WS1)
        if "/nexus:workspace/open" not in resource.removeprefix(WS1)
        and "/nexus:workspace/closed" not in resource.removeprefix(WS1)
        and "/nexus:organization/" not in resource.removeprefix(WS1)
        and "/email:sender/" not in resource
    ]
    for person in (*vars(t).values(), one_graph, barred):
        with as_service_account("engine"):
            plain = iam.effective_actions(WS1, principal_id=person.id)
            found = iam.effective_actions(WS1, principal_id=person.id, origins=True)
            told = {a.action: a for c in found for a in c.actions}
            assert _actions(found) == _actions(plain)
            for action, resource in resources:
                explained = iam.explain(action, resource, principal_id=person.id)
                if explained.allowed:
                    by = explained.statement
                    assert by is not None and by.policy_id is not None
                    decided = ActionOrigin(by.policy_id, by.via_group)
                    assert decided in told[action].origins, (person.subject, action)
                elif action in told and not _sealed(iam, action, resource):
                    assert told[action].everywhere is False, (person.subject, action)
        assert all(
            a.everywhere is None and a.origins == () for c in plain for a in c.actions
        )
        with as_user(person) as session:
            assert session.effective_actions(WS1, origins=True) == found

    def of(person: PrincipalRecord) -> dict[str, GrantableAction]:
        with as_user(person) as session:
            catalogs = session.effective_actions(WS1, origins=True)
        return {a.action: a for c in catalogs for a in c.actions}

    member = of(t.member)
    assert set(member[QUERY].origins) == {
        ActionOrigin(roles.MEMBER),
        ActionOrigin(reads.id, readers.id),
    }
    assert member[INSERT].origins == (ActionOrigin(roles.MEMBER),)
    assert member[QUERY].everywhere and member[INSERT].everywhere
    # The container itself is all there is of it.
    assert member["nexus:GetWorkspace"].everywhere
    assert of(one_graph)[INSERT].everywhere is False
    assert of(one_graph)[INSERT].resources == of(twin)[INSERT].resources
    assert of(one_graph)[INSERT].origins != of(twin)[INSERT].origins
    assert of(inside)["nexus:GetWorkspace"].everywhere is False
    assert of(barred)[INSERT].everywhere is False
    assert of(barred)[QUERY].everywhere
    assert of(t.root)[QUERY].everywhere


def _sealed(iam: IAMService, action: str, resource: str) -> bool:
    return any(
        matches(seal.pattern, resource) and seal.closes(action) for seal in iam.seals()
    )


def _samples(iam: IAMService, scope: str) -> list[tuple[str, str]]:
    """Every action of the catalogs, on a resource of each of its types in ``scope``."""
    return [
        (
            catalog.qualified(action.name),
            f"{scope}/{catalog.service}:{type_name}/{name}",
        )
        for catalog in iam.catalogs.all()
        for action in catalog.actions
        for type_name in action.resource_types
        for name in ("open", "closed")
    ]


def _holds(catalogs, scope: str, action: str, resource: str) -> bool:
    def among(patterns) -> bool:
        return any(matches(p.replace("${scope}", scope), resource) for p in patterns)

    return any(
        a.action == action and among(a.resources) and not among(a.excluded)
        for c in catalogs
        for a in c.actions
    )


def _actions(catalogs) -> dict[str, tuple[str, ...]]:
    return {a.action: a.resources for c in catalogs for a in c.actions}


SCENARIOS = (
    run_narrower_admin_writes_wider_policy,
    run_admin_cannot_make_itself_owner,
    run_owner_grants_a_feature_it_lacks,
    run_narrowed_key_grants_no_write,
    run_group_member_exceeds_adder,
    run_group_feature_policy_is_checked,
    run_invitation_to_a_role_the_inviter_lacks,
    run_idp_binding,
    run_delegated_approver,
    run_bus_wildcards_are_checked,
    run_bus_topics_are_compared_as_the_broker_grants_them,
    run_a_topic_names_only_module_variables,
    run_built_in_roles_keep_working,
    run_grantable,
    run_effective_actions,
    run_effective_actions_say_where_they_come_from,
)
