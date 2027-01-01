"""Source control authorizes every operation, in process and over NATS alike;
the forge user is always the call's, never a request field."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import ClassVar

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.names import PLATFORM
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    AuthorizationContract,
    PrimaryServer,
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    PROPOSAL_CLOSED,
    AccessDeniedError,
    BranchNotFoundError,
    FileWrite,
    ForgeUser,
    ProposalNotFoundError,
    RepoExistsError,
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

REPO = "acme/proj"
REPO_NAME = "abi:source_control:repo/acme%2Fproj"


def _facade(nats_url: str, identity: str) -> SourceControlService:
    return SourceControlService(
        SourceControlSecondaryAdapterNATSClient(nats_url, TEST_TOKENS.source(identity))
    )


class SourceControlContract(AuthorizationContract):
    NOT_FOUND: ClassVar[tuple[type[BaseException], ...]] = (RepoNotFoundError,)

    @pytest.fixture
    def owner(self, contract_iam, tmp_path):
        return wire(SourceControlService(InMemoryAdapter()), contract_iam)

    def primary(self, owner):
        return SourceControlPrimaryAdapterNATS(owner, JWT_SECRET)

    def facade(self, nats_url, identity):
        return _facade(nats_url, identity)

    def prepare(self, owner):
        owner.ensure_repo(owner="acme", name="proj")

    def resource(self, owner):
        return REPO_NAME


class TestGetFile(SourceControlContract):
    ACTION = "source_control:GetFile"

    def call(self, service):
        return service.get_file(repo_id=REPO, path="README.md")


class TestAddCollaborator(SourceControlContract):
    """Granting write on a repository is an admin action (bug b)."""

    ACTION = "source_control:AddCollaborator"

    def call(self, service):
        return service.add_collaborator(repo_id=REPO, username="bob")


class TestRemoveCollaborator(SourceControlContract):
    """Taking a forge user's access is an admin action, as giving it is, and for
    whoever may give it."""

    ACTION = "source_control:RemoveCollaborator"

    def call(self, service):
        return service.remove_collaborator(repo_id=REPO, username="bob")

    def test_a_granted_caller_succeeds(self, invoke, h, caller, owner) -> None:
        both = [self.ACTION, "source_control:AddCollaborator"]
        self._grant(h, caller, statement("Allow", both, [REPO_NAME]))
        invoke()

    def test_an_approval_from_before_the_action_does_not_open_it(
        self, invoke, h, caller, owner
    ) -> None:
        """What a module's default manifest was approved with."""
        self._grant(
            h,
            caller,
            statement("Allow", ["source_control:*"], [REPO_NAME]),
            statement("Deny", ["source_control:AddCollaborator"], [REPO_NAME]),
        )
        with pytest.raises(PermissionDeniedError):
            invoke()


class TestListCollaborators(SourceControlContract):
    ACTION = "source_control:ListCollaborators"

    def call(self, service):
        return service.list_collaborators(repo_id=REPO)


class TestMintRepoToken(SourceControlContract):
    """A repository token gives git write on the repository: write level."""

    ACTION = "source_control:MintRepoToken"

    def call(self, service):
        return service.mint_repo_token(repo_id=REPO, permission="write")


class TestRevokeRepoToken(SourceControlContract):
    ACTION = "source_control:MintRepoToken"

    def call(self, service):
        return service.revoke_repo_token(repo_id=REPO, token="fake-token")


class TestUpdateProposal(SourceControlContract):
    """Close, reopen or retarget a proposal: write on the proposal."""

    ACTION = "source_control:UpdateProposal"
    NOT_FOUND = (ProposalNotFoundError,)

    def prepare(self, owner):
        owner.ensure_repo(owner="acme", name="proj")
        owner.create_branch(repo_id=REPO, name="feature", from_ref="main")
        owner.create_proposal(
            repo_id=REPO,
            title="t",
            body="b",
            source_branch="feature",
            target_branch="main",
        )

    def resource(self, owner):
        return "abi:source_control:proposal/acme%2Fproj/1"

    def call(self, service):
        proposal = service.update_proposal(
            repo_id=REPO, number=1, state=PROPOSAL_CLOSED
        )
        assert proposal.state == PROPOSAL_CLOSED
        return proposal


