"""The accounts of the work agents (``agent_accounts.py``): a coordinator's, a thread's
agent's and a Master's, each acting on behalf of its person. Only the work service's
account makes and changes them; IAM writes their one policy; a call of one for its person
is decided on both sides: the account's policy and the person's own rights."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_auth import AGENT_AUDIENCE
from naas_abi_core.services.iam import agent_accounts, roles
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_SESSION,
    IAMConflictError,
    IAMNotFoundError,
    IAMStore,
    KeyRefusedError,
    PermissionDeniedError,
    Policy,
    PolicyDocument,
    PrincipalRecord,
    TokenExchange,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness

ORG = "org-1"


# -- the form ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, parsed",
    [
        (
            "coordinator/org-1/usr_01abc/project:3",
            ("coordinator", "org-1", "usr_01abc", "project:3"),
        ),
        (
            "coordinator/org-1/usr_01abc/organisation:org-1",
            ("coordinator", "org-1", "usr_01abc", "organisation:org-1"),
        ),
        ("thread/o.2/ada@example/org-1:7", ("thread", "o.2", "ada@example", "org-1:7")),
        ("master/org-1/usr_01abc", ("master", "org-1", "usr_01abc", None)),
    ],
)
def test_the_forms_of_an_agent_account(name, parsed):
    account = agent_accounts.parse_account(name)
    assert account is not None
    assert (account.form, account.organisation, account.person, account.key) == parsed
    assert account.name == name
    assert agent_accounts.is_agent_account(name)


@pytest.mark.parametrize(
    "name",
    [
        None,
        "",
        "coordinator",
        "coordinator/org-1/usr_1",  # no key
        "coordinator/org-1/usr_1/k/x",  # one segment too many
        "coordinator/org-1/us:r/k",  # a person holds no ':'
        "coordinator//usr_1/k",
        "coordinator/org 1/usr_1/k",
        "master/org-1/usr_1/k",  # a Master has no key
        "thread/org-1/usr_1/-k",
        "module/acme/people",
        "ci/coordinator",
    ],
)
def test_any_other_name_is_not_an_agent_account(name):
    assert agent_accounts.parse_account(name) is None
    assert not agent_accounts.is_agent_account(name)


def test_the_names_are_built_from_their_parts():
    assert (
        agent_accounts.coordinator_account_name(ORG, "usr_1", "project:3")
        == "coordinator/org-1/usr_1/project:3"
    )
    assert agent_accounts.thread_account_name(ORG, "usr_1", "org-1:7") == (
        "thread/org-1/usr_1/org-1:7"
    )
    assert agent_accounts.master_account_name(ORG, "usr_1") == "master/org-1/usr_1"
    with pytest.raises(ValueError):
        agent_accounts.coordinator_account_name(ORG, "a:b", "project:3")


def test_the_account_names_are_sealed_to_the_work_account():
    from naas_abi_core.services.iam.iam_catalog import SEALS

    assert agent_accounts.SEALS[0] in SEALS
    assert {s.owner for s in agent_accounts.SEALS} == {roles.WORK_ACCOUNT}


# -- a world: an organisation, a workspace, two projects, two people ----------------------


class World:
    def __init__(self, iam: IAMService) -> None:
        self.iam = iam
        self.h = IAMHarness(iam)
        iam._register_catalog(NEXUS)
        self.workspace = self.h.register("ws-1", ORG)
        self.organisation = self.workspace.rsplit("/nexus:workspace/", 1)[0]
        with as_service_account("engine"):
            self.p3 = iam.register_container(
                "work", "project", "3", parent=self.workspace
            ).name
            self.p4 = iam.register_container(
                "work", "project", "4", parent=self.workspace
            ).name
        self.alice = self.h.user("alice")
        self.bob = self.h.user("bob")
        # Both are Members of the workspace: what a Member holds in its projects.
        self.h.attach(roles.MEMBER, self.alice.id, self.workspace)
        self.h.attach(roles.MEMBER, self.bob.id, self.workspace)

    def name(self, person: PrincipalRecord, key: str = "project:3") -> str:
        return agent_accounts.coordinator_account_name(ORG, person.id, key)

    def make(
        self,
        person: PrincipalRecord,
        reach: list[str] | None = None,
        key: str = "project:3",
    ) -> PrincipalRecord:
        with as_service_account(roles.WORK_ACCOUNT):
            return self.iam.create_agent_account(
                self.name(person, key), reach=reach or [self.p3]
            )

    def acting(self, account: PrincipalRecord, person: PrincipalRecord) -> CallContext:
        return CallContext(
            principal=Principal(
                id=account.id, kind="service_account", name=account.name
            ),
            on_behalf_of=Principal(id=person.id, kind="user"),
        )

    def allowed(self, context: CallContext, action: str, resource: str) -> bool:
        with use_call_context(context):
            return self.iam.authorize(action, resource).allowed

    def task(self, project: str, task: str = "1") -> str:
        return f"{project}/work:task/{task}"

    def session(self, project: str, person: PrincipalRecord, sid: str = "s1") -> str:
        return f"{project}/agent_session:session/{person.id}/{sid}"


def _iam(store: IAMStore) -> IAMService:
    iam = IAMService(store)
    iam.bootstrap()
    for catalog in kernel_catalogs():
        iam._register_catalog(catalog)
    return iam


@pytest.fixture(params=["memory", "sqlite", "postgresql"])
def world(request, tmp_path) -> Iterator[World]:
    """On the memory store, SQLite, and PostgreSQL in a fresh schema
    (``conftest.schema``: skipped without a database)."""
    store: IAMStore
    if request.param == "memory":
        store = IAMStoreMemory()
    elif request.param == "sqlite":
        from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import (
            IAMStoreSQLite,
        )

        store = IAMStoreSQLite(str(tmp_path / "iam.sqlite"))
    else:
        from naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL import (
            IAMStorePostgreSQL,
        )

        store = IAMStorePostgreSQL(*request.getfixturevalue("schema"))
    iam = _iam(store)
    try:
        yield World(iam)
    finally:
        iam.close()


# -- who makes them -----------------------------------------------------------------------


def test_the_work_account_makes_one_owned_by_its_person(world):
    account = world.make(world.alice)
    assert account.kind == "service_account"
    assert account.name == world.name(world.alice)
    assert account.owner_id == world.alice.id
    assert account.status == "active"
    attached = {
        a.policy_id for a in world.iam.store.list_attachments(principal_id=account.id)
    }
    assert attached == {agent_accounts.policy_id(account.id)}
    policy = world.iam.store.get_policy(agent_accounts.policy_id(account.id))
    assert policy.managed


def test_nobody_else_makes_or_changes_one_the_platform_admin_included(world):
    admin = world.h.user("root")
    world.h.attach(roles.PLATFORM_ADMIN, admin.id)
    name = world.name(world.alice)
    for context in (
        as_service_account("engine"),
        as_service_account("api"),
        world.h.as_(admin),
        world.h.as_(world.alice),
        # Acting for a user never opens a sealed resource, the work account's too.
        world.h.as_(actor=roles.WORK_ACCOUNT, on_behalf_of=world.alice),
    ):
        with context, pytest.raises(PermissionDeniedError):
            world.iam.create_agent_account(name, reach=[world.p3])
    account = world.make(world.alice)
    with world.h.as_(admin):
        for call in (
            lambda: world.iam.suspend_agent_account(account.id),
            lambda: world.iam.delete_agent_account(account.id),
            lambda: world.iam.set_agent_account_reach(account.id, [world.p4]),
        ):
            with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
                call()


def test_the_generic_paths_never_make_or_change_one(world):
    with pytest.raises(ValueError, match="only the work service"):
        world.h.service_account(world.name(world.alice))
    account = world.make(world.alice)
    for method in ("suspend_principal", "resume_principal", "delete_principal"):
        with pytest.raises(IAMConflictError, match="only the work service"):
            world.h.admin(method, account.id)
    with pytest.raises(IAMConflictError, match="holds no key"):
        world.h.admin("create_key", account.id)
    # Nothing else is attached to it, and its policy to nobody else.
    with pytest.raises(IAMConflictError):
        world.h.attach(roles.MEMBER, account.id, world.workspace)
    with pytest.raises(IAMConflictError):
        world.h.attach(agent_accounts.policy_id(account.id), world.bob.id)
    with pytest.raises(IAMConflictError):
        world.h.admin("detach_policy", agent_accounts.policy_id(account.id), account.id)
    group = world.h.group("helpers")
    with pytest.raises(IAMConflictError):
        world.h.admin("add_group_member", group.id, account.id)


@pytest.mark.parametrize("held", ["another_owner", "an_attachment", "a_group"])
def test_an_older_account_that_holds_the_name_is_never_taken_over(world, held):
    """Before, ``create_service_account`` took such names: an account that this path did not make (another owner, an
    attachment, a group) is renamed with all it holds, for an admin to manage again, and the agent's account is made
    new."""
    from naas_abi_core.services.iam.IAMPorts import Attachment

    name = world.name(world.alice)
    owner = world.bob if held == "another_owner" else world.alice
    old = world.iam.store.create_principal(
        PrincipalRecord(
            id="sa_old0000000000000000000000",
            kind="service_account",
            name=name,
            owner_id=owner.id,
        )
    )
    if held == "an_attachment":
        world.iam.store.attach(
            Attachment("att_old", roles.MEMBER, old.id, world.workspace)
        )
    if held == "a_group":
        group = world.h.group("helpers")
        world.iam.store.add_group_member(group.id, old.id)
    account = world.make(world.alice)
    assert account.id != old.id and account.owner_id == world.alice.id
    renamed = world.iam.store.get_principal(old.id)
    assert renamed.name == f"previous-{old.id}/{name}"
    assert not agent_accounts.looks_like_agent_account(renamed.name)
    # What it held stays with it, and an admin manages it again.
    if held == "an_attachment":
        assert world.iam.store.list_attachments(principal_id=old.id)
    world.h.admin("suspend_principal", old.id)
    assert world.iam.store.get_principal(old.id).status == "suspended"


def test_its_reach_lies_in_its_organisation(world):
    other_ws = world.h.register("ws-9", "org-9")
    name = world.name(world.alice)
    with as_service_account(roles.WORK_ACCOUNT):
        with pytest.raises(ValueError, match="not in the organisation"):
            world.iam.create_agent_account(name, reach=[other_ws])
        with pytest.raises(ValueError, match="not a registered container"):
            world.iam.create_agent_account(
                name, reach=[f"{world.workspace}/work:project/99"]
            )
        with pytest.raises(ValueError, match="1 to"):
            world.iam.create_agent_account(name, reach=[])
        with pytest.raises(ValueError, match="organisation only"):
            world.iam.create_agent_account(
                agent_accounts.master_account_name(ORG, world.alice.id),
                reach=[world.workspace],
            )
        with pytest.raises(ValueError, match="projects only"):
            world.iam.create_agent_account(
                agent_accounts.thread_account_name(ORG, world.alice.id, "org-1:7"),
                reach=[world.workspace],
            )


# -- what it does for its person ----------------------------------------------------------


def test_it_acts_in_its_scope_for_its_person(world):
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    for action in agent_accounts.WORK_ACTIONS:
        resource = world.p3 if action.endswith("Project") else world.task(world.p3)
        assert world.allowed(acting, action, resource), action
    for action in (
        "agent_session:GetSession",
        "agent_session:ReadEvents",
        "agent_session:Prompt",
        "agent_session:Answer",
        "agent_session:Cancel",
        "agent_session:Resume",
    ):
        assert world.allowed(acting, action, world.session(world.p3, world.alice))


def test_outside_its_scope_it_is_refused(world):
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    # Another project: Alice may, her coordinator of project 3 may not.
    assert world.h.allowed("work:GetTask", world.task(world.p4), world.alice)
    assert not world.allowed(acting, "work:GetTask", world.task(world.p4))
    assert not world.allowed(
        acting, "agent_session:Prompt", world.session(world.p4, world.alice)
    )
    # Another person's run session in its own project.
    assert not world.allowed(
        acting, "agent_session:Answer", world.session(world.p3, world.bob)
    )


def test_each_records_in_the_log_of_its_person_alone(world):
    """`ActivityLogService.record` asks for it, for the account and its person: without it, what a coordinator does is
    in no log."""
    names = {
        agent_accounts.coordinator_account_name(ORG, world.alice.id, "project:3"): (
            world.p3
        ),
        agent_accounts.thread_account_name(ORG, world.alice.id, "o1:7"): world.p3,
        agent_accounts.master_account_name(ORG, world.alice.id): world.organisation,
    }
    log = "abi:activity_log:actor/"
    for name, reach in names.items():
        with as_service_account(roles.WORK_ACCOUNT):
            account = world.iam.create_agent_account(name, reach=[reach])
        acting = world.acting(account, world.alice)
        assert world.allowed(acting, "activity_log:Record", log + world.alice.id), name
        assert not world.allowed(acting, "activity_log:Record", log + world.bob.id)
        if not name.startswith("master/"):  # a Master reads what its person reads
            assert not world.allowed(acting, "activity_log:Query", log + world.alice.id)


def _older(world, account: PrincipalRecord) -> Policy:
    """The account's policy is as a version without `PersonLog` wrote it."""
    store = world.iam.store
    policy = store.get_policy(agent_accounts.policy_id(account.id))
    statements = tuple(s for s in policy.document.statements if s.sid != "PersonLog")
    assert len(statements) == len(policy.document.statements) - 1
    return store.put_managed_policy(
        replace(policy, document=PolicyDocument(statements=statements))
    )


