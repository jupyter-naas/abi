"""The runs of tasks, in the work service's documents.

`runs/<run>`, in its task's project partition, saved by CAS on the version it was read at (0: create-only). A run
written with a stage change of its task has the id `<task>:<card version>:<op>:run` (`op_document_id`), holds `op` and
`task_version`, and is not `real` until its task's card is saved: the stage engine applies the rule for readers
(`is_real_run`). Runs are read by task or by project: never every run of the platform.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import Any

from naas_abi_core.services.document.DocumentPort import (
    MAX_IN_VALUES,
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    Caller,
    Kept,
    Origin,
    PlaceWait,
    Role,
    Run,
    RunChanged,
    RunEnd,
    RunStatus,
    StopDue,
    StopKind,
    Tell,
    TellKind,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

RUNS = Collection(
    "runs",
    "project",
    (
        FieldSpec(name="task", type="int", indexed=True),
        FieldSpec(name="live", type="bool", indexed=True),
        FieldSpec(name="started_at", type="datetime", indexed=True),
        FieldSpec(name="op", type="string", indexed=True),
    ),
)


def run_data(run: Run) -> dict[str, Value]:
    return {
        "task": run.task_id,
        "role": run.role.value,
        "provider": run.preset.provider,
        "model": run.preset.model,
        "effort": run.preset.effort,
        "status": run.status.value,
        "live": run.live,
        "started_at": run.started_at,
        "column": run.column,
        "agent": run.agent,
        "branch": run.branch,
        "error": run.error,
        "origin": run.origin.value,
        "session_id": run.session_id,
        "ended_at": run.ended_at,
        "end_reason": run.end_reason,
        "base": run.base,
        "base_remote": run.base_remote,
        "secret_keys": list(run.secret_keys) if run.secret_keys is not None else None,
        "person": run.person,
        "cloned": run.cloned,
        "asked_at": run.asked_at,
        "reminded_at": run.reminded_at,
        "stop_due": run.stop_due.reason if run.stop_due else None,
        "stop_kind": run.stop_due.kind.value if run.stop_due else None,
        "stop_stamp": run.stop_due.stamp if run.stop_due else None,
        "op": run.op,
        "task_version": run.task_version,
        "real": run.real,
        "wait": _wait_data(run.wait),
        "closed_at": run.closed_at,
        "kept": run.kept.value if run.kept else None,
        "left_at": run.left_at,
        "stripped": run.stripped,
        "saved": run.saved,
        "not_taken": run.not_taken,
    }


def _wait_data(wait: PlaceWait | None) -> Value:
    if wait is None:
        return None
    tell, end = wait.tell, wait.end
    return {
        "since": wait.since,
        "stage": wait.stage,
        "entry": wait.entry,
        "ahead": wait.ahead,
        "calling": wait.calling,
        "tell": {
            "kind": tell.kind.value,
            "stage": tell.stage,
            "previous": tell.previous,
            "since": tell.since,
        }
        if tell is not None
        else None,
        "end": {**dataclasses.asdict(end), "status": end.status.value}
        if end is not None
        else None,
        "asker": {**dataclasses.asdict(wait.asker), "logins": list(wait.asker.logins)}
        if wait.asker is not None
        else None,
        "caller": dataclasses.asdict(wait.caller) if wait.caller is not None else None,
    }


def _caller(data: Any) -> Caller | None:
    """None, not known, for anything but the two fields as they were written: a limit that can't be read is never
    read as no limit."""
    if not isinstance(data, dict) or set(data) != {"account", "name"}:
        return None
    account, name = data["account"], data["name"]
    if account is None and name is None:
        return Caller()
    if not isinstance(account, str) or not account:
        return None
    return Caller(account, name) if name is None or isinstance(name, str) else None


def _wait(data: dict[str, Any] | None) -> PlaceWait | None:
    """None also in a run stored before the field."""
    if data is None:
        return None
    tell, end, asker = data["tell"], data["end"], data["asker"]
    return PlaceWait(
        data["since"],
        data["stage"],
        data["entry"],
        data["ahead"],
        data["calling"],
        Tell(TellKind(tell["kind"]), tell["stage"], tell["previous"], tell["since"])
        if tell is not None
        else None,
        RunEnd(**{**end, "status": RunStatus(end["status"])})
        if end is not None
        else None,
        Asker(**{**asker, "logins": tuple(asker["logins"])})
        if asker is not None
        else None,
        _caller(data.get("caller")),
    )


def run_of(stored: Stored) -> Run:
    data: dict[str, Any] = stored.data
    return Run(
        stored.id,
        data["task"],
        data["project"],
        Role(data["role"]),
        AgentPreset(data["provider"], data["model"], data["effort"]),
        RunStatus(data["status"]),
        data["started_at"],
        data["column"],
        data["agent"],
        branch=data["branch"],
        error=data["error"],
        origin=Origin(data["origin"]),
        session_id=data["session_id"],
        ended_at=data["ended_at"],
        end_reason=data["end_reason"],
        base=data["base"],
        base_remote=data["base_remote"],
        secret_keys=tuple(data["secret_keys"])
        if data.get("secret_keys") is not None
        else None,
        person=data.get("person"),
        cloned=data.get("cloned"),
        closed_at=data.get("closed_at"),
        kept=Kept(kept) if (kept := data.get("kept")) else None,
        left_at=data.get("left_at"),
        stripped=bool(data.get("stripped")),
        saved=data.get("saved"),
        not_taken=data.get("not_taken"),
        asked_at=data["asked_at"],
        reminded_at=data["reminded_at"],
        stop_due=_stop_due(data),
        op=data["op"],
        task_version=data["task_version"],
        real=data["real"],
        wait=_wait(data.get("wait")),
        version=stored.version,
    )


def _stop_due(data: dict[str, Any]) -> StopDue | None:
    """None also in a run stored before the field."""
    reason = data.get("stop_due")
    if reason is None:
        return None
    return StopDue(
        StopKind(data.get("stop_kind") or StopKind.COLUMN),
        reason,
        data.get("stop_stamp") or "",
    )


class DocumentRunRepository:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def save(self, run: Run) -> Run:
        try:
            version = await self._store.put(
                RUNS,
                run.id,
                Partition.project(run.project_id),
                run_data(run),
                if_version=run.version,
            )
        except VersionConflict as conflict:
            raise RunChanged(
                f"The session {run.id} was saved since it was read."
            ) from conflict
        return dataclasses.replace(run, version=version)

    async def get(self, run_id: str) -> Run | None:
        stored = await self._store.get(RUNS, run_id)
        return run_of(stored) if stored is not None else None

    async def delete(self, run_id: str) -> None:
        await self._store.delete(RUNS, run_id)

    async def of_task(self, task_id: int) -> list[Run]:
        return _newest_first(await self._store.all(RUNS, [("task", "eq", task_id)]))

    async def of_tasks(self, task_ids: Iterable[int]) -> list[Run]:
        wanted = sorted(set(task_ids))
        found: list[Stored] = []
        for start in range(0, len(wanted), MAX_IN_VALUES):
            chunk: list[Value] = list(wanted[start : start + MAX_IN_VALUES])
            found += await self._store.all(RUNS, [("task", "in", chunk)])
        return _newest_first(found)

    async def of_project(self, project_id: int) -> list[Run]:
        return _newest_first(
            await self._store.all(RUNS, [("project", "eq", project_id)])
        )

    async def live_of_project(self, project_id: int) -> list[Run]:
        return _newest_first(
            await self._store.all(
                RUNS, [("project", "eq", project_id), ("live", "eq", True)]
            )
        )


def _newest_first(found: Iterable[Stored]) -> list[Run]:
    return sorted(
        (run_of(stored) for stored in found),
        key=lambda r: (r.started_at, r.id),
        reverse=True,
    )