def test_update_proposal_is_a_write_action_on_the_proposal():
    from naas_abi_core.services.source_control.iam_catalog import CATALOG

    action = next(a for a in CATALOG.actions if a.name == "UpdateProposal")
    assert (action.level, action.resource_types) == ("write", ("proposal",))
    assert action.subjects == ("abi.svc.source_control.v1.update_proposal",)


def test_a_reader_of_a_proposal_cannot_update_it():
    sc, h, _ = _service()
    alice = h.user("alice")
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="proj")
        sc.create_branch(repo_id=REPO, name="feature", from_ref="main")
        sc.create_proposal(
            repo_id=REPO,
            title="t",
            body="b",
            source_branch="feature",
            target_branch="main",
        )
    h.grant(
        alice.id,
        statement(
            "Allow",
            ["source_control:GetProposal"],
            ["abi:source_control:proposal/acme%2Fproj/1"],
        ),
    )
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.get_proposal(repo_id=REPO, number=1).state == "open"
        with pytest.raises(PermissionDeniedError):
            sc.update_proposal(repo_id=REPO, number=1, state=PROPOSAL_CLOSED)
    with as_service_account("engine"):
        assert sc.get_proposal(repo_id=REPO, number=1).state == "open"


def _service() -> tuple[SourceControlService, IAMHarness, InMemoryAdapter]:
    iam = contract_iam()
    iam._register_catalog(NEXUS)  # the containers a call may be made in
    adapter = InMemoryAdapter()
    return wire(SourceControlService(adapter), iam), IAMHarness(iam), adapter


def test_a_token_is_minted_for_the_callers_own_forge_user_only():
    sc, h, adapter = _service()
    alice, bob = h.user("alice"), h.user("bob")
    with h.as_(actor="api", on_behalf_of=bob):
        sc.ensure_user(email="bob@example.com", username="bob")
    with h.as_(actor="api", on_behalf_of=alice):
        sc.ensure_user(email="alice@example.com", username="alice")
        # A request naming another user is ignored: the token is alice's.
        sc.mint_git_token(user_id="bob")
    assert adapter.find_user(external_id=alice.id) == "alice"
    with h.as_(actor="api", on_behalf_of=alice), pytest.raises(AccessDeniedError):
        # Nor can alice take over bob's forge user by naming it.
        sc.ensure_user(email="alice@example.com", username="bob")


def test_the_token_list_is_the_callers_own_whatever_the_request_names():
    sc, h, _ = _service()
    alice, bob = h.user("alice"), h.user("bob")
    with h.as_(actor="api", on_behalf_of=bob):
        sc.ensure_user(email="bob@example.com", username="bob")
        name = sc.mint_revocable_git_token().name
        assert sc.list_git_tokens() == [name]
    with h.as_(actor="api", on_behalf_of=alice):
        assert sc.list_git_tokens(user_id="bob") == []


def test_only_the_platform_ends_the_token_of_another_person():
    """In process, with ``RevokeGitToken`` on the person's own forge user."""
    sc, h, _ = _service()
    alice, bob = h.user("alice"), h.user("bob")
    with h.as_(actor="api", on_behalf_of=bob):
        sc.ensure_user(email="bob@example.com", username="bob")
        name = sc.mint_revocable_git_token().name
    ended = {
        "user": ForgeUser("bob", external_id=bob.id),
        "person": bob.id,
        "name": name,
        "reason": "unused",
    }
    with (
        h.as_(actor="api", on_behalf_of=alice),
        pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
    ):
        sc.end_git_token(**ended)
    with as_service_account("api"):
        assert sc.end_git_token(**ended) is True
        assert sc.end_git_token(**ended) is False