def _accounts_of_each_form(world) -> list[PrincipalRecord]:
    alice = world.alice.id
    names = {
        agent_accounts.coordinator_account_name(ORG, alice, "project:3"): [world.p3],
        agent_accounts.thread_account_name(ORG, alice, "o1:7"): [world.p4, world.p3],
        agent_accounts.master_account_name(ORG, alice): [world.organisation],
    }
    with as_service_account(roles.WORK_ACCOUNT):
        return [
            world.iam.create_agent_account(name, reach=reach)
            for name, reach in names.items()
        ]


def test_the_next_start_of_iam_writes_the_policy_of_the_accounts_that_exist(world):
    """A coordinator that stays on is not switched on again: without this, it keeps the policy of the version that made
    it. Its reach, and what a Master reads, stay as they were."""
    accounts = _accounts_of_each_form(world)
    store = world.iam.store
    ids = [agent_accounts.policy_id(a.id) for a in accounts]
    written = [store.get_policy(i).document for i in ids]
    log = f"abi:activity_log:actor/{world.alice.id}"
    for account in accounts:
        _older(world, account)
    world.iam.invalidate()
    for account in accounts:
        acting = world.acting(account, world.alice)
        assert not world.allowed(acting, "activity_log:Record", log)

    world.iam.bootstrap()

    for account in accounts:
        acting = world.acting(account, world.alice)
        assert world.allowed(acting, "activity_log:Record", log), account.name
    assert [store.get_policy(i).document for i in ids] == written
    # The next start finds nothing to write.
    revisions = [store.get_policy(i).revision for i in ids]
    world.iam.bootstrap()
    assert [store.get_policy(i).revision for i in ids] == revisions


