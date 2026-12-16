"""The keys of the secrets given to the agents whose work a branch holds, for the secret scan (`SecretServiceScan`'s
`keys`).

A run's agent session gets the secrets of its `agent_session` profile: the key named in each of the profile's secret
slots, but the one a person's own login replaces. Each launch of its agent records the names it gave on the session
(`Session.keys_given`, read by `given`): the scan takes those, so a run on its person's login is never scanned for the
organisation's key its sandbox never got. Where the session records none (stored before, read in another process, or
not read), the names its start recorded on the run (`Run.secret_keys`: each slot of its profile) stand. Names only,
never a value. So the scan of a branch uses the keys its own runs recorded, and a profile deleted later, or a profile
of another member, stops nothing.

**The runs a branch holds the work of.** The runs of each task whose runs worked on the branch (`Run.branch`), with
the runs of its subtasks: a run cut from a branch of that set (`Run.base`) brings its own branch into it, as a subtask
lands onto its family branch. Without a branch (the git lander, which is not composed), every run of the project
counts.

**A run with no keys recorded** (started before they were, or a start that could not read them) has the keys of its
profile as it is now, read as the caller (in a worker thread, inside the workspace's IAM container). A profile that is
not read (gone, or not the caller's to read) stops the scan by its name (`SecretsUnopened`): the secrets it gave are
not known, and nothing lands unchecked. To recover, someone who may read the profile retries, or an admin makes a
profile of that id again with the same secret slots.

Not here: the bot token of a forge that mints no repository token (`coding_environment`'s `token_secret`), which a
run's sandbox gets as its git credential.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence

from naas_abi_core.services.work.runs.domain.models import Run, SecretsUnopened
from naas_abi_core.services.work.runs.ports import RunRepository


def unread(profile: str) -> str:
    """How the scan's refusal names the secrets of a profile it could not read."""
    return f"the secrets of agent profile {profile}"


def runs_on(runs: Iterable[Run], branch: str) -> list[Run]:
    """The runs whose work `branch` holds: those of each task with a run on it, and of the tasks cut from those."""
    runs = list(runs)
    branches, tasks = {branch}, set[int]()
    grew = True
    while grew:
        grew = False
        for run in runs:
            if run.task_id in tasks:
                continue
            if run.branch in branches or (
                run.base is not None and run.base in branches
            ):
                tasks.add(run.task_id)
                grew = True
        for run in runs:
            if (
                run.task_id in tasks
                and run.branch is not None
                and run.branch not in branches
            ):
                branches.add(run.branch)
                grew = True
    return [run for run in runs if run.task_id in tasks]


class RunSecretKeys:
    def __init__(
        self,
        runs: RunRepository,
        profile_of: Callable[[str], str],
        secrets_of: Callable[[str], Mapping[str, str] | None],
        given: Callable[[str], Sequence[str] | None] | None = None,
    ) -> None:
        """`profile_of`: the profile a run's provider names. `secrets_of(profile)`: the profile's secret slots (slot to
        key), read as the caller from a worker thread; None when the profile is not read. Read only for a run that
        recorded no keys. `given(session_id)`: the key names its session's launches got, from a worker thread; None
        when not recorded."""
        self._runs = runs
        self._profile_of = profile_of
        self._secrets_of = secrets_of
        self._given = given

    async def __call__(
        self, project_id: int, branch: str | None = None
    ) -> Sequence[str]:
        runs = await self._runs.of_project(project_id)
        if branch is not None:
            runs = runs_on(runs, branch)
        keys: list[str] = []
        unknown: set[str] = set()
        for run in runs:
            got = (
                await asyncio.to_thread(self._given, run.session_id)
                if self._given is not None and run.session_id
                else None
            )
            if got is not None:
                keys.extend(got)
            elif run.secret_keys is not None:
                keys.extend(run.secret_keys)
            else:
                unknown.add(self._profile_of(run.preset.provider))
        refused: list[str] = []
        for profile in sorted(unknown):
            slots = await asyncio.to_thread(self._secrets_of, profile)
            if slots is None:
                refused.append(unread(profile))
            else:
                keys.extend(key for key in slots.values() if key)
        if refused:
            raise SecretsUnopened(tuple(refused))
        return tuple(dict.fromkeys(key for key in keys if key))