def test_nobody_takes_the_id_of_another_principal_as_a_name():
    """Such an account is that principal's when the forge does not tell its binding, and
    the owner of its email could claim it."""
    sc, h, adapter = _service()
    alice, bob = h.user("alice"), h.user("bob")
    made = h.service_account("ci-nightly")
    with h.as_(actor="api", on_behalf_of=alice):
        for name in (bob.id, bob.id.upper(), made.id):
            with pytest.raises(AccessDeniedError, match="belongs to another"):
                sc.ensure_user(email="alice@example.com", username=name)
        assert adapter.find_user(external_id=alice.id) is None
        sc.ensure_user(email="alice@example.com", username=alice.id)
    assert adapter.find_user(external_id=alice.id) == alice.id


def test_a_person_of_the_old_login_takes_their_own_nexus_id_and_nobody_else_does():
    sc, h, adapter = _service()
    member, other = h.nexus_user("member"), h.nexus_user("other")
    assert h.iam.user_name(member) == "member" != member.id
    with (
        h.as_(actor="api", on_behalf_of=other),
        pytest.raises(AccessDeniedError, match="belongs to another"),
    ):
        sc.ensure_user(email="other@example.com", username="member")
    # A session that names them by IAM's id, and a forge name equal to their Nexus id.
    with use_call_context(
        CallContext(
            principal=service_account("api"),
            on_behalf_of=Principal(id=member.id, kind="user"),
        )
    ):
        sc.ensure_user(email="member@example.com", username="member")
    assert adapter.find_user(external_id=member.id) == "member"


def test_a_token_given_as_a_name_is_not_in_the_error():
    sc, h, _ = _service()
    alice = h.user("alice")
    given = "not a name " + "s3cret" * 3
    with h.as_(actor="api", on_behalf_of=alice):
        sc.ensure_user(email="alice@example.com", username="alice")
        with pytest.raises(ValidationError) as error:
            sc.revoke_git_token(name=given)
    assert "s3cret" not in str(error.value)


def test_only_the_platform_takes_a_repository_from_its_owner():
    """In process, with ``RemoveCollaborator`` on the repository, as the sweep has it."""
    sc, h, adapter = _service()
    alice, bob = h.user("alice"), h.user("bob")
    with h.as_(actor="api", on_behalf_of=bob):
        sc.ensure_user(email="bob@example.com", username="bob")
    adapter.ensure_repo(owner="bob", name="app")
    (repo,) = adapter.list_repos()
    taken = {"repo": repo, "owner": "bob", "person": bob.id, "reason": "no_right"}
    with (
        h.as_(actor="api", on_behalf_of=alice),
        pytest.raises(
            (PermissionDeniedError, ResourceNotFoundError, RepoNotFoundError)
        ),
    ):
        sc.take_repository(**taken)
    assert [r.owner for r in adapter.list_repos()] == ["bob"]
    with as_service_account("api"):
        sc.take_repository(**taken)
    assert [r.owner for r in adapter.list_repos()] != ["bob"]


def test_minting_needs_a_forge_user_of_ones_own():
    sc, h, _ = _service()
    carol = h.user("carol")
    with (
        h.as_(actor="api", on_behalf_of=carol),
        pytest.raises(Exception, match="ensure_user first"),
    ):
        sc.mint_git_token(user_id="carol")


def test_a_service_account_without_a_policy_cannot_mint():
    sc, h, _ = _service()
    h.service_account("ci-nightly")
    with h.as_(actor="ci-nightly"), pytest.raises(ResourceNotFoundError):
        sc.ensure_user(email="ci@example.com", username="ci")
    with h.as_(actor="ci-nightly"), pytest.raises(ResourceNotFoundError):
        sc.mint_git_token()


