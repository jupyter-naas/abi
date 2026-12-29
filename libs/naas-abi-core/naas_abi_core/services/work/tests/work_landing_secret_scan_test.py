"""The landing's secret check is the work service's own: the person who moves the task needs no `secret:Scan`. The scan
runs as the work service's account, which may only scan (no `Get`, no `Use`); the keys are those the task's runs got,
never one their starter may not `Use`; each scan is recorded with the person who moved it; a person's direct scan still
needs their own `secret:Scan`."""

import types

import pytest

from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.runs.domain.models import (
    SecretFound,
    SecretsUnopened,
    Unopened,
)
from naas_abi_core.services.work.runs.domain.scan import SHORT, secrets_in_files
from naas_abi_core.services.work.WorkService import WorkService

pytestmark = pytest.mark.anyio

ORG_KEY = "ORGANISATION_MODEL_KEY"
# A key a profile slot names that the run's starter may not use: a platform password, say.
OTHER_KEY = "PLATFORM_DB_PASSWORD"
OTHER_VALUE = "-".join(("hunter", "2"))  # noqa: FLY002
# Built at run time: a value shaped like a key, never one in the source.
VALUE = "-".join(("sk", "test", "4f9c2a7e1b8d6053", "a1b2c3d4e5f60718"))  # noqa: FLY002


class Runs:
    """The record of a project's runs: one run, whose start recorded the slots of its profile (`Run.secret_keys`)."""

    def __init__(
        self, session_id: str | None = "s1", keys=(ORG_KEY,), person: str | None = None
    ) -> None:
        self.session_id, self.keys, self.person = session_id, keys, person

    async def of_project(self, project_id: int):
        return [
            types.SimpleNamespace(
                session_id=self.session_id,
                secret_keys=self.keys,
                person=self.person,
                preset=types.SimpleNamespace(provider="claude"),
            )
        ]


class Sessions:
    """The agent session service, as the landing reads a run's session: its owner, its container, and no keys recorded
    (a session stored before they were)."""

    def __init__(self) -> None:
        self.owner = ""

    def get(self, session_id: str):
        return types.SimpleNamespace(
            id=session_id, owner=self.owner, container=None, keys_given=None
        )


@pytest.fixture
def world():
    iam = contract_iam()
    store = MemorySecrets()
    store.values.update({ORG_KEY: VALUE, OTHER_KEY: OTHER_VALUE})
    secrets = wire(Secret([store]), iam)
    history = InMemoryHistory()
    work = WorkService(None, history)
    sessions = Sessions()
    # Any `source_control`: the landing binding is built only with one; this test calls no forge.
    work.set_services(
        IEngine.Services(
            iam=iam, secret=secrets, source_control=object(), agent_session=sessions
        )
    )
    harness = IAMHarness(iam)
    starter = harness.user(
        "ada"
    )  # who started the run: she may use the organisation's key, not OTHER_KEY
    harness.grant(
        starter.id, statement("Allow", ["secret:Use"], [f"abi:secret:secret/{ORG_KEY}"])
    )
    sessions.owner = starter.id
    return types.SimpleNamespace(
        iam=iam,
        secrets=secrets,
        work=work,
        history=history,
        member=harness.user("mia"),
        h=harness,
    )


async def test_a_member_with_no_scan_right_moves_a_task_a_run_on_the_organisation_s_key_worked_on(
    world,
):
    binding = world.work.landing_binding()
    assert binding is not None and binding.scan is not None
    scan = binding.scan("w1", Runs())

    with world.h.as_(world.member):
        # A clean branch: nothing is found, so its pull request opens.
        assert await scan.held(4, ["+ print('hello')"]) == ()
        # A branch that brings the key's value: the key, the commit and the file stop it. Never the value.
        found = await secrets_in_files(
            scan, 4, [("config.py", f"+ KEY = '{VALUE}'")], "abc1234def5678"
        )
    assert found == (SecretFound(ORG_KEY, "abc1234def5678"[:SHORT], "config.py"),)
    assert VALUE not in repr(found)

    # Each scan is kept with the person who moved the task: names only.
    scans = world.history.records
    kept = [attrs for _, action, attrs in scans if action == "scan_branch"]
    assert kept and all(attrs["person"] == world.member.id for attrs in kept)
    assert kept[0]["keys"] == [ORG_KEY] and kept[0]["found"] == []
    assert any(attrs["found"] == [ORG_KEY] for attrs in kept)
    assert not any(VALUE in repr(attrs) for attrs in kept)


