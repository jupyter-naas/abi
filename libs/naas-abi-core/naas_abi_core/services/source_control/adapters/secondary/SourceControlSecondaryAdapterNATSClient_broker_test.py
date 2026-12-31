"""Platform-admin operations through the real client and primary over a local
nats-server (no Docker): what the System app relies on. The landing scenario
also runs here, over the wire, on an in-memory forge, and on a named forge of
the remote service."""

import shutil
import socket
import subprocess
import time

import pytest
from naas_abi_core.engine.call_context import CallContext, use_call_context
from naas_abi_core.engine.call_context_types import user
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient import (
    SourceControlSecondaryAdapterNATSClient,
)
from naas_abi_core.services.source_control.adapters.secondary.SourceControlSecondaryAdapterNATSClient_test import (
    JWT_SECRET,
    _PrimaryAdapterServer,
)
from naas_abi_core.services.source_control.SourceControlPorts import (
    FileWrite,
    RepoNotFoundError,
    ValidationError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.source_control.tests.source_control__secondary_adapter__generic_test import (
    CollaboratorContract,
    ConditionalWriteContract,
    GenericSourceControlSecondaryAdapterTest,
    GitTokenContract,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def nats_url(tmp_path):
    binary = shutil.which("nats-server")
    if binary is None:
        pytest.skip("nats-server is not installed")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with (tmp_path / "nats.log").open("w") as log:
        process = subprocess.Popen(
            [binary, "-a", "127.0.0.1", "-p", str(port)],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.01)
            else:
                pytest.fail("nats-server did not become ready")
            yield f"nats://127.0.0.1:{port}"
        finally:
            process.terminate()
            process.wait(timeout=5)


@pytest.fixture
def remote(nats_url):
    wrapped = InMemoryAdapter()
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = SourceControlSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=TEST_TOKENS.source("api"),
        timeout_seconds=10.0,
    )
    yield client, wrapped
    client.close()
    server.stop()


def test_delete_repo_round_trip(remote):
    client, wrapped = remote
    client.ensure_repo(owner="alice", name="proj")

    client.delete_repo(repo_id="alice/proj")

    assert wrapped.list_repos() == []
    with pytest.raises(RepoNotFoundError):
        client.delete_repo(repo_id="alice/proj")


def test_deleting_a_file_commits_the_removal(remote):
    client, _ = remote
    client.ensure_repo(owner="alice", name="proj")
    client.upsert_files(
        repo_id="alice/proj",
        files=[FileWrite("a.txt", "a"), FileWrite("b.txt", "b")],
        message="seed",
        branch="main",
    )

    client.upsert_files(
        repo_id="alice/proj",
        files=[FileWrite("a.txt", b"", delete=True)],
        message="remove a",
        branch="main",
    )

    paths = [e.path for e in client.list_contents(repo_id="alice/proj")]
    assert "a.txt" not in paths and "b.txt" in paths


@pytest.mark.parametrize("owner", ["remote", "remote_forges"])
def test_a_caller_reads_its_own_forge_user_and_no_one_else_s(owner, request):
    """``find_user`` crosses the wire as ``own_forge_user``: the owner reads the
    forge user bound to the verified caller, on a bare forge and on the owner's
    service. No request names a principal, so another's is never asked."""
    client = request.getfixturevalue(owner)[0]
    service = SourceControlService(client)  # a facade, as a NATS-mode engine has
    with use_call_context(CallContext(principal=user("usr_alice"))):
        assert service.own_forge_user() is None
        service.ensure_user(email="alice@example.com", username="alice-l")
        assert service.own_forge_user() == "alice-l"
        assert client.find_user(external_id="usr_alice") == "alice-l"
        with pytest.raises(NotImplementedError, match="only the call's own"):
            client.find_user(external_id="usr_bob")
    with use_call_context(CallContext(principal=user("usr_bob"))):
        assert service.own_forge_user() is None


class TestLandingOverNATS(GenericSourceControlSecondaryAdapterTest):
    """The landing scenario through the client and the primary: head_sha,
    PROPOSAL_HEAD_CHANGED and the repository tokens cross the wire."""

    @pytest.fixture
    def adapter_class(self):
        return SourceControlSecondaryAdapterNATSClient

    @pytest.fixture
    def adapter(self, remote):
        return remote[0]

    @pytest.fixture
    def scratch_repo(self, remote):
        repo = remote[0].ensure_repo(owner="landing", name="scratch")
        return f"{repo.owner}/{repo.name}"

    def test_a_repo_token_crosses_the_wire_and_is_revoked(self, remote):
        client, wrapped = remote
        client.ensure_repo(owner="alice", name="proj")
        token = client.mint_repo_token(
            repo_id="alice/proj", permission="read", ttl_seconds=600
        )
        assert token.permission == "read"
        assert token.expires_at is not None
        assert token.token not in repr(token)
        assert wrapped.repo_token_active(repo_id="alice/proj", token=token.token)
        client.revoke_repo_token(repo_id="alice/proj", token=token.token)
        assert not wrapped.repo_token_active(repo_id="alice/proj", token=token.token)


@pytest.fixture
def remote_forges(nats_url):
    """A remote service with a default forge and a named one (``other``)."""
    named = InMemoryAdapter()
    service = SourceControlService(InMemoryAdapter(), forges={"other": named})
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, service)
    server.start()
    client = SourceControlSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=TEST_TOKENS.source("api"),
        timeout_seconds=10.0,
    )
    yield client, named
    client.close()
    server.stop()


