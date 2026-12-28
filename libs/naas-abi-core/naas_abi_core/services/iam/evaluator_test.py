"""The evaluation rules, through ``IAMService`` and the policy authorizer."""

from __future__ import annotations

import pytest

from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.iam.adapters.secondary.authorizer__allow_all import (
    AllowAllAuthorizer,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.IAMService import (
    LEGACY_NEXUS_ISSUER,
    IAMService,
    group_resource,
    policy_resource,
)
from naas_abi_core.services.iam.names import PLATFORM, anywhere, container_name
from naas_abi_core.services.iam.tests.iam_harness import (
    below,
    document,
    graph,
    org,
    statement,
    workspace,
)
from naas_abi_core.services.triple_store.iam_catalog import OWN_USER_GRAPH

QUERY = "triple_store:Query"
INSERT = "triple_store:Insert"


class GraphNotFound(LookupError):
    pass


# -- deny by default --------------------------------------------------------------


def test_nothing_is_allowed_without_a_matching_allow(h):
    bob = h.user()
    assert not h.allowed(QUERY, graph("sales"), bob)
    with use_call_context(ANONYMOUS):
        decision = h.iam.authorize(QUERY, graph("sales"))
    assert (decision.allowed, decision.visible, decision.reason) == (
        False,
        False,
        "implicit_deny",
    )


def test_a_known_service_account_without_policies_is_denied(h):
    ci = h.service_account("ci/nightly")
    assert not h.allowed(QUERY, graph("sales"), ci)
    # Its name, as Stage 1 tokens name it, resolves to the same record.
    assert not h.allowed(QUERY, graph("sales"), actor="ci/nightly")


def test_an_allow_on_another_action_or_resource_allows_nothing_else(h):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY], [graph("sales")]))
    assert h.allowed(QUERY, graph("sales"), bob)
    assert not h.allowed(INSERT, graph("sales"), bob)
    assert not h.allowed(QUERY, graph("hr"), bob)


# -- an explicit Deny wins -------------------------------------------------------------


def test_an_explicit_deny_beats_any_allow(h):
    bob = h.user()
    h.grant(
        bob.id,
        statement("Allow", ["triple_store:*"], ["*"]),
        statement("Deny", [QUERY], [graph("secret")], sid="NoSecrets"),
    )
    assert h.allowed(QUERY, graph("sales"), bob)
    with h.as_(bob):
        decision = h.iam.authorize(QUERY, graph("secret"))
    assert (decision.allowed, decision.reason) == (False, "explicit_deny")


def test_a_deny_through_a_group_beats_a_direct_allow(h):
    bob = h.user()
    sales = h.group("sales")
    h.admin("add_group_member", sales.id, bob.id)
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    h.grant(sales.id, statement("Deny", [QUERY], [graph("hr")]))
    assert h.allowed(QUERY, graph("sales"), bob)
    assert not h.allowed(QUERY, graph("hr"), bob)


def test_platform_admin_is_an_attached_policy_and_a_deny_still_wins(h):
    root = h.user("root")
    assert not h.allowed(QUERY, graph("x"), root)
    h.attach("builtin.platform_admin", root.id)
    assert h.allowed(QUERY, graph("x"), root)
    h.grant(root.id, statement("Deny", [QUERY], [graph("x")]))
    assert not h.allowed(QUERY, graph("x"), root)


# -- wildcards -----------------------------------------------------------------------------


def test_action_wildcards(h):
    bob = h.user()
    h.grant(
        bob.id,
        statement("Allow", ["triple_store:Query*", "triple_store:?nsert"], ["*"]),
    )
    assert h.allowed("triple_store:Query", graph("a"), bob)
    assert h.allowed("triple_store:QueryStream", graph("a"), bob)
    assert h.allowed(INSERT, graph("a"), bob)
    assert not h.allowed("triple_store:ListGraphs", graph("a"), bob)
    # Matching is case-sensitive.
    assert not h.allowed("triple_store:query", graph("a"), bob)


def test_resource_wildcards_cross_segments_and_question_marks_match_one_char(h):
    bob = h.user()
    h.grant(
        bob.id,
        statement("Allow", [QUERY], [org("org-1") + "/*"]),
        statement(
            "Allow",
            [INSERT],
            [org("org-2") + "/nexus:workspace/ws-?/triple_store:graph/*"],
        ),
    )
    assert h.allowed(QUERY, graph("a", "org-1", "ws-9"), bob)
    assert h.allowed(QUERY, graph("a", "org-1", "-"), bob)
    # "<org-1>/*" stops at the id: org-10 is another org.
    assert not h.allowed(QUERY, graph("a", "org-10", "ws-1"), bob)
    assert h.allowed(INSERT, graph("a", "org-2", "ws-1"), bob)
    assert not h.allowed(INSERT, graph("a", "org-2", "ws-12"), bob)


def test_encoded_ids_never_read_as_wildcards(h):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY], [graph("http%3A%2F%2Fx%2Fsales-*")]))
    assert h.allowed(QUERY, graph("http%3A%2F%2Fx%2Fsales-q3"), bob)
    assert not h.allowed(QUERY, graph("http%3A%2F%2Fx%2Fhr"), bob)
    # A literal "*" in an id is %2A: the pattern's * still means "anything".
    assert h.allowed(QUERY, graph("http%3A%2F%2Fx%2Fsales-%2A"), bob)


# -- groups and IdP groups ---------------------------------------------------------------------


def test_static_group_attachments_reach_members(h):
    bob, alice = h.user("bob"), h.user("alice")
    sales = h.group("sales")
    h.admin("add_group_member", sales.id, bob.id)
    h.grant(sales.id, statement("Allow", [QUERY], [graph("sales")]))
    assert h.allowed(QUERY, graph("sales"), bob)
    assert not h.allowed(QUERY, graph("sales"), alice)
    h.admin("remove_group_member", sales.id, bob.id)
    assert not h.allowed(QUERY, graph("sales"), bob)