def test_over_nats_the_token_is_the_callers_whatever_the_request_names():
    sc, h, adapter = _service()
    alice = h.user("alice")
    with nats_server() as url:
        server = PrimaryServer(url, SourceControlPrimaryAdapterNATS(sc, JWT_SECRET))
        server.start()
        remote = _facade(url, "api")
        try:
            with h.as_(actor="api", on_behalf_of=alice):
                remote.ensure_user(
                    email="alice@example.com", username="alice", external_id="bob"
                )
                assert remote.mint_git_token(user_id="bob")
        finally:
            remote.adapter.close()
            server.stop()
    assert adapter.find_user(external_id=alice.id) == "alice"
    assert adapter.find_user(external_id="bob") is None


def test_a_token_is_revoked_only_by_its_own_user():
    sc, h, adapter = _service()
    alice, bob = h.user("alice"), h.user("bob")
    with h.as_(actor="api", on_behalf_of=alice):
        sc.ensure_user(email="alice@example.com", username="alice")
        minted = sc.mint_revocable_git_token(user_id="bob")
    assert adapter.git_token_names("alice") == [minted.name]
    with h.as_(actor="api", on_behalf_of=bob):
        sc.ensure_user(email="bob@example.com", username="bob")
        # Bob names alice's token: his own forge user has no such token.
        sc.revoke_git_token(name=minted.name, user_id="alice")
    assert adapter.git_token_names("alice") == [minted.name]
    with h.as_(actor="api", on_behalf_of=alice):
        sc.revoke_git_token(name=minted.name)
        sc.revoke_git_token(name=minted.name)  # gone already: no harm
    assert adapter.git_token_names("alice") == []


class _Events:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


def test_the_callers_own_git_tokens_are_recorded_by_name_never_the_token():
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    adapter, events = InMemoryAdapter(), _Events()
    sc = wire(SourceControlService(adapter), iam, events=events)
    h = IAMHarness(iam)
    alice = h.user("alice")
    with h.as_(actor="api", on_behalf_of=alice):
        sc.ensure_user(email="alice@example.com", username="alice")
        minted = sc.mint_revocable_git_token(user_id="bob")
        sc.revoke_git_token(name=minted.name, user_id="bob")
        sc.revoke_git_token(name=minted.name, user_id="bob")  # gone: no record

    kinds = [type(e).__name__ for e in events.published]
    assert kinds[-2:] == ["GitTokenMinted", "GitTokenRevoked"]
    made, revoked = events.published[-2:]
    assert made.username == "alice"
    assert (revoked.username, revoked.token_name) == ("alice", minted.name)
    for event in (made, revoked):
        assert minted.token not in event.model_dump_json()


def test_revoking_needs_a_policy_and_a_token_name():
    sc, h, _ = _service()
    h.service_account("ci-nightly")
    with h.as_(actor="ci-nightly"), pytest.raises(ResourceNotFoundError):
        sc.revoke_git_token(name="abi-ci-1")
    alice = h.user("alice")
    with h.as_(actor="api", on_behalf_of=alice):
        sc.ensure_user(email="alice@example.com", username="alice")
        with pytest.raises(ValidationError):
            sc.revoke_git_token(name="../other")


def test_over_nats_a_revocable_token_is_minted_and_revoked_for_the_caller():
    sc, h, adapter = _service()
    alice = h.user("alice")
    with nats_server() as url:
        server = PrimaryServer(url, SourceControlPrimaryAdapterNATS(sc, JWT_SECRET))
        server.start()
        remote = _facade(url, "api")
        try:
            with h.as_(actor="api", on_behalf_of=alice):
                remote.ensure_user(email="alice@example.com", username="alice")
                minted = remote.mint_revocable_git_token(user_id="bob")
                assert minted.token and minted.token not in repr(minted)
                assert adapter.git_token_names("alice") == [minted.name]
                remote.revoke_git_token(name=minted.name)
        finally:
            remote.adapter.close()
            server.stop()
    assert adapter.git_token_names("alice") == []