def test_a_start_of_iam_makes_no_suspended_account_active(world):
    account = world.make(world.alice)
    with as_service_account(roles.WORK_ACCOUNT):
        world.iam.suspend_agent_account(account.id)
    older = _older(world, account)
    world.iam.bootstrap()
    assert world.iam.store.get_principal(account.id).status == "suspended"
    assert world.iam.store.get_policy(older.id).document == older.document
    # Its person switches it on again: it gets the policy of now.
    world.make(world.alice)
    acting = world.acting(account, world.alice)
    log = f"abi:activity_log:actor/{world.alice.id}"
    assert world.allowed(acting, "activity_log:Record", log)


def test_a_policy_with_no_reach_to_read_stays_as_it_is(world):
    account, other = world.make(world.alice), world.make(world.bob)
    older = _older(world, account)
    odd = world.iam.store.put_managed_policy(
        replace(older, document=PolicyDocument(older.document.statements[:1]))
    )
    _older(world, other)
    world.iam.bootstrap()
    assert world.iam.store.get_policy(odd.id).document == odd.document
    log = f"abi:activity_log:actor/{world.bob.id}"
    assert world.allowed(world.acting(other, world.bob), "activity_log:Record", log)


def test_a_start_that_cannot_read_the_accounts_writes_no_policy(world, monkeypatch):
    older = _older(world, world.make(world.alice))

    def down(*args, **kwargs):
        raise ConnectionError("the store does not answer")

    with monkeypatch.context() as patched:
        patched.setattr(world.iam.store, "list_principals", down)
        with pytest.raises(ConnectionError):
            world.iam.bootstrap()
    assert world.iam.store.get_policy(older.id).document == older.document