class TestLandingOnANamedForgeOverNATS(GenericSourceControlSecondaryAdapterTest):
    """The landing scenario on a named forge of the remote engine: the full id
    and the forge cross the wire, and the remote service routes them."""

    @pytest.fixture
    def adapter_class(self):
        return SourceControlSecondaryAdapterNATSClient

    @pytest.fixture
    def adapter(self, remote_forges):
        return remote_forges[0]

    @pytest.fixture
    def scratch_repo(self, remote_forges):
        client, named = remote_forges
        repo = SourceControlService(client).ensure_repo(
            owner="landing", name="scratch", forge="other"
        )
        assert repo.forge == "other"
        assert named.list_branches(repo_id="landing/scratch")
        return "other:landing/scratch"


class TestCollaboratorsOverNATS(CollaboratorContract):
    @pytest.fixture
    def shared(self, remote):
        client, _ = remote
        client.ensure_repo(owner="alice", name="proj")
        return client, "alice/proj", "bob"


class TestConditionalWritesOverNATS(ConditionalWriteContract):
    """``expected_head`` crosses the wire, and the refusal comes back as
    ``HeadMovedError`` with the branch's head (``UpsertFilesResponse.error_detail``)."""

    @pytest.fixture
    def writable(self, remote):
        client, _ = remote
        client.ensure_repo(owner="alice", name="proj")
        return client, "alice/proj", "main"


class TestGitTokensOverNATS(GitTokenContract):
    """No request names a user: the owner's service, on its IAM, mints, lists and
    revokes for the forge user of the verified caller."""

    @pytest.fixture
    def people(self) -> IAMHarness:
        return IAMHarness(contract_iam())

    @pytest.fixture
    def forge(self) -> InMemoryAdapter:
        return InMemoryAdapter()

    @pytest.fixture
    def git_token_adapter(self, nats_url, forge, people):
        service = wire(SourceControlService(forge), people.iam)
        server = _PrimaryAdapterServer(nats_url, JWT_SECRET, service)
        server.start()
        client = SourceControlSecondaryAdapterNATSClient(
            nats_url=nats_url,
            credentials=TEST_TOKENS.source("api"),
            timeout_seconds=10.0,
        )
        yield client
        client.close()
        server.stop()

    @pytest.fixture
    def forge_user(self, git_token_adapter, people):
        with people.as_(people.user("alice")):
            SourceControlService(git_token_adapter).ensure_user(
                email="alice@example.com", username="alice"
            )
            yield "alice"

    @pytest.fixture(autouse=True)
    def _the_forge(self, forge) -> None:
        self._forge = forge

    def token_names(self, adapter, user: str) -> list[str]:
        return self._forge.git_token_names(user)

    def test_another_caller_reaches_no_token_of_this_one(
        self, git_token_adapter, forge_user, people
    ):
        """The user that the call names is not read: bob has no forge user."""
        minted = git_token_adapter.mint_revocable_git_token(user_id=forge_user)
        with people.as_(people.user("bob")):
            assert git_token_adapter.list_git_tokens(user_id=forge_user) == []
            with pytest.raises(ValidationError):
                git_token_adapter.mint_revocable_git_token(user_id=forge_user)
            with pytest.raises(ValidationError):
                git_token_adapter.revoke_git_token(user_id=forge_user, name=minted.name)
        assert minted.name in self.token_names(git_token_adapter, forge_user)
