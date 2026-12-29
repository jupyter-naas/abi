"""`RunSecretKeys`: the keys the runs whose work a branch holds recorded at their start; a run with none recorded has its
profile's, and a profile not read stops the scan by its name."""

import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)
from naas_abi_core.services.work.runs.adapters.secondary.run_secret_keys import (
    RunSecretKeys,
    runs_on,
)
from naas_abi_core.services.work.runs.domain.models import (
    Role,
    Run,
    RunStatus,
    SecretsUnopened,
    Unopened,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def run(
    run_id: str,
    project_id: int,
    provider: str,
    *,
    task_id: int = 1,
    branch: str | None = None,
    base: str | None = None,
    keys: tuple[str, ...] | None = None,
    role: Role = Role.BUILDS,
    person: str | None = None,
) -> Run:
    return dataclasses.replace(
        Run(
            run_id,
            task_id,
            project_id,
            role,
            AgentPreset(provider),
            RunStatus.STOPPED,
            T0,
            "in_progress",
            "build",
        ),
        branch=branch,
        base=base,
        secret_keys=keys,
        person=person,
    )


async def runs_of(*found: Run) -> InMemoryRunRepository:
    runs = InMemoryRunRepository()
    for one in found:
        await runs.save(one)
    return runs


def refusing(profile: str):
    raise AssertionError(f"read profile {profile}")


async def test_a_branch_is_scanned_with_the_keys_its_runs_recorded_and_no_profile_is_read():
    runs = await runs_of(
        run("a", 1, "claude", task_id=1, branch="work/1", keys=("ANTHROPIC_KEY",)),
        run("b", 1, "codex", task_id=1, branch="work/1", keys=("OPENAI_KEY", "")),
        run("c", 1, "pi", task_id=2, branch="work/2", keys=("OTHER_KEY",)),
    )
    keys = RunSecretKeys(runs, lambda provider: provider, refusing)
    assert sorted(await keys(1, "work/1")) == ["ANTHROPIC_KEY", "OPENAI_KEY"]
    assert sorted(await keys(1, "work/2")) == ["OTHER_KEY"]
    assert await keys(1, "work/3") == ()
    assert sorted(await keys(1)) == ["ANTHROPIC_KEY", "OPENAI_KEY", "OTHER_KEY"]


async def test_a_deleted_profile_or_another_member_s_stops_no_other_branch():
    runs = await runs_of(
        run("a", 1, "claude", task_id=1, branch="work/1", keys=("ANTHROPIC_KEY",)),
        # Another member's run, on another task: its profile is not the lander's to read.
        run("b", 1, "private", task_id=2, branch="work/2"),
    )
    keys = RunSecretKeys(
        runs, lambda provider: provider, lambda p: None if p == "private" else {}
    )
    assert await keys(1, "work/1") == ("ANTHROPIC_KEY",)


async def test_a_family_branch_holds_the_work_of_its_subtasks():
    runs = await runs_of(
        run("p", 1, "claude", task_id=1, branch="family/1", keys=("PARENT",)),
        run(
            "s", 1, "claude", task_id=2, branch="work/2", base="family/1", keys=("SUB",)
        ),
        # A subtask of the subtask, and the review of the subtask on its branch.
        run(
            "ss", 1, "claude", task_id=3, branch="work/3", base="work/2", keys=("DEEP",)
        ),
        run(
            "r",
            1,
            "codex",
            task_id=2,
            branch="work/2",
            keys=("REVIEW",),
            role=Role.REVIEWS,
        ),
        run("x", 1, "claude", task_id=4, branch="work/4", base="main", keys=("OTHER",)),
    )
    found = await runs.of_project(1)
    assert sorted(r.id for r in runs_on(found, "family/1")) == ["p", "r", "s", "ss"]
    assert sorted(r.id for r in runs_on(found, "work/2")) == ["r", "s", "ss"]
    keys = RunSecretKeys(runs, lambda provider: provider, refusing)
    assert sorted(await keys(1, "family/1")) == ["DEEP", "PARENT", "REVIEW", "SUB"]


async def test_a_run_with_no_keys_recorded_has_its_profile_s_read_once():
    runs = await runs_of(
        run("a", 1, "claude", branch="work/1"),
        run("b", 1, "claude", branch="work/1"),
        run("c", 1, "codex", branch="work/1", keys=("OPENAI_KEY",)),
    )
    read: list[str] = []

    def secrets_of(profile: str):
        read.append(profile)
        return {"anthropic": "ANTHROPIC_KEY", "gh": "GH_TOKEN"}

    keys = RunSecretKeys(
        runs, lambda provider: {"claude": "claude-code"}.get(provider), secrets_of
    )
    assert sorted(await keys(1, "work/1")) == [
        "ANTHROPIC_KEY",
        "GH_TOKEN",
        "OPENAI_KEY",
    ]
    assert read == ["claude-code"]


async def test_a_profile_not_read_for_a_run_with_no_keys_stops_the_scan_by_its_name():
    runs = await runs_of(
        run("a", 1, "claude", branch="work/1", keys=("KEY",)),
        run("b", 1, "gone", branch="work/1"),
    )
    keys = RunSecretKeys(runs, lambda provider: provider, lambda p: None)
    with pytest.raises(SecretsUnopened) as refused:
        await keys(1, "work/1")
    assert refused.value.reasons == {
        "the secrets of agent profile gone": Unopened.NOT_READ
    }


async def test_the_keys_a_run_s_session_got_stand_for_the_keys_of_its_profile():
    """A run on its person's own login: its session's launches got no organisation key, so its branch is not scanned
    for it (a mover with no right to scan that key moves it all the same). A session that records nothing keeps the
    keys the run's start recorded."""
    on_login = dataclasses.replace(
        run("a", 1, "claude", branch="work/1", keys=("ORG_KEY", "GH_TOKEN")),
        session_id="s-login",
    )
    unrecorded = dataclasses.replace(
        run("b", 1, "claude", task_id=2, branch="work/2", keys=("ORG_KEY",)),
        session_id="s-old",
    )
    runs = await runs_of(on_login, unrecorded)
    given = {"s-login": ("GH_TOKEN",), "s-old": None}
    keys = RunSecretKeys(
        runs, lambda provider: provider, refusing, given=given.__getitem__
    )
    assert await keys(1, "work/1") == ("GH_TOKEN",)
    assert await keys(1, "work/2") == ("ORG_KEY",)


async def test_keys_no_launch_recorded_count_only_for_those_their_starter_may_use():
    """A run whose session recorded no keys: its start's slots count only for those its starter may use (a slot naming
    another key was refused, never sent); with no starter known, a key the mover may not use stops the scan."""
    old = dataclasses.replace(
        run("a", 1, "claude", branch="work/1", keys=("ORG_KEY", "DB_PASSWORD")),
        session_id="s-old",
    )
    no_session = run("b", 1, "claude", task_id=2, branch="work/2", keys=("ORG_KEY",))
    runs = await runs_of(old, no_session)
    asked: list[tuple[str | None, tuple[str, ...]]] = []

    def usable(session_id, keys):
        asked.append((session_id, tuple(keys)))
        if session_id == "s-old":  # its owner may use the organisation's key only
            return tuple(k for k in keys if k == "ORG_KEY"), ()
        return (), tuple(keys)  # no starter known, and the mover may use none

    keys = RunSecretKeys(
        runs,
        lambda provider: provider,
        refusing,
        given=lambda session_id: None,
        usable=usable,
    )
    assert await keys(1, "work/1") == ("ORG_KEY",)
    with pytest.raises(SecretsUnopened) as stopped:
        await keys(1, "work/2")
    assert stopped.value.reasons == {"ORG_KEY": Unopened.NOT_YOURS}
    assert asked == [("s-old", ("ORG_KEY", "DB_PASSWORD")), (None, ("ORG_KEY",))]


def none_usable(session_id, keys):
    """The mover may use no key, and no starter is known."""
    return (), tuple(keys)


async def test_a_run_that_was_given_nothing_adds_no_key_and_reads_no_profile():
    runs = await runs_of(
        run("refused", 1, "claude", branch="work/1", keys=(), person="ada"),
        run("early", 1, "claude", branch="work/1", keys=()),
    )
    keys = RunSecretKeys(
        runs, lambda provider: provider, refusing, usable=lambda *asked: refusing("any")
    )
    assert await keys(1, "work/1") == ()


async def test_the_keys_a_start_with_no_known_result_recorded_need_no_right_of_the_mover():
    runs = await runs_of(
        run("a", 1, "claude", branch="work/1", keys=("ORG_KEY",), person="ada")
    )
    keys = RunSecretKeys(runs, lambda provider: provider, refusing, usable=none_usable)
    assert await keys(1, "work/1") == ("ORG_KEY",)


async def test_a_start_whose_keys_could_not_be_read_is_checked_for_the_mover():
    runs = await runs_of(run("a", 1, "claude", branch="work/1", person="ada"))
    keys = RunSecretKeys(
        runs, lambda provider: provider, lambda p: {"a": "ORG_KEY"}, usable=none_usable
    )
    with pytest.raises(SecretsUnopened) as stopped:
        await keys(1, "work/1")
    assert stopped.value.reasons == {"ORG_KEY": Unopened.NOT_YOURS}


async def test_a_session_that_is_not_read_still_stops_the_scan_whatever_the_run_recorded():
    lost = dataclasses.replace(
        run("a", 1, "claude", branch="work/1", keys=("ORG_KEY",), person="ada"),
        session_id="s-lost",
    )
    keys = RunSecretKeys(
        await runs_of(lost),
        lambda provider: provider,
        refusing,
        given=lambda session_id: None,
        usable=none_usable,
    )
    with pytest.raises(SecretsUnopened) as stopped:
        await keys(1, "work/1")
    assert stopped.value.reasons == {"ORG_KEY": Unopened.NOT_YOURS}


async def test_each_reason_that_stops_the_scan_is_kept_with_its_name():
    runs = await runs_of(
        run("a", 1, "claude", branch="work/1", keys=("OLD_KEY",)),
        run("b", 1, "gone", branch="work/1"),
    )
    keys = RunSecretKeys(
        runs, lambda provider: provider, lambda p: None, usable=none_usable
    )
    with pytest.raises(SecretsUnopened) as stopped:
        await keys(1, "work/1")
    assert stopped.value.reasons == {
        "OLD_KEY": Unopened.NOT_YOURS,
        "the secrets of agent profile gone": Unopened.NOT_READ,
    }