def test_idp_groups_reach_the_user_through_the_token(h):
    """An IdP group claim maps to a group; the token's grp carries it."""
    bob = h.user()
    readers = h.group("graph-readers")
    writers = h.group("graph-writers")
    h.admin("map_idp_group", "acme", "Readers", readers.id)
    h.admin("map_idp_group", "acme", "Writers", writers.id)
    h.grant(readers.id, statement("Allow", [QUERY], [graph("a")]))
    h.grant(writers.id, statement("Allow", [INSERT], [graph("b")]))
    groups = frozenset(h.iam.resolve_idp_groups("acme", ["Readers", "Writers"]))
    assert groups == {readers.id, writers.id}
    assert h.allowed(QUERY, graph("a"), bob, groups=groups)
    assert h.allowed(INSERT, graph("b"), bob, groups=groups)
    assert not h.allowed(INSERT, graph("a"), bob, groups=groups)
    assert not h.allowed(QUERY, graph("a"), bob)


def test_a_service_account_can_read_one_graph_and_write_another(h):
    etl = h.service_account("ci/etl")
    h.grant(
        etl.id,
        statement("Allow", [QUERY], [graph("a")]),
        statement("Allow", [INSERT], [graph("b")]),
    )
    assert h.allowed(QUERY, graph("a"), etl)
    assert h.allowed(INSERT, graph("b"), etl)
    assert not h.allowed(INSERT, graph("a"), etl)
    assert not h.allowed(QUERY, graph("b"), etl)


def test_a_suspended_or_deleted_group_grants_nothing(h):
    bob = h.user()
    sales = h.group()
    h.admin("add_group_member", sales.id, bob.id)
    h.grant(sales.id, statement("Allow", [QUERY], ["*"]))
    assert h.allowed(QUERY, graph("a"), bob, groups=frozenset({sales.id}))
    h.admin("delete_group", sales.id)
    assert not h.allowed(QUERY, graph("a"), bob)
    assert not h.allowed(QUERY, graph("a"), bob, groups=frozenset({sales.id}))


# -- suspension -----------------------------------------------------------------------------------


def test_suspension_denies_everything_at_once_and_resume_restores(h):
    bob = h.user()
    h.attach("builtin.platform_admin", bob.id)
    assert h.allowed(QUERY, graph("a"), bob)
    h.admin("suspend_principal", bob.id)
    with h.as_(bob):
        decision = h.iam.authorize(QUERY, graph("a"))
    assert (decision.allowed, decision.visible, decision.reason) == (
        False,
        False,
        "suspended",
    )
    h.admin("resume_principal", bob.id)
    assert h.allowed(QUERY, graph("a"), bob)


def test_a_suspended_user_is_denied_even_through_a_broad_actor(h):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    assert h.allowed(QUERY, graph("a"), actor="api", on_behalf_of=bob)
    h.admin("suspend_principal", bob.id)
    assert not h.allowed(QUERY, graph("a"), actor="api", on_behalf_of=bob)


def test_a_suspended_user_gets_no_prefix_hints_through_a_broad_actor(h):
    """Lists push the hints down: a suspended user must list nothing at once."""
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY], [graph("g")]))
    with h.as_(actor="api", on_behalf_of=bob):
        assert h.iam.filter(QUERY, ()).prefix_hints
    h.admin("suspend_principal", bob.id)
    with h.as_(actor="api", on_behalf_of=bob):
        assert h.iam.filter(QUERY, ()).prefix_hints == []


# -- on behalf of: both must be allowed -----------------------------------------------------------


def test_on_behalf_of_is_an_intersection(h):
    bob = h.user()
    agent = h.service_account("module/acme/agent")
    h.grant(bob.id, statement("Allow", [QUERY], [graph("g")]))
    h.grant(agent.id, statement("Allow", [QUERY, INSERT], [graph("g")]))
    assert h.allowed(QUERY, graph("g"), agent, on_behalf_of=bob)
    # The agent may write G, the user may only read it.
    assert not h.allowed(INSERT, graph("g"), agent, on_behalf_of=bob)
    # The broad api actor is bounded by the user too.
    assert not h.allowed(INSERT, graph("g"), actor="api", on_behalf_of=bob)


def test_user_variable_lets_an_actor_policy_name_the_user_it_serves(h):
    bob, alice = h.user("bob"), h.user("alice")
    agent = h.service_account("module/acme/notes")
    h.grant(
        agent.id,
        statement(
            "Allow", ["activity_log:Query"], ["abi:activity_log:actor/${user.id}"]
        ),
    )
    actor = f"abi:activity_log:actor/{bob.id}"
    # builtin.self lets bob read his own activity; the agent's policy names him.
    assert h.allowed("activity_log:Query", actor, agent, on_behalf_of=bob)
    assert not h.allowed(
        "activity_log:Query",
        f"abi:activity_log:actor/{alice.id}",
        agent,
        on_behalf_of=bob,
    )
    # Without a user ${user.id} is unresolved and the statement matches nothing.
    assert not h.allowed("activity_log:Query", actor, agent)


def test_principal_variable_resolves_to_the_member_not_the_group(h):
    bob, alice = h.user("bob"), h.user("alice")
    team = h.group("team")
    for member in (bob, alice):
        h.admin("add_group_member", team.id, member.id)
    h.grant(
        team.id,
        statement(
            "Allow",
            ["activity_log:ReadNote"],
            [workspace() + "/activity_log:note/${principal.id}/*"],
        ),
    )
    note = workspace() + "/activity_log:note/{}/n1"
    assert h.allowed("activity_log:ReadNote", note.format(bob.id), bob)
    assert not h.allowed("activity_log:ReadNote", note.format(alice.id), bob)
    assert not h.allowed("activity_log:ReadNote", note.format(team.id), bob)


# -- token narrowing ---------------------------------------------------------------------------------


def test_a_narrowed_token_only_narrows(h):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY, INSERT], ["*"]))
    narrowing = (
        {"effect": "Allow", "actions": [QUERY], "resources": [graph("a")]},
        # A Deny in a token is refused at issue; here it simply matches nothing.
        {"effect": "Deny", "actions": [QUERY], "resources": [graph("a")]},
    )
    assert h.allowed(QUERY, graph("a"), bob, scope=narrowing)
    assert not h.allowed(QUERY, graph("b"), bob, scope=narrowing)
    assert not h.allowed(INSERT, graph("a"), bob, scope=narrowing)
    # Narrowing never adds: the token cannot reach what the user cannot.
    widening = ({"effect": "Allow", "actions": ["*"], "resources": ["*"]},)
    assert not h.allowed("triple_store:DropGraph", graph("a"), bob, scope=widening)