def test_it_is_refused_where_its_person_lacks_the_right(world):
    """The account is not first party: the person's own rights decide too."""
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    assert world.allowed(acting, "work:MoveTask", world.task(world.p3))
    world.h.admin("detach_policy", roles.MEMBER, world.alice.id, world.workspace)
    world.h.attach(roles.VIEWER, world.alice.id, world.workspace)
    # The account holds MoveTask there; a Viewer does not.
    assert not world.allowed(acting, "work:MoveTask", world.task(world.p3))
    assert world.allowed(acting, "work:GetTask", world.task(world.p3))


def test_it_never_approves_nor_touches_iam_or_secrets(world):
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    admin = world.h.user("admin")
    world.h.attach(roles.ADMIN, admin.id, world.workspace)
    # Even for an admin, whose own rights reach each of these.
    admin_account = world.make(admin)
    for context in (acting, world.acting(admin_account, admin)):
        for action, resource in (
            ("work:ApproveStage", world.task(world.p3)),
            ("work:LandTask", world.task(world.p3)),
            ("work:TakeOverWork", world.task(world.p3)),
            ("work:ApproveRequest", world.p3),
            (
                "agent_session:ApproveAccess",
                f"{world.p3}/agent_session:sandbox_policy/-",
            ),
            ("secret:Get", resource_name("secret", "secret", "x")),
            ("iam:ListPolicies", f"{world.workspace}/iam:policy/x"),
        ):
            assert not world.allowed(context, action, resource), action
    assert world.h.allowed("work:ApproveStage", world.task(world.p3), admin)


