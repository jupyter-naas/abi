"""The landing's secret check is the work service's own: the person who moves the task needs no `secret:Scan`. The scan
runs as the work service's account, which may only scan (no `Get`, no `Use`); the keys are those the task's runs got;
each scan is recorded with the person who moved it; a person's direct scan still needs their own `secret:Scan`."""

import types

import pytest

from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.runs.domain.models import SecretFound
from naas_abi_core.services.work.runs.domain.scan import SHORT, secrets_in_files
from naas_abi_core.services.work.WorkService import WorkService

pytestmark = pytest.mark.anyio

ORG_KEY = "ORGANISATION_MODEL_KEY"
# Built at run time: a value shaped like a key, never one in the source.
VALUE = "-".join(("sk", "test", "4f9c2a7e1b8d6053", "a1b2c3d4e5f60718"))  # noqa: FLY002


class Runs:
    """The record of a project's runs: one run, on the organisation's key, whose session recorded nothing."""

    async def of_project(self, project_id: int):
        return [
            types.SimpleNamespace(
                session_id=None,
                secret_keys=(ORG_KEY,),
                preset=types.SimpleNamespace(provider="claude"),
            )
        ]


@pytest.fixture
def world():
    iam = contract_iam()
    store = MemorySecrets()
    store.values[ORG_KEY] = VALUE
    secrets = wire(Secret([store]), iam)
    history = InMemoryHistory()
    work = WorkService(None, history)
    # Any `source_control`: the landing binding is built only with one; this test calls no forge.
    work.set_services(
        IEngine.Services(iam=iam, secret=secrets, source_control=object())
    )
    harness = IAMHarness(iam)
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