# -- sealed resources ---------------------------------------------------------------------------------


def test_sealed_resources_open_to_their_owner_only(h):
    root = h.user("root")
    h.attach("builtin.platform_admin", root.id)
    signing_key = "abi:secret:secret/iam%2Fsigning-keys%2Fk1"
    idp_doc = "abi:document:document/idp/users/u1"
    with h.as_(root):
        decision = h.iam.authorize("secret:Get", signing_key)
    assert (decision.allowed, decision.reason) == (False, "sealed")
    assert not h.allowed("document:Get", idp_doc, actor="api")
    assert not h.allowed("document:Get", idp_doc, actor="engine")
    assert h.allowed("document:Get", idp_doc, actor="idp")
    assert h.allowed("secret:Get", signing_key, actor="engine")
    # OBO never unlocks a seal: the owner must be the actor.
    assert not h.allowed("secret:Get", signing_key, actor="api", on_behalf_of=root)


# -- lists ----------------------------------------------------------------------------------------------


def test_filter_returns_the_allowed_subset_in_order_and_drops_denied_items(h):
    bob = h.user()
    h.grant(
        bob.id,
        statement(
            "Allow",
            ["triple_store:ListGraphs"],
            [workspace() + "/triple_store:graph/*"],
        ),
        statement("Deny", ["triple_store:ListGraphs"], [graph("secret")]),
    )
    items = [graph("b"), graph("secret"), graph("a", workspace="ws-2"), graph("a")]
    with h.as_(bob):
        result = h.iam.filter("triple_store:ListGraphs", items)
    assert result.allowed == [graph("b"), graph("a")]
    assert result.prefix_hints == [
        workspace() + "/triple_store:graph/",
        _own_graph(bob),
    ]


def _own_graph(person) -> str:
    """The graph about a person, which everyone may read of themselves."""
    return OWN_USER_GRAPH.replace("${principal.id}", person.id)


def test_filter_hints(h):
    bob = h.user()
    with h.as_(bob):
        assert h.iam.filter(QUERY, [graph("a")]).prefix_hints == [_own_graph(bob)]
    h.grant(
        bob.id,
        statement(
            "Allow", [QUERY], [graph("sales-*"), graph("sales-q3-*"), graph("hr")]
        ),
    )
    with h.as_(bob):
        assert h.iam.filter(QUERY, []).prefix_hints == [
            graph("hr"),
            graph("sales-"),
            _own_graph(bob),
        ]
    # On behalf of a user, the user's bounded hints win over api's "anything".
    with h.as_(actor="api", on_behalf_of=bob):
        assert h.iam.filter(QUERY, []).prefix_hints == [
            graph("hr"),
            graph("sales-"),
            _own_graph(bob),
        ]
    with h.as_(actor="api"):
        assert h.iam.filter(QUERY, []).prefix_hints == [""]


# -- not found or permission denied ---------------------------------------------------------------------


def test_visible_resources_are_denied_and_invisible_ones_not_found(h):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY], [graph("a")]))
    with h.as_(bob):
        decision = h.iam.authorize(INSERT, graph("a"))
        assert (decision.allowed, decision.visible) == (False, True)
        with pytest.raises(PermissionDeniedError) as denied:
            h.iam.require(INSERT, graph("a"), not_found=GraphNotFound)
        assert denied.value.action == INSERT and denied.value.resource == graph("a")
        assert isinstance(denied.value, PermissionError)
        # No access at all: the service's own not-found, as if it did not exist.
        with pytest.raises(GraphNotFound):
            h.iam.require(INSERT, graph("b"), not_found=GraphNotFound)
        with pytest.raises(ResourceNotFoundError):
            h.iam.require(QUERY, graph("b"))
        h.iam.require(QUERY, graph("a"))


def test_a_create_on_a_name_the_caller_can_see_is_denied_otherwise_not_found(h):
    bob = h.user()
    h.grant(bob.id, statement("Allow", ["triple_store:ListGraphs"], [graph("*")]))
    with h.as_(bob), pytest.raises(PermissionDeniedError):
        h.iam.require("triple_store:CreateGraph", graph("new"))
    carol = h.user("carol")
    with h.as_(carol), pytest.raises(GraphNotFound):
        h.iam.require("triple_store:CreateGraph", graph("new"), not_found=GraphNotFound)


# -- explain ------------------------------------------------------------------------------------------------


def test_explain_finds_a_nexus_user_by_the_id_nexus_names_them(h):
    """A module asking about the user of a request it serves has Nexus's id for
    them (a session's user, ``user-...``), as a call made for that user names them:
    explain finds them as that call is decided. One IAM does not know is not found."""
    with as_service_account("engine"):
        bob = h.iam.ensure_user(LEGACY_NEXUS_ISSUER, "user-0123456789ab")
    h.grant(bob.id, statement("Allow", [QUERY], [graph("a")]))
    module = h.service_account("module/bob/reader")
    h.grant(module.id, statement("Allow", ["iam:Explain"], ["abi:iam:principal/*"]))

    with h.as_(module):
        by_nexus_id = h.iam.explain(QUERY, graph("a"), principal_id="user-0123456789ab")
        by_iam_id = h.iam.explain(QUERY, graph("a"), principal_id=bob.id)
        with pytest.raises(IAMNotFoundError):
            h.iam.explain(QUERY, graph("a"), principal_id="user-unknown000")

    assert by_nexus_id.allowed and by_iam_id.allowed
    assert by_nexus_id.statement == by_iam_id.statement


