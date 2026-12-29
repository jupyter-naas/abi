"""A coordinator's log as JSON: for the coordinators' operations, the Master, the work API and the board snapshot."""

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorThread,
    LogCounts,
    LogEntry,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import Proposal
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
    MasterView,
    RequestKind,
)

if TYPE_CHECKING:
    from naas_abi_core.services.work.coordinators.domain.threads import ThreadView


def entry_json(entry: LogEntry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "coordinator": {"kind": entry.key.kind.value, "id": entry.key.id},
        "kind": entry.kind.value,
        "text": entry.text,
        "at": entry.at.isoformat(),
        "author": entry.author,
        "recipient": entry.recipient,
        "task_id": entry.task_id,
        # How a `proposal` entry settled its proposal: null for every other entry and a proposal's arrival.
        "settled": None
        if entry.settled is None
        else {
            "proposal_id": entry.settled.proposal_id,
            "how": entry.settled.how,
            "by_work": entry.settled.by_work,
            "rest": entry.settled.rest,
        },
        # A `request` entry's request: its number, its steps as asked, `open` when asked or how it ended, how many
        # steps ran, and its reason (asked) or what came of it. Null for every other entry.
        "request": None
        if entry.request is None
        else {
            "request_id": entry.request.request_id,
            "kind": entry.request.kind,  # `steps`, or `master` for a Master of its own
            "steps": list(entry.request.steps),
            "state": entry.request.state,
            "ran": entry.request.ran,
            "detail": entry.request.detail,
        },
        # A `master` entry's news of the coordinator's Master: the request it was started for, how it fares
        # (`started`, `failed`, `finished`, `idle`, `stopped`, `gone`), its outcome or why. Null otherwise.
        "master": None
        if entry.master is None
        else {
            "request_id": entry.master.request_id,
            "life": entry.master.life,
            "detail": entry.master.detail,
            "by_you": entry.master.by_you,
        },
        # The thread whose log it belongs to: null for the main chat.
        "thread_id": entry.thread_id,
        # A `thread` entry of the main chat: the thread's id and title, `opened`, `wrapped_up` or `closed`, who did
        # it, the wrap-up's summary, and whether it was my own doing. Null for every other entry.
        "thread": None
        if entry.thread is None
        else {
            "thread_id": entry.thread.thread_id,
            "event": entry.thread.event.value,
            "title": entry.thread.title,
            "by": entry.thread.by,
            "summary": entry.thread.summary,
            "by_you": entry.thread.by_you,
        },
        # A `lost` entry's agent session, whose conversation was lost: its sandbox is `replaced` (it is gone, and the
        # session is closed) or `kept` (the session is stopped, for its person to close). Null for every other entry.
        "lost": None
        if entry.lost is None
        else {
            "session_id": entry.lost.session_id,
            "replaced": entry.lost.replaced,
        },
    }


def counts_json(counts: LogCounts) -> dict[str, int]:
    return {
        "unread": counts.unread,
        "escalations": counts.escalations,
        "open_items": counts.open_items,
        "proposals": counts.proposals,  # open ones, for it to settle
        "requests": counts.requests,  # open ones, for the owner to settle
        "thread_unread": counts.thread_unread,  # what I haven't read in its threads
    }


def thread_json(view: "ThreadView") -> dict[str, Any]:
    """A thread as the work API, the board and the coordinators' operations show it: who opened it, its projects (by id
    and name), the tasks it follows, its status, what I haven't read in it, and its agent's run (`live`: running,
    `starting`, `idle`: asleep until written to, or `failed` with its `error` (its start failed, or its session stopped on an error); an `error` with `stop_unanswered` is a stop
    the agent session service didn't answer, its session perhaps still open, no failed start)."""
    thread: CoordinatorThread = view.thread
    run = view.run
    status = (
        "starting"
        if run.starting
        else "live"
        if run.live
        else "failed"
        if run.failed or run.stopped
        else "idle"
    )
    return {
        "id": thread.id,
        "coordinator": {"kind": thread.key.kind.value, "id": thread.key.id},
        "title": thread.title,
        "status": thread.status.value,
        "opened_by": {
            "name": thread.opener.name,
            "principal_id": thread.opener.principal_id,
            "coordinator": thread.opener.coordinator,
        },
        "projects": [
            {"id": p.id, "name": p.name, "workspace": p.workspace}
            for p in view.projects
        ],
        "tasks": list(thread.tasks),
        "summary": thread.summary,
        "opened_at": thread.opened_at.isoformat(),
        "updated_at": thread.updated_at.isoformat(),
        "ended_at": thread.ended_at.isoformat() if thread.ended_at else None,
        "unread": view.tally.unread,
        "agent": {
            "status": status,
            "session_id": run.session_id,
            "error": run.error,
            "stop_unanswered": run.stop_unanswered,
        },
    }


