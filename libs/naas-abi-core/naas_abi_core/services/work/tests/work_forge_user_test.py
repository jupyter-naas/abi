"""The work service makes a person's forge user before their session clones a repository (a build run, a Master), as
the web app's direct session start does: with the email and the name IAM has for them, for them, vouched by the `api`
account. Before, a person who never started a direct session had every clone refused ("Cloning a repository needs the
caller's forge user"). Then it gives that user the access IAM lets the person have on the project's repository, by
`source_control`'s one rule: before, a new person's forge user could not clone a private repository ("Repository not
found")."""

from __future__ import annotations

from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    call_subject,
    current_call_context,
    use_call_context,
    vouched_by_first_party,
)
from naas_abi_core.engine.call_context_types import user
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.iam_catalog import CATALOG as SOURCE_CONTROL
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.work.WorkPorts import WorkInvalid
from naas_abi_core.services.work.WorkService import WorkService, forge_username


class Forge:
    """`source_control` as the work service calls it: who each forge user is made for, and by whom."""

    def __init__(self, fails: bool = False) -> None:
        self.made: list[dict[str, Any]] = []
        self.fails = fails
        self.bound: dict[str, str] = {}

    def own_forge_user(self) -> str | None:
        if self.fails:
            raise RuntimeError("the forge did not answer")
        return self.bound.get(call_subject() or "")

    def add_collaborator(self, **_: Any) -> None:
        pass

    def ensure_user(
        self, *, email: str, username: str, external_id: str | None = None
    ) -> str:
        if self.fails:
            raise RuntimeError("the forge did not answer")
        context = current_call_context()
        self.made.append(
            {
                "for": call_subject(),
                "external_id": external_id,
                "email": email,
                "username": username,
                "vouched": vouched_by_first_party(context),
            }
        )
        self.bound[call_subject() or ""] = username
        return username


REPO = "acme/app"


def _work(forge: Any, may_write: bool = False) -> tuple[WorkService, IAMHarness]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    work = WorkService(None)
    work.set_services(IEngine.Services(iam=iam, source_control=forge))  # type: ignore[arg-type]
    harness = IAMHarness(iam)
    if may_write:  # everyone may write the repository
        iam._register_catalog(SOURCE_CONTROL)
        original = harness.user

        def user(*args: Any, **kwargs: Any) -> Any:
            made = original(*args, **kwargs)
            harness.grant(
                made.id,
                statement("Allow", ["source_control:UpsertFile"], [REPO_NAME]),
            )
            return made

        harness.user = user  # type: ignore[method-assign]
    return work, harness


REPO_NAME = "abi:source_control:repo/acme%2Fapp"


def test_a_person_s_forge_user_is_made_with_their_email_and_name_for_them_once():
    forge = Forge()

    work, h = _work(forge, may_write=True)
    mia = h.user("mia", email="mia@example.com", display_name="Mia Lane")
    work._ensure_forge_user(mia.id, REPO)
    work._ensure_forge_user(mia.id, REPO)  # bound already: read, not made again

    assert forge.made == [
        {
            "for": mia.id,
            "external_id": mia.id,
            "email": "mia@example.com",
            "username": "mia-lane",
            "vouched": True,
        }
    ]


def test_with_no_email_or_no_forge_answer_the_start_says_why():
    work, h = _work(Forge())
    nameless = h.user("nemo", email=None)
    with pytest.raises(WorkInvalid, match="email"):
        work._ensure_forge_user(nameless.id, REPO)

    work, h = _work(Forge(fails=True))
    mia = h.user("mia", email="mia@example.com")
    with pytest.raises(WorkInvalid, match="did not answer"):
        work._ensure_forge_user(mia.id, REPO)


def test_a_forge_user_name_is_the_web_app_s():
    assert forge_username("Mia Lane", "mia@example.com") == "mia-lane"
    assert forge_username("", "mia.l@example.com") == "mia.l"
    assert forge_username("", "") == "abi-user"