def test_explain_names_the_deciding_statement(h):
    bob = h.user()
    sales = h.group()
    h.admin("add_group_member", sales.id, bob.id)
    allow = h.grant(bob.id, statement("Allow", [QUERY], ["*"], sid="ReadAll"))
    deny = h.grant(sales.id, statement("Deny", [QUERY], [graph("hr")], sid="NoHr"))

    with h.as_(actor="engine"):
        allowed = h.iam.explain(QUERY, graph("a"), principal_id=bob.id)
        denied = h.iam.explain(QUERY, graph("hr"), principal_id=bob.id)
        nothing = h.iam.explain(INSERT, graph("a"), principal_id=bob.id)

    assert (allowed.allowed, allowed.reason) == (True, "allow")
    assert allowed.statement is not None
    assert (allowed.statement.policy_id, allowed.statement.sid) == (allow.id, "ReadAll")
    assert allowed.statement.statement_index == 0
    assert allowed.statement.side == "actor" and allowed.statement.attachment_id

    assert (denied.allowed, denied.reason) == (False, "explicit_deny")
    assert denied.statement is not None
    assert (denied.statement.policy_id, denied.statement.sid) == (deny.id, "NoHr")
    assert denied.statement.via_group == sales.id

    assert (nothing.allowed, nothing.reason, nothing.statement) == (
        False,
        "implicit_deny",
        None,
    )


def test_explain_shows_whose_side_decided_on_behalf_of_a_user(h):
    bob = h.user()
    h.grant(bob.id, statement("Deny", [INSERT], ["*"], sid="ReadOnly"))
    h.attach("builtin.platform_admin", bob.id)
    from naas_abi_core.engine.call_context import CallContext, Principal

    ctx = CallContext(
        principal=Principal(id="api", kind="service_account", name="api"),
        on_behalf_of=Principal(id=bob.id, kind="user"),
    )
    explanation = h.iam.authorizer.explain(ctx, INSERT, graph("a"))
    assert explanation.reason == "explicit_deny"
    assert explanation.statement is not None
    assert (explanation.statement.side, explanation.statement.sid) == (
        "user",
        "ReadOnly",
    )


def test_explain_needs_iam_explain_on_the_principal(h):
    bob, carol = h.user("bob"), h.user("carol")
    with h.as_(carol), pytest.raises(IAMNotFoundError):
        h.iam.explain(QUERY, graph("a"), principal_id=bob.id)
    # Carol sees her own principal (builtin.self), so she is denied, not "not found".
    with h.as_(carol), pytest.raises(PermissionDeniedError):
        h.iam.explain(QUERY, graph("a"))
    h.grant(carol.id, statement("Allow", ["iam:Explain"], ["abi:iam:principal/*"]))
    with h.as_(carol):
        assert h.iam.explain(QUERY, graph("a"), principal_id=bob.id).allowed is False


# -- built-in roles ----------------------------------------------------------------------------------------------


def test_viewer_on_a_workspace_reads_it_and_nothing_else(h):
    bob = h.user()
    h.attach("builtin.viewer", bob.id, workspace("ws-1"))
    assert h.allowed(QUERY, graph("a"), bob)
    assert h.allowed("triple_store:ListGraphs", graph("a"), bob)
    assert not h.allowed(INSERT, graph("a"), bob)
    assert not h.allowed(QUERY, graph("a", workspace="ws-2"), bob)
    # Platform types come from the companion policy, not from the scope.
    with h.as_(bob):
        explanation = h.iam.authorizer.explain(
            h.context(bob), "triple_store:QueryView", "abi:triple_store:view/v"
        )
    assert explanation.allowed
    assert explanation.statement is not None
    assert explanation.statement.policy_id == "builtin.platform.viewer"


def test_roles_are_cumulative(h):
    bob = h.user()
    h.attach("builtin.member", bob.id, workspace("ws-1"))
    assert h.allowed(QUERY, graph("a"), bob)
    assert h.allowed(INSERT, graph("a"), bob)
    assert not h.allowed("triple_store:DropGraph", graph("a"), bob)
    h.attach("builtin.admin", bob.id, workspace("ws-2"))
    assert h.allowed("triple_store:DropGraph", graph("a", workspace="ws-2"), bob)


def test_org_wide_and_org_level_scopes(h):
    bob, carol = h.user("bob"), h.user("carol")
    h.attach("builtin.viewer", bob.id, below("org-1"))
    assert h.allowed(QUERY, graph("a", workspace="ws-7"), bob)
    assert h.allowed(QUERY, graph("a", workspace="-"), bob)
    assert not h.allowed(QUERY, graph("a", org="org-2"), bob)
    h.attach("builtin.viewer", carol.id, org("org-1"))
    assert h.allowed(QUERY, graph("a", workspace="-"), carol)
    assert not h.allowed(QUERY, graph("a"), carol)


def test_only_owners_grant_or_remove_owners(h):
    admin, owner, bob = h.user("admin"), h.user("owner"), h.user("bob")
    scope = workspace("ws-1")
    h.attach("builtin.admin", admin.id, scope)
    h.attach("builtin.owner", owner.id, scope)
    with h.as_(admin):
        h.iam.attach_policy("builtin.member", bob.id, scope)
        with pytest.raises(PermissionDeniedError):
            h.iam.attach_policy("builtin.owner", bob.id, scope)
        with pytest.raises(PermissionDeniedError):
            h.iam.detach_policy("builtin.owner", owner.id, scope)
        # Admins cannot reach another workspace's roles at all.
        with pytest.raises(IAMNotFoundError):
            h.iam.attach_policy("builtin.member", bob.id, workspace("ws-2"))
    with h.as_(owner):
        h.iam.attach_policy("builtin.owner", bob.id, scope)
        assert h.iam.detach_policy("builtin.owner", bob.id, scope) is True


def test_workspace_roles_keep_the_platform_companion_in_step(h):
    bob = h.user()

    def companions():
        return {
            a.policy_id
            for a in h.iam.store.list_attachments(principal_id=bob.id)
            if a.policy_id.startswith("builtin.platform.")
        }

    h.attach("builtin.viewer", bob.id, org("org-1"))
    assert companions() == set()
    h.attach("builtin.viewer", bob.id, workspace("ws-1"))
    assert companions() == {"builtin.platform.viewer"}
    assert h.allowed("triple_store:QueryView", "abi:triple_store:view/v", bob)
    h.attach("builtin.member", bob.id, workspace("ws-2"))
    assert companions() == {"builtin.platform.member"}
    h.admin("detach_policy", "builtin.member", bob.id, workspace("ws-2"))
    assert companions() == {"builtin.platform.viewer"}
    h.admin("detach_policy", "builtin.viewer", bob.id, workspace("ws-1"))
    assert companions() == set()