def test_a_repository_is_placed_in_the_container_of_the_call_and_others_cannot_claim_it():
    sc, h, _ = _service()
    ws_1, ws_2 = h.register("ws-1"), h.register("ws-2")
    with use_call_context(
        CallContext(principal=service_account("engine"), container=ws_1)
    ):
        sc.ensure_repo(owner="acme", name="team")
    assert h.iam.resolve_placement("source_control", "acme%2Fteam") == ws_1
    assert h.iam.resolve_placement("source_control", "acme%2Fteam/main") == ws_1
    bob = h.user("bob")
    h.grant(bob.id, statement("Allow", ["source_control:*"], [f"{ws_2}/*"]))
    with (
        use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=h.context(bob).principal,
                container=ws_2,
            )
        ),
        pytest.raises(RepoNotFoundError),
    ):
        sc.ensure_repo(owner="acme", name="team")


def test_a_repository_that_predates_iam_stays_on_the_platform():
    sc, h, adapter = _service()
    adapter.ensure_repo(owner="acme", name="legacy")
    ws_1 = h.register("ws-1")
    bob = h.user("bob")
    h.grant(bob.id, statement("Allow", ["source_control:*"], [f"{ws_1}/*"]))
    with (
        use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=h.context(bob).principal,
                container=ws_1,
            )
        ),
        pytest.raises(RepoNotFoundError),
    ):
        sc.ensure_repo(owner="acme", name="legacy")
    assert h.iam.resolve_placement("source_control", "acme%2Flegacy") == PLATFORM


@pytest.mark.parametrize("transport", ["in_process", "nats"])
def test_create_repo_never_hands_back_an_existing_repository(transport):
    """Regression (security review): a repository that exists, in any letter
    case, is never returned by create_repo, and nothing is placed for it."""
    sc, h, adapter = _service()
    adapter.ensure_repo(owner="platform", name="Secret")
    ws_b = h.register("ws-b")

    def create(service):
        with use_call_context(
            CallContext(principal=service_account("api"), container=ws_b)
        ):
            return service.create_repo(owner="platform", name="secret")

    if transport == "in_process":
        with pytest.raises(RepoExistsError):
            create(sc)
    else:
        with nats_server() as url:
            server = PrimaryServer(url, SourceControlPrimaryAdapterNATS(sc, JWT_SECRET))
            server.start()
            facade = _facade(url, "api")
            try:
                with pytest.raises(RepoExistsError):
                    create(facade)
            finally:
                facade.adapter.close()
                server.stop()
    assert h.iam.placement_of("source_control", "platform%2Fsecret") is None


def test_repository_names_ignore_case():
    """The forge looks repositories up case-insensitively, so IAM names them in
    lowercase: a grant on one spelling covers every other."""
    sc, h, adapter = _service()
    adapter.ensure_repo(owner="acme", name="Mixed")
    bob = h.user("bob")
    h.grant(
        bob.id,
        statement(
            "Allow",
            ["source_control:GetFile", "source_control:ListContents"],
            ["abi:source_control:repo/acme%2Fmixed"],
        ),
    )
    with h.as_(actor="api", on_behalf_of=bob):
        # Checked on the lowercase name, whatever the spelling asked for.
        sc.list_contents(repo_id="acme/Mixed")
        assert sc._guard.name("repo", "acme/MIXED".lower()) == (
            "abi:source_control:repo/acme%2Fmixed"
        )


def test_lists_keep_what_the_caller_may_list():
    sc, h, _ = _service()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
        sc.ensure_repo(owner="acme", name="b")
        sc.create_branch(repo_id="acme/a", name="feature", from_ref="main")
    bob = h.user("bob")
    h.grant(
        bob.id,
        statement(
            "Allow",
            ["source_control:ListRepos", "source_control:ListContents"],
            ["abi:source_control:repo/acme%2Fa"],
        ),
        statement(
            "Allow",
            ["source_control:ListBranches"],
            ["abi:source_control:branch/acme%2Fa/feature"],
        ),
    )
    with h.as_(actor="api", on_behalf_of=bob):
        assert [r.name for r in sc.list_repos()] == ["a"]
        assert [b.name for b in sc.list_branches(repo_id="acme/a")] == ["feature"]
        with pytest.raises(RepoNotFoundError):
            sc.list_branches(repo_id="acme/b")