def test_a_switch_off_suspends_it_and_a_switch_on_makes_it_active_again(world):
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    with as_service_account(roles.WORK_ACCOUNT):
        suspended = world.iam.suspend_agent_account(account.id)
    assert suspended.status == "suspended"
    assert not world.allowed(acting, "work:GetTask", world.task(world.p3))
    again = world.make(world.alice)
    assert (again.id, again.status) == (account.id, "active")
    assert world.allowed(acting, "work:GetTask", world.task(world.p3))


def test_a_suspended_person_stops_their_accounts(world):
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    world.h.admin("suspend_principal", world.alice.id)
    assert not world.allowed(acting, "work:GetTask", world.task(world.p3))
    # No account is made for a suspended person, nor made active again.
    with pytest.raises(IAMConflictError, match="suspended"):
        world.make(world.alice)


def test_it_acts_for_its_own_person_only(world):
    account = world.make(world.alice)
    # For Bob, in the same project where Bob may: its policy names Alice's sessions.
    acting = world.acting(account, world.bob)
    assert not world.allowed(
        acting, "agent_session:Prompt", world.session(world.p3, world.bob)
    )


def test_a_thread_follows_its_tasks_to_another_project(world):
    name = agent_accounts.thread_account_name(ORG, world.alice.id, "org-1:7")
    with as_service_account(roles.WORK_ACCOUNT):
        account = world.iam.create_agent_account(name, reach=[world.p3])
    acting = world.acting(account, world.alice)
    assert not world.allowed(acting, "work:GetTask", world.task(world.p4))
    with as_service_account(roles.WORK_ACCOUNT):
        world.iam.set_agent_account_reach(account.id, [world.p3, world.p4])
    assert world.allowed(acting, "work:GetTask", world.task(world.p4))
    assert world.allowed(acting, "work:GetTask", world.task(world.p3))