def test_a_role_at_an_organisation_stays_at_its_level_and_below_it_reaches_all(h):
    """A role at a container reaches the container and what sits directly in it;
    attached below it, every container under it too."""
    level, wide = h.user("level"), h.user("wide")
    h.attach("builtin.admin", level.id, org("org-1"))
    h.attach("builtin.admin", wide.id, below("org-1"))
    for admin in (level, wide):
        assert h.allowed("nexus:UpdateOrganization", org("org-1"), admin)
        assert h.allowed(QUERY, graph("a", workspace="-"), admin)
        # It makes workspaces in the organisation, not organisations in it.
        assert h.allowed("nexus:CreateWorkspace", workspace("ws-3"), admin)
        assert not h.allowed("nexus:UpdateOrganization", org("org-2"), admin)
        assert not h.allowed(QUERY, graph("a", org="org-2"), admin)
    # The organisation's own level reaches no workspace.
    assert not h.allowed(GET_WORKSPACE, workspace("ws-1"), level)
    assert not h.allowed("nexus:UpdateWorkspace", workspace("ws-1"), level)
    assert not h.allowed(QUERY, graph("a"), level)
    # Below it, each workspace as if the role were attached there.
    assert h.allowed(GET_WORKSPACE, workspace("ws-1"), wide)
    assert h.allowed("nexus:UpdateWorkspace", workspace("ws-1"), wide)
    assert h.allowed("triple_store:DropGraph", graph("a"), wide)
    # Owner-only actions stay the owner's, wherever the admin is attached.
    assert not h.allowed("nexus:DeleteWorkspace", workspace("ws-1"), wide)
    assert not h.allowed("nexus:DeleteOrganization", org("org-1"), level)


def test_the_companions_follow_roles_below_a_container_or_at_one_that_says_so(h):
    h.iam._register_catalog(CRM)
    bob = h.user()

    def companions():
        return {
            a.policy_id
            for a in h.iam.store.list_attachments(principal_id=bob.id)
            if a.policy_id.startswith("builtin.platform.")
        }

    # A container whose type does not bring them: neither the organisation nor
    # a module's project.
    project = container_name("crm", "project", "p-9", parent=workspace("ws-1"))
    h.attach("builtin.member", bob.id, project)
    h.attach("builtin.member", bob.id, org("org-1"))
    assert companions() == set()
    assert not h.allowed("triple_store:QueryView", "abi:triple_store:view/v", bob)
    # Below a container they come, whatever its type.
    h.attach("builtin.viewer", bob.id, below("org-1"))
    assert companions() == {"builtin.platform.viewer"}
    h.attach("builtin.member", bob.id, project + "/*")
    assert companions() == {"builtin.platform.member"}
    h.admin("detach_policy", "builtin.member", bob.id, project + "/*")
    h.admin("detach_policy", "builtin.viewer", bob.id, below("org-1"))
    assert companions() == set()
    # At a workspace, whose type says so.
    h.attach("builtin.member", bob.id, workspace("ws-1"))
    assert companions() == {"builtin.platform.member"}
    assert h.allowed("triple_store:QueryView", "abi:triple_store:view/v", bob)


IDP_ADMIN_APP = "abi:discovery:app/idp/idp/admin"
OTHER_APP = "abi:discovery:app/sales/crm/web"


@pytest.fixture
def platform(iam):
    """The kernel services' catalogs, which the platform policies are built from."""
    from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs

    for catalog in kernel_catalogs():
        iam._register_catalog(catalog)
    return iam


@pytest.mark.parametrize("role", ["builtin.viewer", "builtin.member"])
def test_a_workspace_role_never_opens_the_idp_admin_app(h, platform, role):
    """Whoever a workspace admin gives a role to (a module's service account
    included) reaches the platform's apps, never the IdP's admin one: it edits
    who a ``sub`` is, and so who becomes the platform admin."""
    account = h.service_account("module/sales/crm")
    human = h.user()
    for principal in (account, human):
        h.attach(role, principal.id, workspace("ws-1"))
        assert h.allowed("discovery:OpenApp", OTHER_APP, principal)
        assert not h.allowed("discovery:OpenApp", IDP_ADMIN_APP, principal)


def test_a_module_account_never_opens_the_idp_admin_app_on_its_own(h, platform):
    for module in ("sales/crm", "evil/idp"):
        account = h.service_account(f"module/{module}")
        assert not h.allowed("discovery:OpenApp", IDP_ADMIN_APP, account)
        assert not h.allowed(
            "discovery:OpenApp", "abi:discovery:app/evil/idp/admin", account
        )


def test_the_engine_still_opens_the_idp_admin_app(h, platform):
    assert h.allowed("discovery:OpenApp", IDP_ADMIN_APP, actor="engine")


def test_every_user_holds_self(h):
    bob = h.user()
    assert h.allowed("iam:GetPrincipal", f"abi:iam:principal/{bob.id}", bob)
    assert h.allowed("activity_log:Query", f"abi:activity_log:actor/{bob.id}", bob)
    assert not h.allowed("iam:GetPrincipal", "abi:iam:principal/usr_other", bob)
    ci = h.service_account("ci/x")
    assert not h.allowed("iam:GetPrincipal", f"abi:iam:principal/{ci.id}", ci)


# -- engine and api policies ---------------------------------------------------------------------------------------


def test_engine_and_api_hold_enumerated_statements_not_a_wildcard(h):
    for actor, sid in (("engine", "EngineTripleStore"), ("api", "ForUsersTripleStore")):
        with h.as_(actor=actor):
            explanation = h.iam.authorizer.explain(
                h.context(actor=actor), "triple_store:DropGraph", graph("a")
            )
        assert explanation.allowed
        assert explanation.statement is not None
        assert explanation.statement.sid == sid
        assert explanation.statement.policy_id == f"builtin.{actor}"
    # What neither names, neither reaches: Nexus's own catalog is not the engine's.
    ws = workspace("w", "o")
    assert not h.allowed("nexus:GetWorkspace", ws, actor="engine")
    assert h.allowed("nexus:GetWorkspace", ws, actor="api")
    assert not h.allowed("iam:DeletePrincipal", "abi:iam:principal/x", actor="api")