def _real_forge() -> tuple[WorkService, IAMHarness, InMemoryAdapter]:
    """The work service on the real `source_control` service (an in-memory forge), with real IAM."""
    iam = contract_iam()
    forge = InMemoryAdapter()
    forge.ensure_repo(owner="acme", name="app")
    work = WorkService(None)
    wire(work, iam, source_control=wire(SourceControlService(forge), iam))
    return work, IAMHarness(iam), forge


def _collaborators(forge: InMemoryAdapter) -> dict[str, str]:
    return dict(forge._repo(REPO).get("collaborators", {}))


def test_a_new_person_s_forge_user_gets_the_access_iam_gives_them_on_the_repository():
    """Each new person's clone needs their forge user to reach the project's private repository: IAM decides, for the
    person themself, write or read; the grant is the forge's (as `api`)."""
    work, h, forge = _real_forge()
    writer = h.user("noa", email="noa@example.com", display_name="Noa Fresh")
    h.grant(writer.id, statement("Allow", ["source_control:UpsertFile"], [REPO_NAME]))
    reader = h.user("max", email="max@example.com", display_name="Max Read")
    h.grant(reader.id, statement("Allow", ["source_control:ListContents"], [REPO_NAME]))

    work._ensure_forge_user(writer.id, REPO)
    work._ensure_forge_user(reader.id, REPO)

    assert _collaborators(forge) == {"noa-fresh": "write", "max-read": "read"}


NEXUS_ID = "user-0123456789ab"
UNKNOWN = ("user-ffffffffffff", "usr_01ARZ3NDEKTSV4RRFFQ69G5FAV")


def _refuses_unknown_people(work: WorkService, forge: InMemoryAdapter) -> None:
    for unknown in UNKNOWN:
        with pytest.raises(IAMNotFoundError):
            work._ensure_forge_user(unknown, REPO)
        assert forge.find_user(external_id=unknown) is None


def test_a_person_of_the_old_login_has_a_forge_user_bound_to_their_nexus_id():
    """Calls name a user of the old Nexus login by their Nexus id, as the web app does when it makes their forge user:
    it is made, read again and granted for that id, never for IAM's own. An id IAM does not know is refused, and a
    principal that is not a user has no forge user."""
    work, h, forge = _real_forge()
    sue = h.nexus_user(NEXUS_ID, email="sue@example.com", display_name="Sue Ward")
    h.grant(sue.id, statement("Allow", ["source_control:UpsertFile"], [REPO_NAME]))

    work._ensure_forge_user(NEXUS_ID, REPO)
    work._ensure_forge_user(NEXUS_ID, REPO)

    assert _collaborators(forge) == {"sue-ward": "write"}
    assert forge.find_user(external_id=NEXUS_ID) == "sue-ward"
    assert forge.find_user(external_id=sue.id) is None
    _refuses_unknown_people(work, forge)
    assert work._forge_user_of(h.service_account("robot").id, h.iam) is None


def test_a_person_iam_lets_not_read_the_repository_gets_no_access_and_the_start_says_why():
    work, h, forge = _real_forge()
    stranger = h.user("ola", email="ola@example.com", display_name="Ola Out")

    with pytest.raises(WorkInvalid, match="right to read it"):
        work._ensure_forge_user(stranger.id, REPO)
    assert _collaborators(forge) == {}


def test_a_writer_who_may_now_only_read_is_made_a_reader_at_the_next_clone():
    work, h, forge = _real_forge()
    mia = h.user("mia", email="mia@example.com", display_name="Mia Lane")
    write = h.grant(
        mia.id, statement("Allow", ["source_control:UpsertFile"], [REPO_NAME])
    )
    work._ensure_forge_user(mia.id, REPO)
    assert _collaborators(forge) == {"mia-lane": "write"}

    with as_service_account("engine"):
        h.iam.detach_policy(write.id, mia.id)
    h.grant(mia.id, statement("Allow", ["source_control:ListContents"], [REPO_NAME]))
    work._ensure_forge_user(mia.id, REPO)
    assert _collaborators(forge) == {"mia-lane": "read"}


def test_a_repository_of_a_named_forge_needs_no_grant():
    work, h, forge = _real_forge()
    mia = h.user("mia", email="mia@example.com", display_name="Mia Lane")
    work._ensure_forge_user(
        mia.id, "github:acme/app"
    )  # its clone takes a token for the one repository
    assert _collaborators(forge) == {}


