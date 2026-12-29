"""The keys of the secrets given to the agents whose work a branch holds, for the secret scan (`SecretServiceScan`'s
`keys`).

A run's agent session gets the secrets of its `agent_session` profile: the key named in each of the profile's secret
slots, but the one a person's own login replaces. Each launch of its agent records the names it gave on the session
(`Session.keys_given`, read by `given`): the scan takes those, so a run on its person's login is never scanned for the
organisation's key its sandbox never got. A launch records only the keys the session's owner may `Use`, before it sends
anything: a key the delivery refuses never reaches the record. Where the session records none (stored before, read in
another process, or not read), the names its start recorded on the run (`Run.secret_keys`: each slot of its profile)
count only for those its starter may `Use` (`usable`): a slot naming a key they may not use was refused, never sent.
Names only, never a value. So the scan of a branch, the work service's own check, uses only keys that the people who
started its runs could hand to a sandbox, and a profile deleted later, or a profile of another member, stops nothing.

**A run with no session** does not prove that no key was given. The run says it (`Run.secret_keys`, `Run.person`):

- `()`: nothing was given. Its start was refused, or no start call was made (yet). It adds no key.
- Its person, with keys: the result of its start is not known (a timeout, a restart in the middle), and a sandbox may
  hold the keys that person could use just before the start call. They are scanned as they were recorded, whoever moves
  the task and whatever changed since (a right lost, a profile edited or deleted).
- Any other (its keys could not be read, or it was stored before they were recorded): as for a starter not known.

**A starter not known** (that run with no session, or a session that is not read): its keys are checked for the person
who moves the task instead; a key they may not use either stops the scan by its name (`Unopened.NOT_YOURS`), as nothing
lands unchecked and the work service scans no key for someone who could not use it.

**The runs a branch holds the work of.** The runs of each task whose runs worked on the branch (`Run.branch`), with
the runs of its subtasks: a run cut from a branch of that set (`Run.base`) brings its own branch into it, as a subtask
lands onto its family branch. Without a branch (the git lander, which is not composed), every run of the project
counts.

**A run with no keys recorded** (started before they were, or a start that could not read them) has the keys of its
profile as it is now, read as the caller (in a worker thread, inside the workspace's IAM container). A profile that is
not read (gone, or not the caller's to read) stops the scan by its name (`Unopened.NOT_READ`): the secrets it gave are
not known, and nothing lands unchecked. To recover, someone who may read the profile retries, or an admin makes a
profile of that id again with the same secret slots.

Not here: the bot token of a forge that mints no repository token (`coding_environment`'s `token_secret`), which a
run's sandbox gets as its git credential.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence

from naas_abi_core.services.work.runs.domain.models import (
    Run,
    SecretsUnopened,
    Unopened,
)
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
        usable: Callable[
            [str | None, Sequence[str]], tuple[Sequence[str], Sequence[str]]
        ]
        | None = None,
    ) -> None:
        """`profile_of`: the profile a run's provider names. `secrets_of(profile)`: the profile's secret slots (slot to
        key), read as the caller from a worker thread; None when the profile is not read. Read only for a run that
        recorded no keys. `given(session_id)`: the key names its session's launches got, from a worker thread; None
        when not recorded. `usable(session_id, keys)`, from a worker thread, for keys a session did not record: those
        to scan (its starter may `Use` them; with no starter known, the caller may) and those that stop the scan (no
        starter known, and the caller may not use them). None: every key counts (no secret service to ask)."""
        self._runs = runs
        self._profile_of = profile_of
        self._secrets_of = secrets_of
        self._given = given
        self._usable = usable

    async def __call__(
        self, project_id: int, branch: str | None = None
    ) -> Sequence[str]:
        runs = await self._runs.of_project(project_id)
        if branch is not None:
            runs = runs_on(runs, branch)
        keys: list[str] = []
        stops: dict[str, Unopened] = {}
        # Keys no launch recorded, by the session that may have got them (None: no session).
        unrecorded: dict[str | None, list[str]] = {}
        profiles: dict[str, Mapping[str, str] | None] = {}
        for run in runs:
            got = (
                await asyncio.to_thread(self._given, run.session_id)
                if self._given is not None and run.session_id
                else None
            )
            if got is not None:
                keys.extend(
                    got
                )  # recorded by its launches: only keys its owner may use
                continue
            if not run.session_id and run.secret_keys is not None:
                if not run.secret_keys or run.person is not None:
                    keys.extend(run.secret_keys)  # what its start could have given
                    continue
            if run.secret_keys is not None:
                slots: Sequence[str] = run.secret_keys
            else:
                profile = self._profile_of(run.preset.provider)
                if profile not in profiles:
                    profiles[profile] = await asyncio.to_thread(
                        self._secrets_of, profile
                    )
                read = profiles[profile]
                if read is None:
                    stops[unread(profile)] = Unopened.NOT_READ
                    continue
                slots = [key for key in read.values() if key]
            unrecorded.setdefault(run.session_id or None, []).extend(slots)
        for session_id, slots in unrecorded.items():
            wanted = tuple(dict.fromkeys(key for key in slots if key))
            if self._usable is None:
                keys.extend(wanted)
                continue
            scanned, stopped = await asyncio.to_thread(self._usable, session_id, wanted)
            keys.extend(scanned)
            stops.update(dict.fromkeys(stopped, Unopened.NOT_YOURS))
        if stops:
            raise SecretsUnopened(stops)
        return tuple(dict.fromkeys(key for key in keys if key))