def test_idp_holds_only_its_own_namespace_secrets_and_sender(h):
    assert h.allowed("document:Put", "abi:document:document/idp/users/u1", actor="idp")
    assert h.allowed("secret:Get", "abi:secret:secret/idp%2Fkey", actor="idp")
    assert h.allowed("email:Send", "abi:email:sender/default", actor="idp")
    assert not h.allowed("document:Get", "abi:document:document/other/c/1", actor="idp")
    assert not h.allowed(QUERY, graph("a"), actor="idp")


def test_a_service_account_iam_has_no_record_of_holds_nothing(h):
    module = "people"
    own = f"abi:document:collection/{module}/contacts"
    assert not h.allowed("document:Find", own, actor=module)
    assert not h.allowed(QUERY, graph("a"), actor=module)
    assert not h.allowed(
        "discovery:Register", "abi:discovery:module/acme/people", actor=module
    )


def test_a_module_account_reaches_its_own_registration_and_manifest_only(h):
    account = h.service_account("module/acme/people")
    own = "abi:discovery:module/acme/people"
    for action in ("Register", "Renew", "Unregister", "GetModule"):
        assert h.allowed(f"discovery:{action}", own, account)
    assert not h.allowed(
        "discovery:Register", "abi:discovery:module/acme/other", account
    )
    assert not h.allowed(
        "discovery:Register", "abi:discovery:module/beta/people", account
    )
    assert not h.allowed("discovery:Evict", own, account)
    manifest = f"abi:iam:manifest/{account.id}"
    assert h.allowed("iam:SubmitManifest", manifest, account)
    assert not h.allowed("iam:ApproveManifest", manifest, account)
    assert not h.allowed(
        "iam:SubmitManifest",
        "abi:iam:manifest/sa_01jabcdefghjkmnpqrstvwxyz0",
        account,
    )
    assert not h.allowed(QUERY, graph("a"), account)
    # The same policy names nothing for an account that is not a module's.
    ci = h.service_account("ci/nightly")
    assert not h.allowed("discovery:Register", own, ci)


def test_nexus_never_runs_unchecked_dataset_sql_for_anyone(h):
    """Nexus calls as api on behalf of its user: even a platform admin's ``*``
    does not allow SQL the query check cannot vouch for."""
    from naas_abi_core.engine.call_context import CallContext, service_account, user
    from naas_abi_core.services.iam.IAMService import LEGACY_NEXUS_ISSUER

    record = h.admin("ensure_user", LEGACY_NEXUS_ISSUER, "nexus-user-1")
    h.attach("builtin.platform_admin", record.id)
    catalog = "abi:dataset:catalog/-"
    nexus_call = CallContext(
        principal=service_account("api"), on_behalf_of=user("nexus-user-1")
    )
    with use_call_context(nexus_call):
        assert h.iam.authorize("dataset:Query", "abi:dataset:dataset/a/b").allowed
        assert not h.iam.authorize("dataset:QueryUnchecked", catalog).allowed
    assert h.allowed("dataset:QueryUnchecked", catalog, actor="engine")


# -- the opt-out ----------------------------------------------------------------------------------------------------


def test_allow_all_allows_everything_and_says_so(caplog):
    from naas_abi_core import logger

    messages: list[str] = []
    sink = logger.add(lambda m: messages.append(str(m)), level="WARNING")
    try:
        service = IAMService(IAMStoreMemory(), lambda _source: AllowAllAuthorizer())
    finally:
        logger.remove(sink)
    assert any("allow_all" in m for m in messages)
    with use_call_context(ANONYMOUS):
        assert service.authorize("triple_store:DropGraph", graph("a")).allowed
        assert service.filter(QUERY, [graph("a"), graph("b")]).allowed == [
            graph("a"),
            graph("b"),
        ]
        service.require("anything:Goes", "*")


# -- attachments at containers ----------------------------------------------------------

GET_WORKSPACE = "nexus:GetWorkspace"
DEAL = "crm:GetDeal"

# A module's own containers: a project in a workspace holds deals.
CRM = ActionCatalog(
    service="crm",
    version=1,
    resource_types=(
        ResourceType("project", container=True),
        ResourceType("deal", id="opaque"),
    ),
    actions=(
        ActionSpec("CreateProject", "write", ("project",), creates=True),
        ActionSpec("GetProject", "read", ("project",)),
        ActionSpec("GetDeal", "read", ("deal",)),
    ),
)


def test_a_scoped_policy_reaches_its_container_and_what_it_holds_only(h):
    bob = h.user()
    h.register("ws-1"), h.register("ws-2")
    h.grant(
        bob.id,
        statement("Allow", [GET_WORKSPACE], ["${scope}"]),
        statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"]),
        scope=workspace("ws-1"),
    )
    assert h.allowed(GET_WORKSPACE, workspace("ws-1"), bob)
    assert h.allowed(QUERY, graph("a"), bob)
    assert not h.allowed(GET_WORKSPACE, workspace("ws-2"), bob)
    assert not h.allowed(QUERY, graph("a", workspace="ws-2"), bob)
    # Nor its organisation, nor what the organisation holds itself.
    assert not h.allowed("nexus:GetOrganization", org("org-1"), bob)
    assert not h.allowed(QUERY, graph("a", workspace="-"), bob)
    # ${scope}/<type>/ stays at its level: not what a container inside holds.
    inner = container_name("crm", "project", "p-9", parent=workspace("ws-1"))
    assert not h.allowed(QUERY, inner + "/triple_store:graph/a", bob)


def test_a_pattern_of_the_old_grammar_names_nothing_at_a_container(h):
    """``${scope}:`` was the grammar before container paths: a container's name
    is never followed by a ``:``, so such a pattern matches nothing (until the
    move of the names rewrites it)."""
    from dataclasses import replace

    from naas_abi_core.services.iam.policy import parse_policy_document

    bob = h.user()
    h.register("ws-1")
    policy = h.grant(
        bob.id,
        statement("Allow", [QUERY], ["${scope}/triple_store:graph/a"]),
        scope=workspace("ws-1"),
    )
    assert h.allowed(QUERY, graph("a"), bob)
    old = parse_policy_document(
        document(statement("Allow", [QUERY], ["${scope}:triple_store:graph/*"]))
    )
    h.iam.store.update_policy(replace(policy, document=old), expected_revision=1)
    h.iam.invalidate()
    for resource in (graph("a"), graph("b"), workspace("ws-1")):
        assert not h.allowed(QUERY, resource, bob)
    with h.as_(bob):
        assert h.iam.filter(QUERY, [graph("a"), graph("b")]).allowed == []


