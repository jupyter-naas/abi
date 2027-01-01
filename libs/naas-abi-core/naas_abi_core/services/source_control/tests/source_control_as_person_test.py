"""A proposal is opened and merged as the forge user of the call's person, where the
forge has user accounts; else by the forge's own account, and the text names the person.

The person is the call's verified user, never a value of the request. An error that is no
answer (the forge or IAM fails) never changes who acts."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    PrimaryServer,
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.source_control.adapters.primary.source_control__primary_adapter__NATS import (
    SourceControlPrimaryAdapterNATS,
)
from naas_abi_core.services.source_control.adapters.secondary.GitHubAdapter import (
    GitHubAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.GitLabAdapter import (
    GitLabAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    AccessDeniedError,
    MergeBlockedError,
    ProposalHeadChangedError,
    ProposalMergedElsewhereError,
    SourceControlError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

REPO = "acme/proj"
BOT = "in-memory"
EVERYTHING = ["abi:source_control:*"]
PROPOSALS = ["source_control:CreateProposal", "source_control:Merge"]


class Forge(InMemoryAdapter):
    """The in-memory forge: ``fails`` gives a step's error, ``seen`` who acted, as the
    adapter was asked (``None``: its own account)."""

    def __init__(self) -> None:
        super().__init__()
        self.fails: dict[str, Exception] = {}
        self.as_person_only: dict[str, Exception] = {}
        self.seen: list[tuple[str, str | None]] = []
        self.before_get_proposal: Callable[[], object] | None = None

    def _step(self, name: str, as_user: str | None = None) -> None:
        if name in self.fails:
            raise self.fails[name]
        if as_user is not None and name in self.as_person_only:
            raise self.as_person_only[name]

    def find_user(self, **values):
        self._step("find_user")
        return super().find_user(**values)

    def add_collaborator(self, **values):
        self._step("add_collaborator")
        return super().add_collaborator(**values)

    def permission_of(self, **values):
        self._step("permission_of")
        return super().permission_of(**values)

    def get_proposal(self, **values):
        self._step("get_proposal")
        if self.before_get_proposal is not None:
            self.before_get_proposal()
        return super().get_proposal(**values)

    def opened_by(self, **values):
        self._step("find_user")  # it reads both, as a real forge's adapter
        return super().opened_by(**values)

    def create_proposal(self, **values):
        self.seen.append(("create", values.get("as_user")))
        self._step("create", values.get("as_user"))
        return super().create_proposal(**values)

    def merge(self, **values):
        self.seen.append(("merge", values.get("as_user")))
        self._step("merge", values.get("as_user"))
        return super().merge(**values)


class Bot(Forge):
    """A forge with one bot and no user accounts, as GitHub and GitLab."""

    acts_as_users = False


class World:
    def __init__(self) -> None:
        self.iam = contract_iam()
        self.iam._register_catalog(NEXUS)
        self.h = IAMHarness(self.iam)
        self.forge, self.github = Forge(), Bot()
        self.sc = wire(
            SourceControlService(self.forge, forges={"github": self.github}), self.iam
        )
        with as_service_account("engine"):
            for forge, repo in ((None, REPO), ("github", f"github:{REPO}")):
                self.sc.ensure_repo(owner="acme", name="proj", forge=forge)
                self.sc.create_branch(repo_id=repo, name="feature", from_ref="main")
        self.alice = self.person("alice", "Alice Martin")
        self.bob = self.person("bob", "Bob Stone")

    def person(self, name: str, display_name: str, actions=("source_control:*",)):
        record = self.h.user(
            name, email=f"{name}@example.com", display_name=display_name
        )
        self.h.grant(record.id, statement("Allow", list(actions), ["*"]))
        return record

    def on_the_forge(self, person, username: str) -> None:
        with self.h.as_(actor="api", on_behalf_of=person):
            self.sc.ensure_user(email=person.email, username=username)

    def open(self, repo: str = REPO, service=None, **values):
        return (service or self.sc).create_proposal(
            repo_id=repo,
            title="Fix login",
            body="The work.",
            source_branch="feature",
            target_branch="main",
            **values,
        )

    def merge(self, number: int, repo: str = REPO, service=None, **values):
        return (service or self.sc).merge(repo_id=repo, number=number, **values)

    def access(self) -> dict[str, str]:
        return self.forge._repo(REPO).get("collaborators", {})

    def approve(self, number: int, repo: str = REPO, service=None, event="approve"):
        return (service or self.sc).submit_review(
            repo_id=repo, number=number, event=event
        )

    def approvals(self, number: int) -> int:
        return len(self.forge._proposal(REPO, number)["reviews"])

    def agent_of(self, person, actions) -> CallContext:
        """The call of an agent's account that acts for ``person``."""
        agent = self.h.service_account(f"agent-of-{person.id}")
        self.h.grant(agent.id, statement("Allow", list(actions), ["*"]))
        return CallContext(
            principal=Principal(id=agent.id, kind="service_account", name=agent.name),
            on_behalf_of=user(person.id),
        )

    def merger(self, forge: Forge | None = None) -> str:
        [commit] = (forge or self.forge).list_commits(repo_id=REPO, ref="main", limit=1)
        return commit.author