def test_writing_a_branch_needs_the_branch_action():
    sc, h, _ = _service()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
    bob = h.user("bob")
    main = "abi:source_control:branch/acme%2Fa/main"

    def write() -> None:
        sc.upsert_file(
            repo_id="acme/a", path="x.txt", content="x", message="m", branch="main"
        )

    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(BranchNotFoundError):
        write()
    h.grant(bob.id, statement("Allow", ["source_control:ListBranches"], [main]))
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(PermissionDeniedError):
        write()
    h.grant(bob.id, statement("Allow", ["source_control:UpsertFile"], [main]))
    with h.as_(actor="api", on_behalf_of=bob):
        write()


def _work_says(
    sc: SourceControlService, h: IAMHarness, lands_on: Callable[[str, str], bool]
) -> None:
    """The engine's work service, which says on which branches tasks land."""
    wire(sc, h.iam, work=SimpleNamespace(tasks_land_on=lands_on))


def _landing_on(*branches: str) -> tuple[SourceControlService, IAMHarness]:
    """`acme/a` with the branches `main`, `release` and `free`; tasks land on `branches`."""
    sc, h, _ = _service()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
        for name in ("release", "free"):
            sc.create_branch(repo_id="acme/a", name=name, from_ref="main")
    _work_says(sc, h, lambda repo, name: repo == "acme/a" and name in branches)
    return sc, h


def _writes(sc: SourceControlService, branch: str) -> dict:
    """Each write that puts something on `branch`, or takes it away."""
    return {
        "upsert_file": lambda: sc.upsert_file(
            repo_id="acme/a", path="x", content="x", message="m", branch=branch
        ),
        "upsert_files": lambda: sc.upsert_files(
            repo_id="acme/a",
            files=[FileWrite("y", "y")],
            message="m",
            branch=branch,
        ),
        "create_branch": lambda: sc.create_branch(
            repo_id="acme/a", name=f"{branch}-2", from_ref=branch
        ),
        "delete_branch": lambda: sc.delete_branch(repo_id="acme/a", name=branch),
    }


def test_a_write_on_a_branch_where_tasks_land_needs_the_right_to_merge():
    sc, h = _landing_on("release", "release-2")
    writer, merger = h.user("writer"), h.user("merger")
    write = statement("Allow", ["source_control:*"], ["*"])
    h.grant(writer.id, write, statement("Deny", ["source_control:Merge"], ["*"]))
    h.grant(merger.id, write)
    with h.as_(actor="api", on_behalf_of=writer):
        for step in _writes(sc, "release").values():
            with pytest.raises(PermissionDeniedError) as refused:
                step()
            assert refused.value.action == "source_control:Merge"
            assert "needs the right to merge (source_control:Merge)" in str(
                refused.value
            )
        assert {"release", "free"} <= {
            b.name for b in sc.list_branches(repo_id="acme/a")
        }
        for step in _writes(sc, "free").values():
            step()
    with h.as_(actor="api", on_behalf_of=merger):
        for step in _writes(sc, "release").values():
            step()


def test_a_write_names_its_branch_in_one_way():
    """A forge may read `refs/heads/main` as `main`, where tasks land."""
    sc, h = _landing_on("main")
    writer = h.user("writer")
    h.grant(writer.id, statement("Allow", ["source_control:*"], ["*"]))
    with h.as_(actor="api", on_behalf_of=writer):
        for step in _writes(sc, "refs/heads/main").values():
            with pytest.raises(ValidationError, match="without refs/"):
                step()


def test_the_platforms_own_publishing_writes_where_tasks_land():
    sc, _ = _landing_on("main")
    with as_service_account("api"):
        _writes(sc, "main")["upsert_file"]()