def test_an_attachment_below_a_container_counts_at_every_container_under_it(h):
    bob = h.user()
    for ws in ("ws-1", "ws-2"):
        h.register(ws)
    h.register("-", "org-2")
    h.grant(
        bob.id,
        statement("Allow", [GET_WORKSPACE], ["${scope}"]),
        statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"]),
        scope=below("org-1"),
    )
    # The organisation's own level, and each of its workspaces.
    assert h.allowed(QUERY, graph("a", workspace="-"), bob)
    assert h.allowed(QUERY, graph("a", workspace="ws-1"), bob)
    assert h.allowed(QUERY, graph("a", workspace="ws-9"), bob)
    assert h.allowed(GET_WORKSPACE, workspace("ws-2"), bob)
    # Nothing of another organisation, nor of the platform.
    assert not h.allowed(QUERY, graph("a", org="org-2", workspace="-"), bob)
    assert not h.allowed(QUERY, graph("a", org="-", workspace="-"), bob)
    assert not h.allowed(GET_WORKSPACE, workspace("ws-1", "org-2"), bob)
    # Lists push the container down.
    with h.as_(bob):
        assert h.iam.filter(QUERY, []).prefix_hints == [org("org-1"), _own_graph(bob)]


def test_a_policy_at_a_module_container_reaches_only_what_it_holds(h):
    h.iam._register_catalog(CRM)
    h.first_party_may("crm")
    ws = h.register("ws-1")
    with as_service_account("api"):
        project = h.iam.register_container("crm", "project", "p-9", parent=ws).name
    assert project == ws + "/crm:project/p-9"
    bob = h.user()
    h.grant(
        bob.id,
        statement("Allow", ["crm:GetProject"], ["${scope}"]),
        statement("Allow", [DEAL], ["${scope}/crm:deal/*"]),
        statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"]),
        scope=project,
    )
    assert h.allowed("crm:GetProject", project, bob)
    assert h.allowed(DEAL, project + "/crm:deal/d-1", bob)
    assert h.allowed(QUERY, project + "/triple_store:graph/g", bob)
    # Not the workspace it sits in, nor what the workspace holds.
    assert not h.allowed(GET_WORKSPACE, ws, bob)
    assert not h.allowed(DEAL, ws + "/crm:deal/d-1", bob)
    assert not h.allowed(QUERY, graph("g"), bob)
    # Nor another project of it.
    other = container_name("crm", "project", "p-10", parent=ws)
    assert not h.allowed("crm:GetProject", other, bob)
    assert not h.allowed(DEAL, other + "/crm:deal/d-1", bob)


# -- review round 1: no escalation through attachments, no fail-open tokens -----------


@pytest.mark.parametrize(
    "policy_id", ["builtin.platform_admin", "builtin.engine", "builtin.api", "custom"]
)
def test_a_workspace_owner_cannot_attach_an_unconfined_policy_at_its_scope(
    h, policy_id
):
    owner = h.user("owner")
    scope = workspace("ws1", "acme")
    h.attach("builtin.owner", owner.id, scope)
    if policy_id == "custom":
        policy_id = h.admin(
            "create_policy", "everything", document(statement("Allow", ["*"], ["*"]))
        ).id
    with h.as_(owner), pytest.raises(ValueError, match="outside"):
        h.iam.attach_policy(policy_id, owner.id, scope)
    assert not h.allowed("iam:CreatePolicy", "abi:iam:policy/p", owner)
    assert not h.allowed("triple_store:DropGraph", graph("g", org="other"), owner)


def test_a_workspace_owner_attaches_policies_confined_to_its_scope(h):
    owner, bob = h.user("owner"), h.user("bob")
    scope = workspace("ws1", "acme")
    h.attach("builtin.owner", owner.id, scope)
    confined = h.admin(
        "create_policy",
        "read here",
        document(statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"])),
    )
    with h.as_(owner):
        h.iam.attach_policy(confined.id, bob.id, scope)
    assert h.allowed(QUERY, graph("g", org="acme", workspace="ws1"), bob)
    assert not h.allowed(QUERY, graph("g", org="acme", workspace="ws2"), bob)


@pytest.mark.parametrize("role", ["builtin.admin", "builtin.owner"])
def test_an_org_level_role_cannot_widen_itself_to_every_workspace(h, role):
    admin = h.user("org-admin")
    h.attach(role, admin.id, org("acme"))
    drop = graph("g", org="acme", workspace="ws2")
    assert not h.allowed("triple_store:DropGraph", drop, admin)
    for target in ("builtin.admin", "builtin.member", "builtin.viewer"):
        with h.as_(admin), pytest.raises((IAMNotFoundError, PermissionDeniedError)):
            h.iam.attach_policy(target, admin.id, below("acme"))
    assert not h.allowed("triple_store:DropGraph", drop, admin)


def test_an_org_wide_owner_manages_org_wide_roles(h):
    owner, bob = h.user("owner"), h.user("bob")
    h.attach("builtin.owner", owner.id, below("acme"))
    with h.as_(owner):
        h.iam.attach_policy("builtin.viewer", bob.id, below("acme"))
    assert h.allowed(QUERY, graph("g", org="acme", workspace="ws9"), bob)


@pytest.mark.parametrize(
    "malformed",
    [
        {
            "effect": "Allow",
            "actions": "triple_store:Query*",
            "resources": [graph("a")],
        },
        {"effect": "Allow", "actions": [QUERY], "resources": "abi:*"},
        {"effect": "Allow", "actions": [QUERY, 7], "resources": [graph("a")]},
        {"effect": "Allow", "actions": b"*", "resources": [graph("a")]},
    ],
)
def test_a_malformed_token_scope_narrows_to_nothing(h, malformed):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY, INSERT], ["*"]))
    as_list = ({"effect": "Allow", "actions": [QUERY], "resources": [graph("a")]},)
    assert not h.allowed(INSERT, graph("b"), bob, scope=as_list)
    # The malformed statement is dropped: the token allows nothing at all.
    assert not h.allowed(QUERY, graph("a"), bob, scope=(malformed,))
    assert not h.allowed(INSERT, graph("b"), bob, scope=(malformed,))


