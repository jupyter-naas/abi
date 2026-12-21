import importlib
import json

import pytest
from click.testing import CliRunner
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
    IAMStoreMemory,
)
from naas_abi_core.services.iam.IAMPorts import GrantNotHeldError, KeyRefusedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import container_name
from naas_abi_core.services.iam.tests.iam_harness import NEXUS

from naas_abi_cli.cli.iam import iam, provision_dev_modules

# Organisation acme and its workspace ws1, as Nexus registers them.
ACME = "abi:nexus:organization/acme"
ACME_WS1 = "abi:nexus:organization/acme/nexus:workspace/ws1"
MANIFEST = {
    "version": "2026-10-13",
    "statements": [{"effect": "Allow", "actions": ["document:*"], "resources": ["*"]}],
}


class Unclosable(IAMService):
    def close(self) -> None:  # the store outlives each command in these tests
        pass


@pytest.fixture
def service():
    found = Unclosable(IAMStoreMemory())
    found.bootstrap()
    return found


@pytest.fixture
def cli(service):
    notified = []

    def invoke(*args):
        result = CliRunner().invoke(
            iam,
            list(args),
            obj={"iam_opener": lambda: (service, lambda: notified.append(True))},
            catch_exceptions=False,
        )
        result.notified = list(notified)
        notified.clear()
        return result

    return invoke


def key_in(result) -> str:
    return next(
        line for line in result.stdout.splitlines() if line.startswith("abi_sk_")
    )


def submit(service, name="module/acme/people", document=MANIFEST):
    record = service.store.find_service_account(name)
    with use_call_context(
        CallContext(principal=Principal(record.id, "service_account", name))
    ):
        return service.submit_manifest(name.split("/")[2], name.split("/")[1], document)


def test_service_accounts_are_created_listed_and_deleted(cli, service):
    created = cli("service-account", "create", "ci/nightly", "--key")
    account_id, name = created.stdout.splitlines()[0].split("\t")
    key = key_in(created)
    assert name == "ci/nightly" and key.startswith("abi_sk_")
    assert created.notified
    assert service.exchange_key(key).name == "ci/nightly"
    listed = cli("service-account", "list").stdout
    assert f"{account_id}\tactive\tci/nightly" in listed
    cli("service-account", "delete", "ci/nightly")
    with pytest.raises(KeyRefusedError):
        service.exchange_key(key)


def test_keys_are_shown_once_listed_rotated_and_revoked(cli, service):
    cli("service-account", "create", "module/acme/people")
    first = cli("key", "create", "module/acme/people", "--description", "prod")
    value = key_in(first)
    key_id = value.split("_")[2]
    listed = cli("key", "list", "module/acme/people").stdout
    assert key_id in listed and "prod" in listed and value not in listed
    rotated = key_in(cli("key", "rotate", "module/acme/people", key_id))
    assert service.exchange_key(rotated)
    with pytest.raises(KeyRefusedError):
        service.exchange_key(value)
    rotated_id = rotated.split("_")[2]
    cli("key", "revoke", "module/acme/people", rotated_id)
    with pytest.raises(KeyRefusedError):
        service.exchange_key(rotated)


def test_a_manifest_is_listed_shown_approved_or_narrowed(cli, service, tmp_path):
    cli("service-account", "create", "module/acme/people")
    submit(service)
    assert (
        "pending\tmodule/acme/people"
        in cli("module", "list", "--status", "pending").stdout
    )
    assert json.loads(cli("module", "show", "module/acme/people").stdout) == MANIFEST
    narrowed = tmp_path / "narrowed.yaml"
    narrowed.write_text(
        "version: 2026-10-13\n"
        "statements:\n"
        "  - effect: Allow\n"
        "    actions: [document:Get]\n"
        "    resources: ['abi:document:document/people/*']\n"
    )
    approved = cli(
        "module", "approve", "module/acme/people", "--document", str(narrowed)
    )
    assert "approved module/acme/people" in approved.stdout and approved.notified
    policy = service.store.get_policy("module.acme.people")
    assert policy.document.statements[0].actions == ("document:Get",)