def test_a_member_s_own_direct_scan_is_still_refused(world):
    with world.h.as_(world.member), pytest.raises(ResourceNotFoundError):
        world.secrets.scan((ORG_KEY,), ["anything"])


def test_the_work_account_scans_and_never_reads_or_uses_a_secret(world):
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.iam.roles import WORK_ACCOUNT

    with as_service_account(WORK_ACCOUNT):
        assert world.secrets.scan((ORG_KEY,), [VALUE]) == (ORG_KEY,)
        with pytest.raises(PermissionDeniedError):
            world.secrets.get(ORG_KEY)
        assert not world.iam.authorize(
            "secret:Use", f"abi:secret:secret/{ORG_KEY}"
        ).allowed
        assert not world.iam.authorize(
            "secret:Get", f"abi:secret:secret/{ORG_KEY}"
        ).allowed


async def test_a_key_the_run_s_starter_may_not_use_is_never_scanned_for_it(world):
    """A profile slot named a key its starter may not `Use`: its delivery refused it, so no sandbox got it. The landing,
    as the work service, does not scan for it, and does not stop on it: a branch cannot test guesses of its value."""
    scan = world.work.landing_binding().scan("w1", Runs(keys=(ORG_KEY, OTHER_KEY)))

    with world.h.as_(world.member):
        assert await scan.held(4, [f"+ password = '{OTHER_VALUE}'"]) == ()
        assert await scan.held(4, [f"+ KEY = '{VALUE}'"]) == (ORG_KEY,)
    kept = [a for _, action, a in world.history.records if action == "scan_branch"]
    assert all(OTHER_KEY not in attrs["keys"] for attrs in kept)


async def test_with_no_starter_known_a_key_the_mover_may_not_use_stops_the_scan(world):
    """A run with no session: who got its keys is not known. The work service scans no key for a mover who may not use
    it: the scan stops by the key's name, and nothing opens or lands unchecked."""
    scan = world.work.landing_binding().scan("w1", Runs(session_id=None))
    world.work._workspace_name = lambda workspace: (
        None
    )  # this world has no workspace in IAM

    with world.h.as_(world.member), pytest.raises(SecretsUnopened) as stopped:
        await scan.held(4, ["+ print('hello')"])
    assert stopped.value.names == (ORG_KEY,)


async def test_the_keys_a_start_with_no_known_result_recorded_are_scanned_for_any_mover(
    world,
):
    """Its session may run with the keys: they are scanned as they were recorded, also once its person may not use them
    any more (no right is asked), and the mover needs none."""
    scan = world.work.landing_binding().scan("w1", Runs(None, (OTHER_KEY,), "ada"))

    with world.h.as_(world.member):
        assert await scan.held(4, ["+ print('hello')"]) == ()
        assert await scan.held(4, [f"+ password = '{OTHER_VALUE}'"]) == (OTHER_KEY,)


async def test_a_recorded_key_that_is_gone_from_the_secret_service_stops_the_scan(
    world,
):
    scan = world.work.landing_binding().scan("w1", Runs(None, ("DELETED",), "ada"))

    with world.h.as_(world.member), pytest.raises(SecretsUnopened) as stopped:
        await scan.held(4, ["+ print('hello')"])
    assert stopped.value.reasons == {"DELETED": Unopened.REFUSED}


async def test_the_keys_a_start_could_give_are_those_its_person_may_use(world):
    with world.h.as_(world.member):  # whoever calls: the person named is checked
        usable = world.work._usable_at_a_start
        starter = world.work.services.agent_session.owner
        assert usable(starter, None, (ORG_KEY, OTHER_KEY)) == {ORG_KEY}
        assert usable(world.member.id, None, (ORG_KEY, OTHER_KEY)) == set()