# -- review round 2: confinement holds where statements are evaluated ----------------


def test_a_confined_policy_rewritten_behind_iams_back_stays_in_its_scope(h):
    bob = h.user()
    scope = workspace("ws1", "acme")
    policy = h.admin(
        "create_policy",
        "read here",
        document(statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"])),
    )
    h.attach(policy.id, bob.id, scope)
    inside, outside = graph("g", org="acme", workspace="ws1"), graph("g", org="other")
    assert h.allowed(QUERY, inside, bob)
    # Rewritten straight in the store, then cached state dropped.
    from dataclasses import replace

    from naas_abi_core.services.iam.policy import parse_policy_document

    widened = parse_policy_document(
        document(statement("Allow", [QUERY], ["${scope}/triple_store:graph/*", "*"]))
    )
    h.iam.store.update_policy(replace(policy, document=widened), expected_revision=1)
    h.iam.invalidate()
    assert h.allowed(QUERY, inside, bob)
    assert not h.allowed(QUERY, outside, bob)
    explanation = h.iam.authorizer.explain(h.context(bob), QUERY, inside)
    assert explanation.statement is not None
    assert explanation.statement.policy_id == policy.id


def test_a_scoped_attachment_of_an_unconfined_policy_grants_nothing_outside(h):
    from naas_abi_core.services.iam.IAMPorts import Attachment, new_id

    bob = h.user()
    h.iam.store.attach(
        Attachment(
            new_id("att"), "builtin.platform_admin", bob.id, workspace("ws1", "acme")
        )
    )
    h.iam.invalidate()
    assert not h.allowed("iam:CreatePolicy", "abi:iam:policy/p", bob)
    assert not h.allowed("triple_store:DropGraph", graph("g", org="other"), bob)
    assert not h.allowed(
        "triple_store:DropGraph", graph("g", org="acme", workspace="ws2"), bob
    )


def test_a_deny_keeps_a_policy_confined_and_still_narrows(h):
    bob = h.user()
    scope = workspace("ws1", "acme")
    policy = h.admin(
        "create_policy",
        "read here but no hr",
        document(
            statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"]),
            statement("Deny", [QUERY], anywhere("triple_store:graph/hr*")),
        ),
    )
    h.attach(policy.id, bob.id, scope)
    assert h.allowed(QUERY, graph("sales", org="acme", workspace="ws1"), bob)
    assert not h.allowed(QUERY, graph("hr", org="acme", workspace="ws1"), bob)


# -- security review: the platform scope does not reach unscoped attachments ---------


def test_an_owner_at_the_platform_scope_cannot_attach_unscoped(h):
    owner = h.user("platform-owner")
    h.attach("builtin.owner", owner.id, PLATFORM)
    for policy_id in ("builtin.platform_admin", "builtin.engine", "builtin.api"):
        with h.as_(owner), pytest.raises((IAMNotFoundError, PermissionDeniedError)):
            h.iam.attach_policy(policy_id, owner.id)
    # Nor the platform's policies and groups: they are the platform admin's.
    assert not h.allowed("iam:CreatePolicy", policy_resource("p"), owner)
    assert not h.allowed("iam:UpdatePolicy", policy_resource("p"), owner)
    assert not h.allowed("iam:AddGroupMember", group_resource("g"), owner)
    assert not h.allowed("triple_store:DropGraph", graph("g"), owner)
    # Nor attachments at the platform: they are named at the platform, with the
    # unscoped ones, which only unscoped grants reach.
    bob = h.user("bob")
    with h.as_(owner), pytest.raises((IAMNotFoundError, PermissionDeniedError)):
        h.iam.attach_policy("builtin.viewer", bob.id, PLATFORM)
    # What sits at the platform it still reaches: its platform-level resources.
    assert h.allowed(
        "triple_store:DropGraph", graph("g", org="-", workspace="-"), owner
    )


def test_an_owner_at_the_platform_scope_cannot_detach_unscoped(h):
    owner, root = h.user("platform-owner"), h.user("root")
    h.attach("builtin.owner", owner.id, PLATFORM)
    h.attach("builtin.platform_admin", root.id)
    engine = h.iam.store.find_service_account("engine")
    with h.as_(owner):
        with pytest.raises((IAMNotFoundError, PermissionDeniedError)):
            h.iam.detach_policy("builtin.engine", engine.id)
        with pytest.raises((IAMNotFoundError, PermissionDeniedError)):
            h.iam.detach_policy("builtin.platform_admin", root.id)
    assert h.allowed("triple_store:DropGraph", graph("g"), actor="engine")
    assert h.allowed("triple_store:DropGraph", graph("g"), root)


def test_a_platform_admin_attaches_and_detaches_unscoped(h):
    root, bob = h.user("root"), h.user("bob")
    h.attach("builtin.platform_admin", root.id)
    with h.as_(root):
        h.iam.attach_policy("builtin.platform_admin", bob.id)
        assert h.allowed("iam:CreatePolicy", "abi:iam:policy/p", bob)
        assert h.iam.detach_policy("builtin.platform_admin", bob.id) is True
    assert not h.allowed("iam:CreatePolicy", "abi:iam:policy/p", bob)


def test_acting_for_a_user_never_opens_a_sealed_resource(h):
    from naas_abi_core.engine.call_context import CallContext, service_account, user

    secret = "abi:secret:secret/iam%2Fsigning-keys%2Fk"
    seals = h.iam.seals()
    assert any(s.owner == "engine" and matches_seal(s.pattern, secret) for s in seals)
    assert h.allowed("secret:Get", secret, actor="engine")
    on_behalf = CallContext(
        principal=service_account("engine"), on_behalf_of=user("u-1")
    )
    with use_call_context(on_behalf):
        decision = h.iam.authorize("secret:Get", secret)
    assert not decision.allowed
    assert decision.reason == "sealed"


def matches_seal(pattern: str, resource: str) -> bool:
    from naas_abi_core.services.iam.names import matches

    return matches(pattern, resource)