def test_a_write_is_refused_for_now_when_nobody_can_say_where_tasks_land():
    sc, h = _landing_on()

    def unread(repo: str, name: str) -> bool:
        raise ConnectionError("the document service is down")

    _work_says(sc, h, unread)
    writer = h.user("writer")
    h.grant(
        writer.id,
        statement("Allow", ["source_control:*"], ["*"]),
        statement("Deny", ["source_control:Merge"], ["*"]),
    )
    with (
        h.as_(actor="api", on_behalf_of=writer),
        pytest.raises(SourceControlError) as refused,
    ):
        _writes(sc, "free")["upsert_file"]()
    assert refused.value.status == 503
    with as_service_account("api"):  # it may merge: nothing to ask
        _writes(sc, "free")["upsert_file"]()


def test_over_nats_a_write_where_tasks_land_needs_the_right_to_merge():
    sc, h = _landing_on("release")
    writer = h.user("writer")
    h.grant(
        writer.id,
        statement("Allow", ["source_control:*"], ["*"]),
        statement("Deny", ["source_control:Merge"], ["*"]),
    )
    with nats_server() as url:
        server = PrimaryServer(url, SourceControlPrimaryAdapterNATS(sc, JWT_SECRET))
        server.start()
        facade = _facade(url, "api")
        try:
            with h.as_(actor="api", on_behalf_of=writer):
                with pytest.raises(PermissionDeniedError):
                    _writes(facade, "release")["upsert_file"]()
                _writes(facade, "free")["upsert_file"]()
        finally:
            facade.adapter.close()
            server.stop()


def test_a_reader_of_the_repository_cannot_mint_or_revoke_a_repo_token():
    sc, h, adapter = _service()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
        minted = sc.mint_repo_token(repo_id="acme/a")
    bob = h.user("bob")
    repo = "abi:source_control:repo/acme%2Fa"
    h.grant(
        bob.id,
        statement(
            "Allow",
            ["source_control:GetFile", "source_control:ListContents"],
            [repo],
        ),
    )
    with h.as_(actor="api", on_behalf_of=bob):
        sc.get_file(repo_id="acme/a", path="README.md")  # bob reads it
        with pytest.raises(PermissionDeniedError):
            sc.mint_repo_token(repo_id="acme/a", permission="read")
        with pytest.raises(PermissionDeniedError):
            sc.revoke_repo_token(repo_id="acme/a", token=minted.token)
    assert adapter.repo_token_active(repo_id="acme/a", token=minted.token)
    assert len(adapter._repo_tokens) == 1  # bob minted nothing

    h.grant(bob.id, statement("Allow", ["source_control:MintRepoToken"], [repo]))
    with h.as_(actor="api", on_behalf_of=bob):
        token = sc.mint_repo_token(repo_id="acme/a", permission="read")
        sc.revoke_repo_token(repo_id="acme/a", token=minted.token)
    assert token.permission == "read"
    assert not adapter.repo_token_active(repo_id="acme/a", token=minted.token)


@pytest.mark.parametrize(
    ("permission", "ttl_seconds"),
    [("admin", 3600), ("", 3600), ("write", 59), ("write", 86_401), ("write", True)],
)
def test_a_repo_token_request_out_of_range_is_invalid(permission, ttl_seconds):
    sc, _, adapter = _service()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
        with pytest.raises(ValidationError):
            sc.mint_repo_token(
                repo_id="acme/a", permission=permission, ttl_seconds=ttl_seconds
            )
    assert adapter._repo_tokens == {}


@pytest.mark.parametrize("token", ["", "two words", "line\nbreak", "x" * 4097])
def test_a_token_to_revoke_is_checked_and_never_echoed(token):
    sc, _, _ = _service()
    with as_service_account("engine"):
        sc.ensure_repo(owner="acme", name="a")
        with pytest.raises(ValidationError) as caught:
            sc.revoke_repo_token(repo_id="acme/a", token=token)
    if token:
        assert token not in str(caught.value)