def proposal_json(proposal: Proposal) -> dict[str, Any]:
    """A task an agent filed for its project's coordinator, open or settled."""
    return {
        "id": proposal.id,
        "project_id": proposal.project_id,
        "origin_id": proposal.origin_id,
        "by": proposal.by,
        "title": proposal.title,
        "description": proposal.description,
        "at": proposal.at.isoformat(),
        "state": proposal.state.value,
        "settled_at": proposal.settled_at.isoformat() if proposal.settled_at else None,
        "task_id": proposal.task_id,
        "reason": proposal.reason,
        "by_work": proposal.by_work,
    }


def request_json(request: CoordinatorRequest) -> dict[str, Any]:
    """What a coordinator asked the owner for, open or settled. Each step as asked (`move:done`) and as it reads
    ("move it to Done"). `kind`: `steps`, or `master` for a Master of its own, with no steps and a task only when it
    names one. `thread_id`: the thread of the coordinator that asked it, null for its main session."""
    return {
        "id": request.id,
        "kind": request.kind.value,
        "coordinator": {"kind": request.key.kind.value, "id": request.key.id},
        "task_id": request.task_id,
        "steps": [{"step": str(step), "says": step.words} for step in request.steps],
        "says": request.says,
        "reason": request.reason,
        "at": request.at.isoformat(),
        "stage": request.stage,
        "state": request.state.value,
        "settled_at": request.settled_at.isoformat() if request.settled_at else None,
        "outcome": request.outcome,
        "ran": request.ran,
        "thread_id": request.thread_id,
    }


def master_view_json(view: MasterView) -> dict:
    """A coordinator's Master, as `coordinator_master_status` reads it."""
    return {
        "request_id": view.request_id,
        "live": view.live,
        "starting": view.starting,
        "session_id": view.session_id,
        "started_at": view.started_at.isoformat() if view.started_at else None,
        "ended": view.ended,
        "outcome": view.outcome,
        "error": view.error,
    }


# A coordinator's count of open requests, as one user may read it: those on the tasks they keep.
Asked = Mapping[tuple[str, int | str], int]


def request_kept(
    request: dict[str, Any], admin: bool, keeps: Callable[[int], bool]
) -> bool:
    """Whether an open request (as `request_json` gives it) is its reader's to settle: one for a Master is
    the organisation's, every admin's, whatever its coordinator or task, as only admins settle it and the board's `master`
    lists every coordinator's Master to every admin; one of steps is its task's people's, those `keeps` says yes to."""
    if request["kind"] == RequestKind.MASTER.value:
        return admin
    return request["task_id"] is not None and keeps(request["task_id"])


def asked_counts(
    requests: Iterable[dict[str, Any]], admin: bool, keeps: Callable[[int], bool]
) -> Counter[tuple[str, int | str]]:
    """How many open requests (as `request_json` gives them) its reader keeps (`request_kept`) each coordinator holds."""
    return Counter(
        (r["coordinator"]["kind"], r["coordinator"]["id"])
        for r in requests
        if request_kept(r, admin, keeps)
    )


def counts_seen(
    counts: dict[str, int], kind: str, coordinator_id: int | str, asked: Asked | None
) -> dict[str, int]:
    """A coordinator's counts with its open requests narrowed to `asked` (None: every one)."""
    return (
        counts
        if asked is None
        else {**counts, "requests": asked.get((kind, coordinator_id), 0)}
    )