@pytest.fixture
def world() -> World:
    return World()


def test_a_person_with_a_forge_user_opens_and_merges(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open()
        merged = world.merge(opened.number, head_sha=opened.head_sha)
    assert (opened.author, opened.body) == ("alice", "The work.")
    assert merged.merged and world.merger() == "alice"
    assert world.forge.seen == [("create", "alice"), ("merge", "alice")]
    # Their forge user has the access that IAM lets them have.
    assert world.access() == {"alice": "write"}


def test_a_person_who_calls_with_their_own_key_opens_it_too(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    with world.h.as_(world.alice):
        assert world.open().author == "alice"


def test_a_user_of_the_old_login_is_found_by_the_id_their_calls_carry(
    world: World,
) -> None:
    carol = world.h.nexus_user(email="carol@example.com", display_name="Carol Reed")
    world.h.grant(carol.id, statement("Allow", ["source_control:*"], ["*"]))
    with world.h.as_(actor="api", on_behalf_of=carol):
        assert world.open().body == "The work.\n\nOpened for Carol Reed."
        world.sc.ensure_user(email="carol@example.com", username="carol")
        assert world.open().author == "carol"


def test_a_renamed_forge_user_is_followed(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.on_the_forge(world.alice, "alice-m")
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        assert world.open().author == "alice-m"


def test_with_no_forge_user_the_bot_opens_names_the_person_and_merges(
    world: World,
) -> None:
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open()
        assert world.merge(opened.number, head_sha=opened.head_sha).merged
    assert opened.author == BOT and world.merger() == BOT
    assert opened.body == "The work.\n\nOpened for Alice Martin."
    assert "@" not in opened.body
    assert world.access() == {}


def test_on_a_forge_with_no_accounts_the_bot_opens_and_names_the_person(
    world: World,
) -> None:
    # A forge user on the default forge says nothing about another forge.
    world.on_the_forge(world.alice, "alice")
    repo = f"github:{REPO}"
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open(repo)
        assert world.merge(opened.number, repo).merged
    assert (opened.author, opened.body) == (
        BOT,
        "The work.\n\nOpened for Alice Martin.",
    )
    assert world.github.seen == [("create", None), ("merge", None)]
    assert world.access() == {}


@pytest.mark.parametrize("adapter", [GitHubAdapter, GitLabAdapter])
def test_github_and_gitlab_say_that_they_act_as_no_user(adapter) -> None:
    assert adapter.acts_as_users is False
    forge = adapter.__new__(adapter)
    with pytest.raises(NotImplementedError, match="no user accounts"):
        forge.create_proposal(
            repo_id=REPO,
            title="t",
            body="b",
            source_branch="feature",
            target_branch="main",
            as_user="alice",
        )
    with pytest.raises(NotImplementedError, match="no user accounts"):
        forge.merge(repo_id=REPO, number=1, as_user="alice")


def test_an_account_that_acts_for_no_one_opens_with_no_name(world: World) -> None:
    with as_service_account("engine"):
        opened = world.open()
    assert (opened.author, opened.body) == (BOT, "The work.")


# No access


def test_a_person_iam_lets_only_open_and_merge_does_not_get_write(
    world: World,
) -> None:
    dave = world.person("dave", "Dave Hill", PROPOSALS)
    world.on_the_forge(dave, "dave")
    with world.h.as_(actor="api", on_behalf_of=dave):
        opened = world.open()
        assert world.merge(opened.number).merged
    assert (opened.author, world.merger()) == (BOT, BOT)
    assert opened.body.endswith("Opened for Dave Hill.")
    assert world.access() == {}


@pytest.mark.parametrize("status", [403, 404, 405])
def test_a_person_the_forge_refuses_leaves_it_to_the_bot(world: World, status) -> None:
    world.on_the_forge(world.alice, "alice")
    no = AccessDeniedError("not this user", status=status)
    world.forge.as_person_only = {"create": no, "merge": no}
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open()
        assert world.merge(opened.number).merged
    assert (opened.author, world.merger()) == (BOT, BOT)
    assert opened.body.endswith("Opened for Alice Martin.")
    assert world.forge.seen == [
        ("create", "alice"),
        ("create", None),
        ("merge", "alice"),
        ("merge", None),
    ]


def test_a_forge_that_refuses_the_grant_says_itself_who_has_access(
    world: World,
) -> None:
    world.on_the_forge(world.alice, "alice")
    world.forge.fails = {"add_collaborator": SourceControlError("no", status=422)}
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        assert world.open().author == BOT  # it has not
        world.forge._repo(REPO)["collaborators"] = {"alice": "write"}
        assert world.open().author == "alice"  # it has: another way gave it


@pytest.mark.parametrize("held", ["admin", "write"])
def test_an_access_that_is_write_or_more_stays_as_it_is(
    world: World, held: str
) -> None:
    world.on_the_forge(world.alice, "alice")
    world.forge._repo(REPO)["collaborators"] = {"alice": held}
    # Not even asked again: a grant would set it to write.
    world.forge.fails = {"add_collaborator": AssertionError("granted")}
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        assert world.merge(world.open().number).merged
    assert world.merger() == "alice" and world.access() == {"alice": held}


def test_a_reader_on_the_forge_gets_the_write_access_iam_gives(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.forge._repo(REPO)["collaborators"] = {"alice": "read"}
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        assert world.open().author == "alice"
    assert world.access() == {"alice": "write"}


def test_an_administrator_on_the_forge_needs_iam_too(world: World) -> None:
    dave = world.person("dave", "Dave Hill", PROPOSALS)
    world.on_the_forge(dave, "dave")
    world.forge._repo(REPO)["collaborators"] = {"dave": "admin"}
    with world.h.as_(actor="api", on_behalf_of=dave):
        assert world.open().author == BOT


def test_a_token_that_is_not_an_administrator_s_acts_as_the_bot(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.forge.fails = {"find_user": AccessDeniedError("no scope", status=403)}
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open()
    assert opened.author == BOT and opened.body.endswith("Opened for Alice Martin.")


# Never another person


def test_a_caller_cannot_act_as_another_person(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.on_the_forge(world.bob, "bob")
    with world.h.as_(actor="api", on_behalf_of=world.bob):
        opened = world.open(reviewers=["alice"])
        assert world.merge(opened.number).merged
    assert (opened.author, world.merger()) == ("bob", "bob")
    # No operation takes a user to act as.
    for operation in (world.sc.create_proposal, world.sc.merge):
        assert "as_user" not in inspect.signature(operation).parameters
    with pytest.raises(TypeError), world.h.as_(actor="api", on_behalf_of=world.bob):
        world.open(as_user="alice")


def test_an_agent_s_account_acts_as_its_person_only(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.on_the_forge(world.bob, "bob")
    # Less than its person: it may open and merge, not write files.
    as_agent = world.agent_of(world.alice, PROPOSALS)
    with use_call_context(as_agent):
        opened = world.open(reviewers=["bob"])
        assert world.merge(opened.number).merged
    assert (opened.author, world.merger()) == ("alice", "alice")
    # Its own smaller rights do not lower the person's access on the forge.
    assert world.access() == {"alice": "write"}
    # On its own, it is no person: the bot opens, and names nobody.
    with use_call_context(CallContext(principal=as_agent.principal)):
        alone = world.open()
    assert (alone.author, alone.body) == (BOT, "The work.")


def test_an_agent_s_account_may_do_no_more_than_iam_lets_it(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    as_agent = world.agent_of(world.alice, ["source_control:ListProposals"])
    with use_call_context(as_agent), pytest.raises(Exception):
        world.open()
    assert world.forge.seen == [] and world.access() == {}


def test_over_nats_the_person_is_the_verified_caller(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.on_the_forge(world.bob, "bob")
    with nats_server() as url:
        server = PrimaryServer(
            url, SourceControlPrimaryAdapterNATS(world.sc, JWT_SECRET)
        )
        server.start()
        client = SourceControlSecondaryAdapterNATSClient(url, TEST_TOKENS.source("api"))
        remote = SourceControlService(client)
        try:
            with world.h.as_(actor="api", on_behalf_of=world.bob):
                opened = world.open(service=remote, reviewers=["alice"])
                with pytest.raises(ValidationError, match="another person"):
                    world.approve(opened.number, service=remote)
                assert world.merge(opened.number, service=remote).merged
                named = world.open(f"github:{REPO}", service=remote)
                # The client has no way to name another one.
                for call in (
                    lambda: client.merge(repo_id=REPO, number=1, as_user="alice"),
                    lambda: client.create_proposal(
                        repo_id=REPO,
                        title="t",
                        body="b",
                        source_branch="feature",
                        target_branch="main",
                        as_user="alice",
                    ),
                ):
                    with pytest.raises(NotImplementedError):
                        call()
        finally:
            client.close()
            server.stop()
    assert (opened.author, world.merger()) == ("bob", "bob")
    assert named.body == "The work.\n\nOpened for Bob Stone."


# No answer


@pytest.mark.parametrize(
    "step", ["find_user", "permission_of", "add_collaborator", "create"]
)
@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("no route"),
        TimeoutError("timed out"),
        SourceControlError("bad gateway", status=502),
        SourceControlError("slow down", status=429),
        SourceControlError("not a list of users"),
    ],
    ids=["no connection", "timeout", "gateway", "too many requests", "odd answer"],
)
def test_a_forge_that_does_not_answer_does_not_change_who_opens(
    world: World, step: str, error: Exception
) -> None:
    world.on_the_forge(world.alice, "alice")
    world.forge.fails = {step: error}
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        with pytest.raises(type(error)):
            world.open()
        assert world.sc.list_proposals(repo_id=REPO) == []
        assert ("create", None) not in world.forge.seen
        # It answers again: the person opens it.
        world.forge.fails = {}
        assert world.open().author == "alice"


@pytest.mark.parametrize(
    "step", ["find_user", "permission_of", "add_collaborator", "merge"]
)
def test_a_forge_that_does_not_answer_does_not_change_who_merges(
    world: World, step: str
) -> None:
    world.on_the_forge(world.alice, "alice")
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        number = world.open().number
        world.access().clear()  # so that the merge gives it again
        world.forge.fails = {step: ConnectionError("no route")}
        with pytest.raises(ConnectionError):
            world.merge(number)
        assert world.sc.get_proposal(repo_id=REPO, number=number).state == "open"
        assert ("merge", None) not in world.forge.seen
        world.forge.fails = {}
        assert world.merge(number).merged
    assert world.merger() == "alice"


def test_a_login_the_forge_refuses_is_an_error(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    world.forge.fails = {"find_user": AccessDeniedError("bad token", status=401)}
    with (
        world.h.as_(actor="api", on_behalf_of=world.alice),
        pytest.raises(AccessDeniedError),
    ):
        world.open()
    assert world.forge.seen == []


def test_iam_that_does_not_answer_does_not_change_who_opens(
    world: World, monkeypatch
) -> None:
    world.on_the_forge(world.alice, "alice")
    authorize = world.iam.authorize

    def down(action: str, resource: str):
        if action == "source_control:UpsertFile":
            raise RuntimeError("the store does not answer")
        return authorize(action, resource)

    monkeypatch.setattr(world.iam, "authorize", down)
    with (
        world.h.as_(actor="api", on_behalf_of=world.alice),
        pytest.raises(RuntimeError, match="does not answer"),
    ):
        world.open()
    assert world.forge.seen == [] and world.access() == {}


def test_a_name_that_cannot_be_read_opens_nothing(world: World, monkeypatch) -> None:
    def down(user_id: str):
        raise RuntimeError("the store does not answer")

    monkeypatch.setattr(world.iam, "resolve_user", down)
    with (
        world.h.as_(actor="api", on_behalf_of=world.alice),
        pytest.raises(RuntimeError, match="does not answer"),
    ):
        world.open()
    assert world.forge.seen == []


# The refusals of a merge


def test_a_refused_merge_is_not_tried_again_as_the_bot(world: World) -> None:
    world.on_the_forge(world.alice, "alice")
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        number = world.open().number
        with pytest.raises(ProposalHeadChangedError):
            world.merge(number, head_sha="f" * 40)
    with as_service_account("engine"):
        world.sc.set_branch_protection(
            repo_id=REPO, branch="main", required_approvals=1, required_checks=[]
        )
    with (
        world.h.as_(actor="api", on_behalf_of=world.alice),
        pytest.raises(MergeBlockedError, match="approvals"),
    ):
        world.merge(number)
    assert world.forge.seen == [
        ("create", "alice"),
        ("merge", "alice"),
        ("merge", "alice"),
    ]


@pytest.mark.parametrize("lands", [False, True])
def test_the_bot_merges_for_a_person_only_where_tasks_land(
    world: World, lands: bool
) -> None:
    """The target can have changed to a protected branch, which the forge refuses to the
    person and not to the bot: the bot merges for them only into a landing branch."""
    world.on_the_forge(world.alice, "alice")
    asked = []

    def lands_on(repository: str, branch: str) -> bool:
        asked.append((repository, branch))
        return lands

    wire(world.sc, world.iam, work=SimpleNamespace(tasks_land_on=lands_on))
    world.forge.as_person_only["merge"] = AccessDeniedError("no", status=403)
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        number = world.open().number
        if lands:
            assert world.merge(number, target_branch="main").merged
        else:
            with pytest.raises(MergeBlockedError, match="did not let alice merge"):
                world.merge(number, target_branch="main")
    assert (REPO, "main") in asked
    assert world.forge.seen[-1] == ("merge", None if lands else "alice")


def test_a_proposal_that_merged_into_another_branch_is_an_error(
    world: World, monkeypatch
) -> None:
    """Its target changed after the last look at it: no forge pins it."""
    merge = world.forge.merge

    def moved(**values):
        values.pop("target_branch")
        with as_service_account("engine"):
            world.forge.create_branch(repo_id=REPO, name="other", from_ref="main")
            world.forge.update_proposal(repo_id=REPO, number=1, target_branch="other")
        return merge(**values)

    monkeypatch.setattr(world.forge, "merge", moved)
    told: list[str] = []
    monkeypatch.setattr(
        world.sc,
        "_SourceControlService__publish_event",
        lambda event: told.append(type(event).__name__),
    )
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        number = world.open().number
        told.clear()
        with pytest.raises(ProposalMergedElsewhereError, match="merged into other"):
            world.merge(number, target_branch="main")
    # The forge merged it: the record says so, and never that it was blocked.
    assert told == ["ProposalMerged"]


# A person does not approve their own proposal


APPROVALS = ["approve", "approved", "APPROVED", "Approve", "anything else"]


def protected(world: World) -> int:
    """``main`` needs one approval; the number of a proposal that alice opened."""
    world.on_the_forge(world.alice, "alice")
    world.on_the_forge(world.bob, "bob")
    with as_service_account("engine"):
        world.sc.set_branch_protection(
            repo_id=REPO, branch="main", required_approvals=1, required_checks=[]
        )
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open()
    assert opened.author == "alice"
    return opened.number


@pytest.mark.parametrize("event", APPROVALS)
def test_a_person_cannot_approve_what_they_opened(world: World, event: str) -> None:
    number = protected(world)
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        with pytest.raises(ValidationError, match="another person") as refused:
            world.approve(number, event=event)
        with pytest.raises(MergeBlockedError, match="approvals"):
            world.merge(number)
    assert refused.value.status == 422
    assert world.approvals(number) == 0


def test_an_agent_s_account_cannot_approve_what_its_person_opened(
    world: World,
) -> None:
    number = protected(world)
    review = ["source_control:SubmitReview"]
    with (
        use_call_context(world.agent_of(world.alice, review)),
        pytest.raises(ValidationError, match="another person"),
    ):
        world.approve(number)
    assert world.approvals(number) == 0
    with use_call_context(world.agent_of(world.bob, review)):
        assert world.approve(number).state == "approved"


def test_another_person_approves_it_and_the_author_merges(world: World) -> None:
    number = protected(world)
    with world.h.as_(actor="api", on_behalf_of=world.bob):
        assert world.approve(number).state == "approved"
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        assert world.merge(number).merged


def test_a_person_with_no_forge_user_approves(world: World) -> None:
    number = protected(world)
    carol = world.person("carol", "Carol Reed")
    with world.h.as_(actor="api", on_behalf_of=carol):
        assert world.approve(number).state == "approved"


@pytest.mark.parametrize("event", ["comment", "request_changes", "REQUEST_CHANGES"])
def test_a_person_still_comments_on_what_they_opened(world: World, event: str) -> None:
    number = protected(world)
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        assert world.approve(number, event=event).state != "approved"


def test_a_rename_does_not_let_a_person_approve_what_they_opened(
    world: World,
) -> None:
    number = protected(world)
    world.on_the_forge(world.alice, "alice-2")
    names = iter(range(3, 9))
    # Also one that comes between the reads of the check.
    world.forge.before_get_proposal = lambda: world.on_the_forge(
        world.alice, f"alice-{next(names)}"
    )
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        for _ in range(3):
            with pytest.raises(ValidationError, match="another person"):
                world.approve(number)
    assert world.approvals(number) == 0
    assert world.forge.find_user(external_id=world.alice.id) == "alice-5"


def test_a_username_in_another_letter_case_is_the_same_user(
    world: World, monkeypatch
) -> None:
    number = protected(world)
    monkeypatch.setattr(world.forge, "find_user", lambda **_: "Alice")
    with (
        world.h.as_(actor="api", on_behalf_of=world.alice),
        pytest.raises(ValidationError, match="another person"),
    ):
        world.approve(number)


@pytest.mark.parametrize("step", ["find_user", "get_proposal"])
@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("no route"),
        SourceControlError("bad gateway", status=502),
        AccessDeniedError("no scope", status=403),
    ],
    ids=["no connection", "gateway", "not allowed"],
)
def test_a_read_that_fails_approves_nothing(
    world: World, step: str, error: Exception
) -> None:
    number = protected(world)
    # For the author, and for another person: it is not known who they are.
    for person in (world.alice, world.bob):
        world.forge.fails = {step: error}
        with (
            world.h.as_(actor="api", on_behalf_of=person),
            pytest.raises(type(error)),
        ):
            world.approve(number)
    assert world.approvals(number) == 0


def test_on_a_forge_with_no_accounts_a_review_is_as_before(world: World) -> None:
    repo = f"github:{REPO}"
    world.on_the_forge(world.alice, "alice")
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        opened = world.open(repo)
        world.forge.fails = {"find_user": AssertionError("asked")}
        assert world.approve(opened.number, repo).state == "approved"