def test_a_master_reads_what_its_person_reads_and_writes_nothing(world):
    name = agent_accounts.master_account_name(ORG, world.alice.id)
    with as_service_account(roles.WORK_ACCOUNT):
        account = world.iam.create_agent_account(name, reach=[world.organisation])
    acting = world.acting(account, world.alice)
    assert world.allowed(acting, "work:GetTask", world.task(world.p3))
    assert world.allowed(acting, "work:GetTask", world.task(world.p4))
    for action in ("work:MoveTask", "work:CreateTask", "work:AddNote", "work:StartRun"):
        assert not world.allowed(acting, action, world.task(world.p3)), action
    assert not world.allowed(
        acting, "secret:List", resource_name("secret", "secret", "x")
    )


def test_a_deleted_account_acts_no_more_and_is_never_made_again(world):
    account = world.make(world.alice)
    acting = world.acting(account, world.alice)
    with as_service_account(roles.WORK_ACCOUNT):
        deleted = world.iam.delete_agent_account(account.id)
        assert world.iam.delete_agent_account(account.id).status == "deleted"
    assert deleted.status == "deleted"
    assert not world.allowed(acting, "work:GetTask", world.task(world.p3))
    with pytest.raises(IAMNotFoundError):
        world.iam.store.get_policy(agent_accounts.policy_id(account.id))
    with pytest.raises(IAMConflictError, match="deleted"):
        world.make(world.alice)


# -- its delegation ------------------------------------------------------------------------


def _delegate(iam: IAMService, account: PrincipalRecord, user_id: str) -> str:
    with as_service_account("engine"):
        return iam.exchange_token(
            TokenExchange(
                subject_token=user_id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=AGENT_AUDIENCE,
                resource=resource_name("iam", "principal", account.id),
            )
        ).token


def test_a_delegation_names_the_account_as_actor_for_its_person_only(world):
    import jwt

    account = world.make(world.alice)
    token = _delegate(world.iam, account, world.alice.id)
    claims = jwt.decode(token, options={"verify_signature": False})
    assert (claims["sub"], claims["act"]["sub"], claims["aud"]) == (
        world.alice.id,
        account.id,
        AGENT_AUDIENCE,
    )
    with pytest.raises(KeyRefusedError):
        _delegate(world.iam, account, world.bob.id)
    with as_service_account(roles.WORK_ACCOUNT):
        world.iam.suspend_agent_account(account.id)
    with pytest.raises(KeyRefusedError):
        _delegate(world.iam, account, world.alice.id)


# -- the work catalog: a person's own coordinators and Master ------------------------------