def test_a_manifest_is_rejected_with_its_reason(cli, service):
    cli("service-account", "create", "module/acme/people")
    submit(service)
    assert (
        "rejected"
        in cli("module", "reject", "module/acme/people", "--reason", "wide").stdout
    )
    assert submit(service).manifest.reason == "wide"


def test_errors_are_reported_not_raised(service):
    result = CliRunner().invoke(
        iam,
        ["key", "create", "module/acme/missing"],
        obj={"iam_opener": lambda: (service, lambda: None)},
    )
    assert result.exit_code != 0 and "not found" in result.output


def test_a_grant_beyond_what_the_caller_holds_is_printed(service, monkeypatch):
    """IAM names the statement, action and resource the caller does not hold."""
    with as_service_account("engine"):
        service.create_service_account("module/acme/people")
    refusal = GrantNotHeldError(
        "triple_store:Insert",
        "abi:triple_store:graph/people-*",
        policy_id="module.acme.people",
        statement=0,
        reason="you do not hold it there",
    )

    def refuse(*_args, **_kwargs):
        raise refusal

    monkeypatch.setattr(service, "approve_manifest", refuse)
    result = CliRunner().invoke(
        iam,
        ["module", "approve", "module/acme/people"],
        obj={"iam_opener": lambda: (service, lambda: None)},
    )
    assert result.exit_code != 0
    assert "You cannot grant what you do not hold" in result.output
    assert "triple_store:Insert" in result.output


def test_dev_up_hands_each_module_a_fresh_key(service):
    with as_service_account("engine"):
        first = provision_dev_modules(service, "acme", {"people": "acme.people"})
        second = provision_dev_modules(service, "acme", {"people": "acme.people"})
    assert service.exchange_key(second["people"]).name == "module/acme/acme.people"
    with pytest.raises(KeyRefusedError):
        service.exchange_key(first["people"])


