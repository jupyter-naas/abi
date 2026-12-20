from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secret_rights import (
    InMemoryCoordinatorSecretRights,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secrets import (
    RecordedUse,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_secrets_test import (
    seeded,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import (
    ACME,
    ORG,
    WEB,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    CoordinatorError,
    CoordinatorThread,
    EntryKind,
    Forbidden,
    InvalidRequest,
    NotCoordinator,
    Opener,
    OutOfScope,
    Place,
    ScopeProject,
    ThreadStatus,
    project_key,
)
from naas_abi_core.services.work.coordinators.domain.ops_test import Desk, ThreadDesk
from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ORGANISATION_NO_SECRETS,
)
from naas_abi_core.services.work.coordinators.domain.secret_ops import (
    COMMAND_IN_LOG,
    CoordinatorSecretOps,
    coordinator_label,
    ran,
)

pytestmark = pytest.mark.anyio

DOCS = project_key(5, "ann")
DOCS_PLACE = Place(
    DOCS,
    "w2",
    "globex",
    "docs",
    (ScopeProject(5, "docs", "globex", "w2"),),
    organisation_id="o1",
)
COMMAND = [
    "sh",
    "-c",
    'curl -H "Authorization: Bearer $DEPLOY_TOKEN" https://deploy.example/api',
]


class Vault(Desk):
    def __init__(self) -> None:
        super().__init__()
        self.parts.places.places_by_key[DOCS.scope] = (
            DOCS_PLACE  # another workspace's project
        )
        self.secrets = seeded()
        self.rights = InMemoryCoordinatorSecretRights()
        self.secret_ops = CoordinatorSecretOps(
            self.coordinators,
            self.parts.places,
            self.conversations,
            self.secrets,
            self.rights,
        )
        self.sessions: dict = {}

    async def run(self, op, args, key=WEB):
        if key not in self.sessions:
            self.sessions[key] = await self.live(key)
        return await self.secret_ops.handle(self.sessions[key], op, args)

    async def actions(self, key=WEB):
        return [e.text for e in await self.entries(key) if e.kind is EntryKind.ACTION]


@pytest.fixture
async def vault():
    vault = Vault()
    yield vault
    await vault.coordinators.close()


def names(listed):
    return [(s["name"], s["level"]) for s in listed["secrets"]]


# The session gate


async def test_only_a_live_coordinator_s_own_session_is_served(vault):
    session = await vault.live(WEB)

    assert vault.secret_ops.serves(session)
    assert not vault.secret_ops.serves("a7")  # a task agent's
    with pytest.raises(NotCoordinator):
        await vault.secret_ops.handle("a7", "secrets", {})


async def test_the_organisation_coordinator_uses_no_secrets(vault):
    for op, args in (
        ("secrets", {}),
        ("secret_values", {"names": ["TOKEN"], "command": ["true"]}),
    ):
        with pytest.raises(Forbidden) as refused:
            await vault.run(op, args, key=ORG)
        assert str(refused.value) == ORGANISATION_NO_SECRETS
    assert vault.secrets.uses == [] and await vault.actions(ORG) == []


# Scopes


async def test_a_project_s_coordinator_lists_what_its_project_s_agents_get(vault):
    listed = await vault.run("secrets", {})

    assert listed["coordinator"] == "Coordinator · acme/web"
    assert (listed["kind"], listed["scope"], listed["project"]) == (
        "project",
        "acme/web",
        True,
    )
    assert names(listed) == [
        ("DEPLOY_TOKEN", "workspace"),
        ("SENTRY_DSN", "organisation"),
        ("TOKEN", "project"),
    ]
    assert listed["secrets"][0]["description"] == "Deploys"
    assert all("value" not in s for s in listed["secrets"])


async def test_a_project_s_coordinator_may_name_its_own_project_and_no_other(vault):
    assert names(await vault.run("secrets", {"project": "acme/web"})) == names(
        await vault.run("secrets", {})
    )
    assert (await vault.run("secrets", {"project": "project:3"}))["scope"] == "acme/web"

    with pytest.raises(
        OutOfScope,
        match="^acme/api is outside your scope: you use the secrets of acme/web.$",
    ):
        await vault.run("secrets", {"project": "api"})
    with pytest.raises(OutOfScope, match="globex/docs is outside your scope"):
        await vault.run(
            "secret_values",
            {"project": "globex/docs", "names": ["GLOBEX_KEY"], "command": ["true"]},
        )
    with pytest.raises(InvalidRequest, match="^No project 'nope'"):
        await vault.run("secrets", {"project": "nope"})
    assert vault.secrets.uses == []


async def test_a_workspace_s_coordinator_gets_its_own_and_the_organisation_s_and_a_project_s_with_project(
    vault,
):
    alone = await vault.run("secrets", {}, key=ACME)

    assert (alone["kind"], alone["scope"], alone["project"]) == (
        "workspace",
        "acme",
        False,
    )
    assert names(alone) == [
        ("DEPLOY_TOKEN", "workspace"),
        ("SENTRY_DSN", "organisation"),
        ("TOKEN", "workspace"),
    ]

    api = await vault.run("secrets", {"project": "api"}, key=ACME)
    assert (api["scope"], api["project"]) == ("acme/api", True)
    assert names(api) == [
        ("API_ONLY", "project"),
        ("DEPLOY_TOKEN", "workspace"),
        ("SENTRY_DSN", "organisation"),
        ("TOKEN", "workspace"),
    ]
    web = await vault.run("secrets", {"project": "acme/web"}, key=ACME)
    assert ("TOKEN", "project") in names(web)

    with pytest.raises(
        OutOfScope,
        match="^globex/docs is outside your scope: you use the secrets of acme/api, acme/web.$",
    ):
        await vault.run("secrets", {"project": "docs"}, key=ACME)


async def test_a_name_outside_the_scope_is_refused_by_name_and_nothing_is_handed_out(
    vault,
):
    with pytest.raises(InvalidRequest) as refused:
        await vault.run(
            "secret_values",
            {"names": ["API_ONLY", "TOKEN"], "command": ["true"]},
            key=ACME,
        )

    assert (
        str(refused.value)
        == "acme has no secret API_ONLY you may use. It has DEPLOY_TOKEN, SENTRY_DSN, TOKEN."
    )
    assert vault.secrets.uses == [] and await vault.actions(ACME) == []
    values = await vault.run(
        "secret_values",
        {"names": ["API_ONLY"], "project": "api", "command": ["true"]},
        key=ACME,
    )
    assert values["values"] == {"API_ONLY": "api_only_value"}


async def test_a_secret_its_rights_keep_from_it_is_neither_listed_nor_handed_out(vault):
    vault.rights.deny(WEB, "DEPLOY_TOKEN")

    assert [s["name"] for s in (await vault.run("secrets", {}))["secrets"]] == [
        "SENTRY_DSN",
        "TOKEN",
    ]
    with pytest.raises(
        InvalidRequest, match="^acme/web has no secret DEPLOY_TOKEN you may use"
    ):
        await vault.run(
            "secret_values", {"names": ["DEPLOY_TOKEN"], "command": ["true"]}
        )


# Handing values out


async def test_values_are_handed_out_once_a_use_and_the_chat_entry_are_recorded(vault):
    session = await vault.live(WEB)
    vault.sessions[WEB] = session

    reply = await vault.run(
        "secret_values",
        {"names": ["DEPLOY_TOKEN", "TOKEN", "DEPLOY_TOKEN"], "command": COMMAND},
    )

    assert reply == {
        "scope": "acme/web",
        "values": {"DEPLOY_TOKEN": "deploy_token_value", "TOKEN": "web_token_value"},
    }
    who = "the coordinator of acme / web"
    assert vault.secrets.uses == [
        RecordedUse("DEPLOY_TOKEN", "workspace", "w1", who, session),
        RecordedUse("TOKEN", "project", 3, who, session),
    ]
    assert await vault.actions() == [
        "Ran with DEPLOY_TOKEN, TOKEN: sh -c 'curl -H \"Authorization: Bearer $DEPLOY_TOKEN\" https://deploy.example/api'"
    ]
    entry_text = " ".join(e.text for e in await vault.entries())
    assert (
        "deploy_token_value" not in entry_text and "web_token_value" not in entry_text
    )


async def test_a_workspace_s_coordinator_s_use_names_it(vault):
    await vault.run(
        "secret_values", {"names": ["TOKEN"], "command": ["true"]}, key=ACME
    )

    assert vault.secrets.uses[0].coordinator == "the coordinator of acme"
    assert await vault.actions(ACME) == ["Ran with TOKEN: true"]


@pytest.mark.parametrize(
    "args, refusal",
    [
        ({"command": ["true"]}, "takes the names"),
        ({"names": [], "command": ["true"]}, "takes the names"),
        ({"names": ["TOKEN", 3], "command": ["true"]}, "takes the names"),
        ({"names": ["TOKEN"]}, "takes the command"),
        ({"names": ["TOKEN"], "command": []}, "takes the command"),
        ({"names": ["TOKEN"], "command": "true"}, "takes the command"),
    ],
)
async def test_malformed_requests_are_refused(vault, args, refusal):
    with pytest.raises(InvalidRequest, match=refusal):
        await vault.run("secret_values", args)
    assert vault.secrets.uses == [] and await vault.actions() == []


async def test_a_command_holding_a_value_of_its_scope_is_refused_by_name_and_nothing_is_handed_out(
    vault,
):
    with pytest.raises(InvalidRequest) as refused:
        await vault.run(
            "secret_values",
            {"names": ["TOKEN"], "command": ["curl", "-u", "deploy_token_value", "x"]},
        )

    assert (
        str(refused.value)
        == "That command holds the value of DEPLOY_TOKEN: refer to it by name."
    )
    assert vault.secrets.uses == [] and await vault.actions() == []


async def test_a_value_split_across_the_command_s_arguments_is_refused_as_the_chat_would_log_it(
    vault,
):
    vault.secrets.add("workspace", "w1", "SPACED", "abcd efgh1234")

    with pytest.raises(
        InvalidRequest,
        match="^That command holds the value of SPACED: refer to it by name.$",
    ):
        await vault.run(
            "secret_values",
            {"names": ["TOKEN"], "command": ["echo", "abcd", "efgh1234"]},
        )

    assert vault.secrets.uses == [] and await vault.actions() == []


async def test_an_unknown_op_is_refused(vault):
    with pytest.raises(InvalidRequest, match="Unknown command 'secret_create'"):
        await vault.run("secret_create", {})


def test_a_long_command_is_cut_short_in_the_chat_saying_so():
    long = ["sh", "-c", "echo " + "x" * 3_000]

    entry = ran(["TOKEN"], long)

    assert entry.startswith("Ran with TOKEN: sh -c 'echo xxx")
    assert entry.endswith("… (cut short: the command is 3,013 characters)")
    assert len(entry) < COMMAND_IN_LOG + 100


def test_a_coordinator_is_labelled_by_its_workspace_and_project():
    assert coordinator_label(DOCS_PLACE) == "the coordinator of globex / docs"


# A thread's agent: its coordinator's rule, within the thread's projects, logged in the thread


async def thread_vault(key):
    desk = await ThreadDesk(CoordinatorConfig(key, enabled=True)).start()
    desk.secrets = seeded()
    desk.secret_ops = CoordinatorSecretOps(
        desk.coordinators,
        desk.setup.places,
        desk.threads._conversations,
        desk.secrets,
        InMemoryCoordinatorSecretRights(),
        desk.threads,
    )
    return desk


async def test_a_workspace_s_thread_uses_its_coordinator_s_secrets_within_the_thread_s_projects():
    desk = await thread_vault(ACME)
    try:
        thread, session = await desk.opened(ACME, projects=[3])

        alone = await desk.secret_ops.handle(session, "secrets", {})
        assert (alone["scope"], alone["thread"]) == (
            "acme",
            thread.id,
        )  # its coordinator's own, without --project
        web = await desk.secret_ops.handle(session, "secrets", {"project": "web"})
        assert ("TOKEN", "project") in names(web)
        with pytest.raises(
            OutOfScope,
            match="^acme/api is outside your scope: you use the secrets of acme/web.$",
        ):
            await desk.secret_ops.handle(
                session, "secrets", {"project": "api"}
            )  # its coordinator's, not the thread's

        reply = await desk.secret_ops.handle(
            session,
            "secret_values",
            {"names": ["TOKEN"], "project": "web", "command": ["true"]},
        )

        assert reply["values"] == {"TOKEN": "web_token_value"}
        assert (
            desk.secrets.uses[-1].coordinator
            == f"the coordinator of acme, thread {thread.id}"
        )
        assert desk.secrets.uses[-1].session_id == session
        assert [e.text for e in desk.log(ACME, thread.id)][-1] == "Ran with TOKEN: true"
        assert all(
            "Ran with" not in e.text for e in desk.log(ACME)
        )  # nothing in the main chat
    finally:
        await desk.close()


async def test_the_organisation_coordinator_s_threads_use_no_secrets():
    desk = await thread_vault(ORG)
    try:
        _, session = await desk.opened(ORG, projects=[3])

        with pytest.raises(
            Forbidden, match="^The organisation coordinator uses no secrets"
        ):
            await desk.secret_ops.handle(session, "secrets", {})
        assert desk.secrets.uses == []
    finally:
        await desk.close()


async def test_a_thread_no_longer_open_uses_none():
    desk = await thread_vault(ACME)
    try:
        thread, session = await desk.opened(ACME, projects=[3])
        await desk.threads.wrap_up(thread, "Done.")

        with pytest.raises(CoordinatorError):
            await desk.secret_ops.handle(
                session, "secret_values", {"names": ["TOKEN"], "command": ["true"]}
            )
        assert desk.secrets.uses == []
    finally:
        await desk.close()


def test_a_thread_s_use_names_the_thread():
    at = datetime(2026, 11, 17, tzinfo=UTC)
    thread = CoordinatorThread(
        3, DOCS, "x", "y", Opener("Ada"), (5,), (), ThreadStatus.OPEN, at, at
    )

    assert (
        coordinator_label(DOCS_PLACE, thread)
        == "the coordinator of globex / docs, thread 3"
    )