def test_a_forge_user_renamed_since_the_last_clone_gets_the_grant_never_the_name_another_took():
    """The web app renames a person's forge user after their profile (`ensure_user` under a new name). Then another
    person takes the old name. The next clone reads the user bound to the person now: the grant goes to the new name,
    and the other person's forge user gets nothing."""
    work, h, forge = _real_forge()
    mia = h.user("mia", email="mia@example.com", display_name="Mia Lane")
    h.grant(mia.id, statement("Allow", ["source_control:UpsertFile"], [REPO_NAME]))
    work._ensure_forge_user(mia.id, REPO)
    assert _collaborators(forge) == {"mia-lane": "write"}

    service = work.services.source_control
    with use_call_context(CallContext(principal=user(mia.id))):
        service.ensure_user(email="mia@example.com", username="mia-new")
    del forge._owners["mia-lane"]  # as a forge's rename frees the old name
    del forge._repo(REPO)["collaborators"]["mia-lane"]
    other = h.user("lane", email="lane@example.com", display_name="Mia Lane")
    with use_call_context(CallContext(principal=user(other.id))):
        service.ensure_user(email="lane@example.com", username="mia-lane")

    work._ensure_forge_user(mia.id, REPO)
    assert _collaborators(forge) == {"mia-new": "write"}


# -- over NATS, as in production: the forge is another engine's service ----------------------------------------


@pytest.fixture
def nats_url():
    from naas_abi_core.services.iam.tests.authorization_contract import nats_server

    with nats_server() as url:
        yield url


def test_over_nats_a_new_person_s_clone_makes_reads_and_grants_their_forge_user(
    nats_url,
):
    """In NATS mode the work service calls `source_control` through its NATS client: the owner reads the forge user
    bound to the verified caller (`own_forge_user`), never one a request names. Before, the client could not read it
    and no Master or build could clone ("Forge users are resolved by the owning service")."""
    from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
    from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
        SourceControlSecondaryAdapterNATSClient,
    )
    from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient_test import (
        JWT_SECRET,
        _PrimaryAdapterServer,
    )

    iam = contract_iam()
    forge = InMemoryAdapter()
    forge.ensure_repo(owner="acme", name="app")
    owner = wire(SourceControlService(forge), iam)
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, owner)
    server.start()
    client = SourceControlSecondaryAdapterNATSClient(
        nats_url=nats_url, credentials=TEST_TOKENS.source("api"), timeout_seconds=10.0
    )
    try:
        work = WorkService(None)
        # The API engine's container: IAM is the owner, source_control a facade on the NATS client.
        work.set_services(
            IEngine.Services(iam=iam, source_control=SourceControlService(client))
        )
        h = IAMHarness(iam)
        noa = h.user("noa", email="noa@example.com", display_name="Noa Fresh")
        h.grant(noa.id, statement("Allow", ["source_control:UpsertFile"], [REPO_NAME]))
        max_ = h.user("max", email="max@example.com", display_name="Max Read")
        h.grant(
            max_.id, statement("Allow", ["source_control:ListContents"], [REPO_NAME])
        )

        sue = h.nexus_user(NEXUS_ID, email="sue@example.com", display_name="Sue Ward")
        h.grant(sue.id, statement("Allow", ["source_control:UpsertFile"], [REPO_NAME]))

        work._ensure_forge_user(noa.id, REPO)  # made, then read again over the wire
        work._ensure_forge_user(noa.id, REPO)  # bound already: read, not made again
        work._ensure_forge_user(max_.id, REPO)

        assert _collaborators(forge) == {"noa-fresh": "write", "max-read": "read"}
        assert forge.find_user(external_id=noa.id) == "noa-fresh"

        # A person of the old login: their forge user is their Nexus id's.
        work._ensure_forge_user(NEXUS_ID, REPO)
        work._ensure_forge_user(NEXUS_ID, REPO)
        assert _collaborators(forge)["sue-ward"] == "write"
        assert forge.find_user(external_id=NEXUS_ID) == "sue-ward"
        _refuses_unknown_people(work, forge)
    finally:
        client.close()
        server.stop()
