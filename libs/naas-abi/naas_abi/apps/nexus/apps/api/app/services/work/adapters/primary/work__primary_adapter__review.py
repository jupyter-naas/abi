"""A task's changes and its review rounds over HTTP: routes of ``/api/work``.

Paths (under ``/api/work``):

* ``GET /tasks/{task_id}/changes`` (``since``: a round's number): the task's changes
  on the forge. Its branch at its head against the head of the branch it was cut
  from now (``base_commit``), compared from their merge base as the forge does, or,
  with ``since``, from the head of the task's branch when that round sent the task
  back. Each file gives its path, its old path (a rename), its status, its
  additions and deletions and its patch (a unified diff). Limits: 300 files
  (``truncated``: files are missing, also when the forge cut the list), 256 KiB for
  one file's patch and 2 MiB for all of them. A file over a limit has no patch and
  ``too_large``. A binary file has no patch: ``binary`` when the forge's patch says
  so (Forgejo, GitLab); GitHub gives no patch for it, so it has neither a patch nor
  ``binary``, as a file whose patch GitHub left out. With nothing to show, ``nothing`` says why (``nothing``: no work
  recorded yet; ``landed`` with its ``commit``; ``gone``; ``no_repository``: the
  project has no repository; ``unpushed``: the branch is not on the forge) and
  ``reason`` says it to a reader. The forge is read as the caller: ``work:GetTask``,
  then ``source_control:GetDiff`` on the project's repository (403 without it). A
  ``since`` round with no head, or one whose head the branch no longer holds (it was
  rebased or made again since: the forge keeps the old commits, so a diff from them
  would show the base's changes), is a 422: read the whole diff.
* ``GET /tasks/{task_id}/rounds``: the task's review rounds, oldest first. A round
  is a move back into the task's build column, from a column after it: its number,
  who sent the task back (``by_name``, as the notes name people) and when, the head
  of the task's branch then (null when it was not read) and the round's note with
  its line comments. ``work:GetTask``.
* ``POST /tasks/{task_id}/send-back``: one note (``body`` and ``comments``, each a
  comment on lines of a file of the changes), then a move of the task back to its
  build column, as the workflow says (from a review column: the column that builds
  before it). ``work:AddNote`` and ``work:MoveTask``. A comment with no ``side`` is
  on the new side. With ``idempotency_key``, a repeat of the call writes no second
  note and moves the task at most once; a repeat that did nothing says
  ``repeated``, and announces and records nothing. A repeat whose first call wrote
  its note but not its move makes the move, unless the task changed since.

The rules of the work routes hold (``work__primary_adapter__FastAPI``): off (404)
unless the engine has the service and the caller may use the feature ``work`` in
the task's workspace, which the route reads first; the service checks each action
on the stored task.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI import (  # noqa: E501
    ERRORS,
    TaskId,
    _call,
    _service,
    _stored_task,
    _task,
    _task_changed,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    MAX_ID,
    ChangesResponse,
    NoteResponse,
    RoundList,
    RoundResponse,
    SendBackRequest,
    SentBackResponse,
    TaskResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__people import (  # noqa: E501
    PeopleNames,
    get_people_names,
    named,
)
from naas_abi_core.services.work.WorkPorts import LineComment, SendBack, Work

router = APIRouter(
    dependencies=[Depends(get_current_user_required)], route_class=KernelRoute, responses=ERRORS
)


@router.get(
    "/tasks/{task_id}/changes",
    response_model=ChangesResponse,
    dependencies=[declares("work:GetTask"), declares("source_control:GetDiff")],
)
async def get_changes(
    task_id: int = TaskId,
    since: int | None = Query(default=None, ge=1, le=MAX_ID),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> ChangesResponse:
    await _task(service, user, task_id)
    changes = await _call(service.get_changes, task_id, since)
    return ChangesResponse.model_validate(changes)


@router.get(
    "/tasks/{task_id}/rounds", response_model=RoundList, dependencies=[declares("work:GetTask")]
)
async def list_rounds(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    people: PeopleNames = Depends(get_people_names),
) -> RoundList:
    detail = await _task(service, user, task_id)
    rounds = [RoundResponse.model_validate(r) for r in await _call(service.list_rounds, task_id)]
    notes = [r.note for r in rounds if r.note is not None]
    ids = [r.by_id for r in rounds] + [n.by_id for n in notes]
    names = await people(user, detail.task.workspace_id, ids)
    named_notes = {n.id: n for n in named(notes, names)}
    return RoundList(
        items=[
            r.model_copy(update={"note": named_notes[r.note.id] if r.note else None})
            for r in named(rounds, names)
        ]
    )


@router.post(
    "/tasks/{task_id}/send-back",
    response_model=SentBackResponse,
    dependencies=[declares("work:AddNote"), declares("work:MoveTask")],
)
async def send_back(
    body: SendBackRequest,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    people: PeopleNames = Depends(get_people_names),
) -> SentBackResponse:
    """One note with line comments, then the task back to its build column."""
    detail = await _task(service, user, task_id)
    review = SendBack(
        body=body.body,
        comments=tuple(
            LineComment(
                path=c.path,
                line=c.line,
                commit=c.commit,
                text=c.text,
                body=c.body,
                side=c.side,
                end_line=c.end_line,
            )
            for c in body.comments
        ),
        idempotency_key=body.idempotency_key,
    )
    sent = await _call(service.send_back, task_id, review, stored=_stored_task(service, task_id))
    if not sent.repeated:  # a repeat changed nothing to announce
        await _task_changed(sent.task, "updated", f"Sent back to {sent.task.stage}")
    note = NoteResponse.model_validate(sent.note)
    names = await people(user, detail.task.workspace_id, [note.by_id])
    (note,) = named([note], names)
    return SentBackResponse(
        note=note, task=TaskResponse.model_validate(sent.task), repeated=sent.repeated
    )