def test_a_project_missing_other_secrets_still_opens_its_iam(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("SOME_PROVIDER_KEY", raising=False)
    (tmp_path / ".env").write_text("")
    (tmp_path / "config.yaml").write_text(
        "modules:\n"
        "  - module: some.provider\n"
        "    enabled: true\n"
        "    config:\n"
        '      api_key: "{{ secret.SOME_PROVIDER_KEY }}"\n'
        "services:\n"
        "  iam:\n"
        "    store:\n"
        "      adapter: sqlite\n"
        f"      path: {tmp_path / 'iam.sqlite'}\n"
        "  secret:\n"
        "    secret_adapters:\n"
        "      - adapter: dotenv\n"
        "        config: {}\n"
    )
    from naas_abi_cli.cli.iam import open_project_iam

    service, notify = open_project_iam()
    try:
        service.bootstrap()
        with as_service_account("engine"):
            assert service.store.find_service_account("engine") is not None
        notify()  # no broker login without the secrets: nothing to tell
    finally:
        service.close()


# -- invitations and IdP groups --------------------------------------------------------


class FakeIdentity:
    default_provider = "builtin"

    def __init__(self, provisioning: str = "builtin") -> None:
        self.provisioning = provisioning
        self.provisioned: list[tuple[str, str, str | None]] = []
        self.fail: Exception | None = None

    def list_providers(self):
        from types import SimpleNamespace

        return [SimpleNamespace(name="builtin"), SimpleNamespace(name="okta")]

    def provision_user(self, provider, email, *, name=None):
        from types import SimpleNamespace

        if self.fail is not None:
            raise self.fail
        if self.provisioning == "none":
            raise NotImplementedError(
                f"Users of {provider!r} are managed in the identity provider"
            )
        self.provisioned.append((provider, email, name))
        return SimpleNamespace(email=email, created=True, subject="u_1")


@pytest.fixture
def identity():
    return FakeIdentity()


@pytest.fixture
def engine(service, identity):
    from types import SimpleNamespace

    closed = []
    opened = (
        SimpleNamespace(iam=service, identity=identity),
        lambda: closed.append(True),
    )
    return opened, closed


@pytest.fixture
def run(engine):
    opened, closed = engine

    def invoke(*args):
        result = CliRunner().invoke(
            iam,
            list(args),
            obj={"services_opener": lambda: opened},
            catch_exceptions=False,
        )
        result.closed = bool(closed)
        return result

    return invoke


def test_inviting_keeps_the_roles_and_creates_the_person(run, service, identity):
    result = run(
        "invite",
        "Bob@Example.com",
        "--org",
        "acme",
        "--org-role",
        "member",
        "--workspace",
        "ws1",
        "--role",
        "viewer",
        "--name",
        "Bob",
    )
    assert result.exit_code == 0, result.output
    assert result.closed
    grants = service.store.list_pending_grants()
    assert {(g.provider, g.email, g.policy_id, g.scope) for g in grants} == {
        ("builtin", "bob@example.com", "builtin.member", ACME),
        ("builtin", "bob@example.com", "builtin.viewer", ACME_WS1),
    }
    assert identity.provisioned == [("builtin", "Bob@Example.com", "Bob")]
    assert "created" in result.output


def test_a_provider_managed_in_the_provider_keeps_the_grants_only(
    run, service, identity
):
    identity.provisioning = "none"
    result = run(
        "invite",
        "bob@example.com",
        "--workspace",
        "ws1",
        "--org",
        "acme",
        "--role",
        "member",
    )
    assert result.exit_code == 0, result.output
    assert len(service.store.list_pending_grants()) == 1
    assert "managed in the identity provider" in result.output


def test_no_provision_keeps_the_grants_only(run, service, identity):
    result = run(
        "invite",
        "bob@example.com",
        "--org",
        "acme",
        "--org-role",
        "admin",
        "--no-provision",
    )
    assert result.exit_code == 0 and identity.provisioned == []
    assert len(service.store.list_pending_grants()) == 1


def test_a_provider_that_fails_takes_the_grants_back(run, service, identity):
    identity.fail = RuntimeError("the provider is down")
    result = CliRunner().invoke(
        iam,
        ["invite", "bob@example.com", "--org", "acme", "--org-role", "member"],
        obj={
            "services_opener": lambda: run.__closure__ and (_opened(service, identity))
        },
    )
    assert result.exit_code != 0
    assert service.store.list_pending_grants() == []


def _opened(service, identity):
    from types import SimpleNamespace

    return SimpleNamespace(iam=service, identity=identity), lambda: None


@pytest.mark.parametrize(
    "args",
    [
        ("invite", "bob@example.com"),
        ("invite", "bob@example.com", "--org-role", "member"),
        ("invite", "bob@example.com", "--role", "member"),
        ("invite", "bob@example.com", "--workspace", "ws1", "--role", "member"),
    ],
)
def test_an_invitation_must_say_where(run, service, args):
    assert run(*args).exit_code != 0
    assert service.store.list_pending_grants() == []


def test_a_workspace_iam_knows_needs_no_org(run, service):
    service._register_catalog(NEXUS)
    with as_service_account("api"):
        service.register_container("nexus", "organization", "acme")
        service.register_container("nexus", "workspace", "ws1", parent=ACME)
    result = run("invite", "bob@example.com", "--workspace", "ws1", "--role", "member")
    assert result.exit_code == 0, result.output
    assert [g.scope for g in service.store.list_pending_grants()] == [ACME_WS1]
    # Named in another organization than the one IAM registered it in: refused.
    elsewhere = run(
        "invite",
        "eve@example.com",
        "--workspace",
        "ws1",
        "--org",
        "other",
        "--role",
        "member",
    )
    assert elsewhere.exit_code != 0 and "not in organization" in elsewhere.output


def test_pending_grants_are_listed_and_revoked(run, service):
    run(
        "invite",
        "bob@example.com",
        "--org",
        "acme",
        "--org-role",
        "member",
        "--no-provision",
    )
    listed = run("invitation", "list", "--email", "BOB@example.com").output.split("\t")
    grant_id = listed[0]
    assert grant_id.startswith("pgr_") and "builtin.member" in listed
    assert run("invitation", "list", "--provider", "okta").output == ""
    assert run("invitation", "revoke", grant_id).exit_code == 0
    assert run("invitation", "revoke", grant_id).exit_code != 0
    assert service.store.list_pending_grants() == []


def test_idp_groups_are_bound_listed_and_unbound(run, service):
    bound = run(
        "group",
        "bind",
        "acme",
        "Data readers",
        "--org",
        "o",
        "--workspace",
        "w",
        "--role",
        "viewer",
    )
    assert bound.exit_code == 0, bound.output
    assert bound.output.split("\t")[:2] == ["acme", "Data readers"]
    assert service.resolve_idp_groups("acme", ["Data readers"])
    assert (
        container_name(
            "nexus",
            "workspace",
            "w",
            parent=container_name("nexus", "organization", "o"),
        )
        in run("group", "list").output
    )
    assert run("group", "list", "--provider", "other").output == ""
    org_level = run("group", "bind", "acme", "Admins", "--org", "o", "--role", "admin")
    assert f"{container_name('nexus', 'organization', 'o')}\n" in org_level.output
    assert (
        run(
            "group",
            "unbind",
            "acme",
            "Data readers",
            "--org",
            "o",
            "--workspace",
            "w",
            "--role",
            "viewer",
        ).exit_code
        == 0
    )
    assert (
        run(
            "group",
            "unbind",
            "acme",
            "Data readers",
            "--org",
            "o",
            "--workspace",
            "w",
            "--role",
            "viewer",
        ).exit_code
        != 0
    )
    assert "Data readers" not in run("group", "list").output


def test_a_failing_provider_takes_back_only_the_grants_this_command_made(
    service, identity
):
    first = CliRunner().invoke(
        iam,
        [
            "invite",
            "bob@example.com",
            "--org",
            "acme",
            "--org-role",
            "member",
            "--no-provision",
        ],
        obj={"services_opener": lambda: _opened(service, identity)},
        catch_exceptions=False,
    )
    assert first.exit_code == 0
    identity.fail = RuntimeError("the provider is down")
    again = CliRunner().invoke(
        iam,
        [
            "invite",
            "bob@example.com",
            "--org",
            "acme",
            "--org-role",
            "member",
            "--workspace",
            "ws1",
            "--role",
            "viewer",
        ],
        obj={"services_opener": lambda: _opened(service, identity)},
    )
    assert again.exit_code != 0
    # The org grant of the earlier invitation stays; the workspace one is gone.
    assert [(g.policy_id, g.scope) for g in service.store.list_pending_grants()] == [
        ("builtin.member", ACME)
    ]


def test_a_provider_warning_is_shown(run, identity):
    from types import SimpleNamespace

    identity.provision_user = lambda provider, email, *, name=None: SimpleNamespace(
        email=email, created=True, subject="u", warning="no mail server"
    )
    result = run("invite", "bob@example.com", "--org", "acme", "--org-role", "member")
    assert "warning: no mail server" in result.output


# -- the change notice --------------------------------------------------------------------


def test_the_change_notice_gives_up_when_no_broker_listens(monkeypatch) -> None:
    # The NATS client retries an unreachable server for as long as it is let: a
    # notice with no deadline held `abi dev up` for ever.
    import socket
    import time

    iam_cli = importlib.import_module("naas_abi_cli.cli.iam")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # nothing listens here once it is closed
    monkeypatch.setattr(iam_cli, "NOTIFY_TIMEOUT_SECONDS", 1.0)

    started = time.monotonic()
    iam_cli.notify_engine(f"nats://127.0.0.1:{port}", revision=1)

    assert time.monotonic() - started < 10


def test_a_dev_module_key_tells_the_broker_of_the_dev_run(monkeypatch) -> None:
    # `abi dev up` runs its own broker on another port than the config names.
    from types import SimpleNamespace

    dev = importlib.import_module("naas_abi_cli.cli.dev")

    iam_cli = importlib.import_module("naas_abi_cli.cli.iam")

    told: list[str | None] = []

    def opener(nats_url=None):
        told.append(nats_url)
        service = IAMService(IAMStoreMemory())
        service.bootstrap()
        return service, lambda: None

    monkeypatch.setattr(iam_cli, "open_project_iam", opener)
    overlay = {
        "nats": {
            "nats_url": "nats://engine:pw@127.0.0.1:13136",
            "discovery": {"project": "demo"},
        }
    }

    key = dev._module_key(
        SimpleNamespace(name="research", identity="acme.research"), overlay
    )

    assert key.startswith("abi_sk_")
    assert told == ["nats://engine:pw@127.0.0.1:13136"]


# -- abi iam migrate-access ---------------------------------------------------------------


@pytest.fixture
def access_move(monkeypatch, service):
    """The Nexus side of the move, stubbed: what the command was asked, and the
    report it prints (the move itself is tested in Nexus, ``access_model_test``)."""
    from types import SimpleNamespace

    module = importlib.import_module(
        "naas_abi.apps.nexus.apps.api.app.services.iam.access_model"
    )
    user_cli = importlib.import_module("naas_abi_cli.cli.user")
    calls: list[tuple[str, object, object]] = []
    state = {"report": module.Report(dry_run=True, people=2, no_admin=["abi:w"])}

    async def migrate_from_cli(url, services, *, settings=None, universe=None):
        calls.append((url, services, settings))
        return state["report"]

    monkeypatch.setattr(module, "migrate_from_cli", migrate_from_cli)
    monkeypatch.setattr(user_cli, "_configured_nexus_settings", lambda: "the settings")

    def no_engine():
        raise AssertionError(
            "the engine's services (over NATS, a client of IAM) opened"
        )

    def invoke(*args):
        return CliRunner().invoke(
            iam,
            ["migrate-access", "--database-url", "sqlite+aiosqlite:///n.db", *args],
            # The project's IAM, read from its store: the copy the move is tried on
            # reads what a client of IAM over NATS does not serve.
            obj={
                "iam_opener": lambda: (service, lambda: None),
                "services_opener": no_engine,
            },
        )

    return SimpleNamespace(invoke=invoke, calls=calls, state=state, opened=service)


def test_migrate_access_dry_run_prints_the_report(access_move):
    result = access_move.invoke("--dry-run")
    assert result.exit_code == 0, result.output
    assert "Access move (dry run): 2 people" in result.output
    assert "Workspaces with no admin" in result.output and "abi:w" in result.output
    assert "Dry run: nothing changed" in result.output
    [(url, services, settings)] = access_move.calls
    assert (url, services.iam, settings) == (
        "sqlite+aiosqlite:///n.db",
        access_move.opened,
        "the settings",
    )


def test_migrate_access_prints_json(access_move):
    result = access_move.invoke("--dry-run", "--json")
    assert result.exit_code == 0, result.output
    printed = json.loads(result.output.splitlines()[0])
    assert printed["dry_run"] is True and printed["no_admin"] == ["abi:w"]


def test_migrate_access_only_reports(access_move):
    result = access_move.invoke()
    assert result.exit_code != 0
    assert "--dry-run" in result.output
    assert access_move.calls == []


def test_migrate_access_that_cannot_run_says_so(access_move):
    access_move.state["report"] = None
    result = access_move.invoke("--dry-run")
    assert result.exit_code != 0
    assert "cannot run" in result.output


# -- enrolled machines --------------------------------------------------------------


def test_a_machine_is_created_with_one_key_shown_once(cli, service, monkeypatch):
    monkeypatch.setenv("PUBLIC_API_HOST", "api.example.com")
    created = cli("machine", "create", "ada-laptop")
    assert created.exit_code == 0
    key = key_in(created)
    # The key once, on a line of its own, and where to connect.
    assert created.output.count(key.split("_", 3)[3]) == 1
    assert "ABI_NATS_URL=wss://api.example.com/nats" in created.output
    assert created.notified
    record = service.store.find_service_account("machine/ada-laptop")
    assert record.owner_id is None
    principal, found = service.authenticate_key(key)
    assert principal.id == record.id
    assert found.expires_at is not None  # 90 days by default

    listed = cli("machine", "list")
    assert "machine/ada-laptop" in listed.stdout
    assert f"{found.key_id}\tactive" in listed.stdout
    assert key.split("_", 3)[3] not in listed.output


def test_a_machine_names_its_owner_and_its_keys_life(cli, service):
    with as_service_account("engine"):
        owner = service.ensure_user("https://idp.example", "ada")
    created = cli(
        "machine",
        "create",
        "machine/build-1",
        "--owner",
        owner.id,
        "--expires-in-days",
        "7",
    )
    assert created.exit_code == 0
    record = service.store.find_service_account("machine/build-1")
    assert record.owner_id == owner.id
    (found,) = service.store.list_keys(record.id)
    days = (found.expires_at - found.created_at).days
    assert 6 <= days <= 7


@pytest.mark.parametrize("name", ["Ada", "a/b", "-x", "machine/"])
def test_a_machine_name_outside_the_pattern_is_refused(cli, service, name):
    result = CliRunner().invoke(
        iam,
        ["machine", "create", name],
        obj={"iam_opener": lambda: (service, lambda: None)},
    )
    assert result.exit_code != 0
    assert "abi_sk_" not in result.output


def test_an_owner_that_is_not_a_user_is_refused(cli, service):
    with as_service_account("engine"):
        account = service.create_service_account("ci/nightly")
    result = CliRunner().invoke(
        iam,
        ["machine", "create", "laptop", "--owner", account.id],
        obj={"iam_opener": lambda: (service, lambda: None)},
    )
    assert result.exit_code != 0
    assert service.store.find_service_account("machine/laptop") is None


def test_the_machine_list_shows_machines_only(cli, service):
    cli("machine", "create", "laptop")
    cli("service-account", "create", "ci/nightly", "--key")
    listed = cli("machine", "list").stdout
    assert "machine/laptop" in listed
    assert "ci/nightly" not in listed


def test_revoking_a_machine_revokes_every_active_key_and_tells_the_engine(cli, service):
    first = key_in(cli("machine", "create", "laptop"))
    second = key_in(cli("key", "create", "machine/laptop"))

    revoked = cli("machine", "revoke", "laptop")

    assert revoked.exit_code == 0 and revoked.notified
    assert revoked.output.count("\trevoked ") == 2
    for value in (first, second):
        with pytest.raises(KeyRefusedError):
            service.authenticate_key(value)
    keys = [
        line
        for line in cli("machine", "list").stdout.splitlines()
        if line.startswith("  ")
    ]
    assert len(keys) == 2 and all("\trevoked\t" in line for line in keys)

    again = cli("machine", "revoke", "laptop")
    assert "no active key" in again.output and "\trevoked " not in again.output


def test_revoking_one_key_of_a_machine_keeps_the_others(cli, service):
    first = key_in(cli("machine", "create", "laptop"))
    second = key_in(cli("key", "create", "machine/laptop"))
    key_id = first.split("_")[2]

    revoked = cli("machine", "revoke", "machine/laptop", key_id)

    assert revoked.stdout.startswith(key_id + "\trevoked") and revoked.notified
    with pytest.raises(KeyRefusedError):
        service.authenticate_key(first)
    assert service.authenticate_key(second)


def test_a_key_that_fails_to_revoke_stops_neither_the_others_nor_the_notice(
    cli, service, monkeypatch
):
    first = key_in(cli("machine", "create", "laptop"))
    second = key_in(cli("key", "create", "machine/laptop"))
    broken = first.split("_")[2]
    revoke = service.revoke_key

    def flaky(principal_id, key_id):
        if key_id == broken:
            raise RuntimeError("the store is down")
        return revoke(principal_id, key_id)

    monkeypatch.setattr(service, "revoke_key", flaky)
    result = cli("machine", "revoke", "laptop")

    assert result.exit_code != 0
    assert f"Not revoked: {broken}: the store is down" in result.output
    # The other key is revoked, and the running engine is told.
    assert result.notified
    with pytest.raises(KeyRefusedError):
        service.authenticate_key(second)
    assert service.authenticate_key(first)


@pytest.mark.parametrize(
    "line",
    [
        "PUBLIC_API_HOST=api.example.com",
        "export PUBLIC_API_HOST=api.example.com",
        "PUBLIC_API_HOST=api.example.com # the API host",
        'PUBLIC_API_HOST="api.example.com"',
    ],
)
def test_the_machine_url_reads_the_api_host_from_env_file(tmp_path, monkeypatch, line):
    from naas_abi_cli.cli.iam import broker_websocket_url

    monkeypatch.delenv("PUBLIC_API_HOST", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(f"OTHER=1\n{line}\n", encoding="utf-8")
    assert broker_websocket_url() == "wss://api.example.com/nats"


def test_the_machine_url_without_an_api_host_names_it(tmp_path, monkeypatch):
    from naas_abi_cli.cli.iam import broker_websocket_url

    monkeypatch.delenv("PUBLIC_API_HOST", raising=False)
    monkeypatch.chdir(tmp_path)
    assert broker_websocket_url() == "wss://<PUBLIC_API_HOST>/nats"


# -- abi iam migrate-org-access -----------------------------------------------------------


@pytest.fixture
def org_allow_lists(monkeypatch, service):
    """The Nexus side, stubbed: what the command was asked, and the report it prints (the
    conversion itself is tested in Nexus, ``organization_allow_lists_test``)."""
    from types import SimpleNamespace

    module = importlib.import_module(
        "naas_abi.apps.nexus.apps.api.app.services.iam.organization_allow_lists"
    )
    user_cli = importlib.import_module("naas_abi_cli.cli.user")
    calls: list[tuple[str, object, object]] = []
    report = module.Report(
        dry_run=True,
        converted={
            "abi:nexus:organization/acme": {
                "policy": "Acme access",
                "added": {"agents": ["acme.sales/*"], "features": ["vectors"]},
                "denied": {},
                "dropped": [],
            }
        },
    )

    async def migrate_from_cli(url, iam_service, *, settings=None):
        calls.append((url, iam_service, settings))
        return report

    monkeypatch.setattr(module, "migrate_from_cli", migrate_from_cli)
    monkeypatch.setattr(user_cli, "_configured_nexus_settings", lambda: "the settings")

    def invoke(*args):
        return CliRunner().invoke(
            iam,
            ["migrate-org-access", "--database-url", "sqlite+aiosqlite:///n.db", *args],
            obj={"iam_opener": lambda: (service, lambda: None)},
        )

    return SimpleNamespace(invoke=invoke, calls=calls, opened=service)


def test_migrate_org_access_dry_run_prints_the_report(org_allow_lists):
    result = org_allow_lists.invoke("--dry-run")
    assert result.exit_code == 0, result.output
    assert "Organization allow-lists (dry run): 1 converted" in result.output
    assert "Acme access (abi:nexus:organization/acme)" in result.output
    assert "+ agents (1): acme.sales/*" in result.output
    assert "Dry run: nothing changed" in result.output
    assert org_allow_lists.calls == [
        ("sqlite+aiosqlite:///n.db", org_allow_lists.opened, "the settings")
    ]


def test_migrate_org_access_prints_json(org_allow_lists):
    result = org_allow_lists.invoke("--dry-run", "--json")
    assert result.exit_code == 0, result.output
    printed = json.loads(result.output.splitlines()[0])
    assert printed["dry_run"] is True
    assert (
        printed["converted"]["abi:nexus:organization/acme"]["policy"] == "Acme access"
    )


def test_migrate_org_access_only_reports(org_allow_lists):
    result = org_allow_lists.invoke()
    assert result.exit_code != 0
    assert "--dry-run" in result.output
    assert org_allow_lists.calls == []