def test_a_person_answers_the_requests_of_their_own_coordinator_and_master(world):
    own = f"{world.p3}/work:coordinator/{world.alice.id}/project%3A3"
    others = f"{world.p3}/work:coordinator/{world.bob.id}/project%3A3"
    master = f"{world.organisation}/work:master/{world.alice.id}"
    # A Member, through builtin.self, on their own only.
    assert world.h.allowed("work:ApproveRequest", own, world.alice)
    assert world.h.allowed("work:ApproveRequest", master, world.alice)
    assert not world.h.allowed("work:ApproveRequest", others, world.alice)
    assert not world.h.allowed("work:ApproveRequest", world.p3, world.alice)
    # Their role gives the rest, on their own only: nobody else reads them.
    for action in ("GetCoordinator", "TalkToCoordinator", "ConfigureCoordinator"):
        assert world.h.allowed(f"work:{action}", own, world.alice), action
        assert not world.h.allowed(f"work:{action}", others, world.alice), action
    # A Workspace Admin answers on the project, and reads no one's coordinator.
    admin = world.h.user("admin")
    world.h.attach(roles.ADMIN, admin.id, world.workspace)
    assert world.h.allowed("work:ApproveRequest", world.p3, admin)
    assert not world.h.allowed("work:GetCoordinator", others, admin)


def test_an_org_admin_sets_the_coordinator_settings_of_the_organisation(world):
    settings = f"{world.organisation}/work:coordinator_settings/-"
    org_admin = world.h.user("org-admin")
    world.h.attach(roles.ADMIN, org_admin.id, world.organisation)
    assert world.h.allowed("work:UpdateCoordinatorSettings", settings, org_admin)
    assert not world.h.allowed("work:UpdateCoordinatorSettings", settings, world.alice)


class _Events:
    def __init__(self) -> None:
        self.emitted: list = []

    def emit(self, event) -> None:
        self.emitted.append(event)


def test_each_change_of_an_account_is_recorded_by_iam_never_a_key(world):
    events = _Events()
    world.iam.events = events
    account = world.make(world.alice)
    with as_service_account(roles.WORK_ACCOUNT):
        world.iam.set_agent_account_reach(account.id, [world.p3, world.p4])
        world.iam.suspend_agent_account(account.id)
        world.iam.suspend_agent_account(account.id)  # no change: no record
        world.iam.delete_agent_account(account.id)
        world.iam.delete_agent_account(account.id)  # no change: no record

    assert [type(e).__name__ for e in events.emitted] == ["ServiceAccountChange"] * 4
    assert [e.operation for e in events.emitted] == [
        "create_agent_account",
        "set_agent_account_reach",
        "suspend_agent_account",
        "delete_agent_account",
    ]
    for event in events.emitted:
        assert (event.resource_id, event.phase) == (account.id, "succeeded")
        assert event.target_service == "iam"
        assert account.name in (event.detail or "")
    assert events.emitted[0].detail.endswith("reach of 1 container(s)")


def test_an_account_opened_again_with_no_change_records_nothing(world):
    """Work opens an account each time it needs it: an active account with the same reach changes nothing, and
    records nothing; a reach that changes, or an account made active again, is recorded."""
    events = _Events()
    world.iam.events = events
    account = world.make(world.alice)
    with as_service_account(roles.WORK_ACCOUNT):
        name = world.name(world.alice, "project:3")
        world.iam.create_agent_account(name, reach=[world.p3])  # the same: nothing
        world.iam.set_agent_account_reach(account.id, [world.p3])  # the same: nothing
        world.iam.create_agent_account(name, reach=[world.p4])  # another reach
        world.iam.suspend_agent_account(account.id)
        world.iam.create_agent_account(name, reach=[world.p4])  # active again
    assert [e.operation for e in events.emitted] == [
        "create_agent_account",
        "create_agent_account",
        "suspend_agent_account",
        "create_agent_account",
    ]


def test_a_refused_change_of_an_account_records_nothing(world):
    account = world.make(world.alice)
    admin = world.h.user("root")
    events = _Events()
    world.iam.events = events
    with world.h.as_(admin), pytest.raises((PermissionDeniedError, IAMNotFoundError)):
        world.iam.delete_agent_account(account.id)
    assert events.emitted == []
