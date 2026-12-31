import base64
import binascii
import dataclasses
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

from naas_abi_core.services.work.board.domain.board import Entering, TaskBoard
from naas_abi_core.services.work.board.domain.comes_after import after_json, links_seen
from naas_abi_core.services.work.board.domain.comments import line_comments
from naas_abi_core.services.work.board.domain.files import (
    MAX_CHUNK,
    clean_content_type,
    clean_name,
)
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    Attached,
    Ballot,
    By,
    InvalidTask,
    LineComment,
    StagedFile,
    Taken,
    Task,
    TaskError,
    TaskFile,
    TaskWork,
    Workflow,
)
from naas_abi_core.services.work.board.domain.plan import parse_plan
from naas_abi_core.services.work.board.domain.secret_guard import check_no_secret
from naas_abi_core.services.work.board.domain.subtasks import release
from naas_abi_core.services.work.board.domain.uploads import AgentUploads
from naas_abi_core.services.work.board.domain.workflow import (
    agent_may_choose,
    approved,
    check_agent_land,
    hold_reason,
    landing_columns,
    split_columns,
)
from naas_abi_core.services.work.board.ports import (
    Landings,
    LandingStatus,
    ProjectSecrets,
    TaskSecrets,
)

if TYPE_CHECKING:
    from naas_abi_core.services.work.board.domain.task_order import TaskOrder

OPS = (
    "show, describe, summary, move, note, note_to, note_at, approve, land, split, add_subtask, create_task, family, files, "
    "upload_start, upload_chunk, upload_finish, workflow, secrets or secret_values"
)
SHA256 = re.compile(r"[0-9a-f]{64}")
LANDING_AGENTS = "Landing agents get no secrets."


# Where a move of an agent went from and to, in the answer of `AgentTaskOps.handle`: for the move's record alone.
MOVED_ALONG = "moved_along"


class AgentTaskOps:
    """What `work task` may do for the agent that runs it. Writes reach the task linked to that agent; it may read
    any task of the same project, and its task's family. A subtask's session may also add notes to its siblings and its
    parent (`note_to`): notes marked as coming from its task, which never count toward their gates. It may also add
    a sibling to its parent's family (`add_subtask`). Any agent may add a task to its project's Incoming
    (`create_task`), where it waits for you: its only write outside its task and its family. A description, summary, note or plan holding the value of a
    secret of the task's project is refused, naming the secret, as is a file it attaches: your own writes from the board's pages aren't checked."""

    def __init__(
        self,
        board: TaskBoard,
        landings: Landings,
        work: LandingStatus | None = None,
        secrets: ProjectSecrets | None = None,
        task_secrets: TaskSecrets | None = None,
        uploads: AgentUploads | None = None,
        heads: Callable[[int, str], None] | None = None,
        order: "TaskOrder | None" = None,
        default_branches: Callable[[int], Awaitable[str | None]] | None = None,
    ) -> None:
        """`work` says where tasks' work stands (branch, landing): without it, `show` and `family` say nothing of it.
         Without `secrets`, nothing is checked for a secret's value. `task_secrets` are what `work secret` hands out
        : without them, it is refused. `uploads` take the files agents attach: without them, attaching is
         refused. `heads` is told
         the commit an agent's move comes from, with its task: a send-back records it as the round's head. It is
         told an empty one when the move was refused or moved nothing, to take the first back. `order` keeps the links of
         tasks that come after other tasks: an agent sees its task's links, those to another project's tasks by
         number, kind and whether they landed alone, and reads its own project's tasks only. `default_branches`
         gives a project's default branch by its id, where its tasks with no branch chosen land: without them,
         or None, the remote's default, which the build reads when it starts."""
        self._order = order
        self._default_branches = default_branches
        self._heads = heads
        self._uploads = uploads
        self._board = board
        self._landings = landings
        self._work = work
        self._secrets = secrets
        self._task_secrets = task_secrets

    async def handle(
        self,
        session_id: str,
        op: str,
        args: dict[str, Any],
        *,
        entering: Entering | None = None,
    ) -> dict[str, Any]:
        """Runs `op` for the agent session `session_id`, whose task is the one linked to it. `entering` is asked before
        a move or an approval takes the task into another column (see `TaskBoard.agent_take`)."""
        agent = AgentLink(session_id)
        taken: dict[str, Any] = {}
        match op:
            case "show":
                if args.get("id") is not None:
                    return await self._other(agent, args["id"])
            case "family":
                return await self._family(agent)
            case "files":
                # The task linked to the agent, and no other: it takes no task number.
                task, files = await self._board.agent_files(agent)
                return {"id": task.id, "files": [_file(f) for f in files]}
            case "file":
                return await self._chunk(agent, args)
            case "upload_start":
                upload = await self._attaching().start(
                    agent, _declared(args.get("files"))
                )
                return {"id": upload.task_id, "upload": upload.id, "chunk": MAX_CHUNK}
            case "upload_chunk":
                return await self._upload_chunk(agent, args)
            case "upload_finish":
                upload_id = args.get("upload")
                if not isinstance(upload_id, str):
                    raise InvalidTask("upload_finish takes the upload's id.")
                attached = await self._attaching().finish(agent, upload_id)
                return {
                    "id": attached[0].file.task_id,
                    "files": [_attached(a) for a in attached],
                }
            case "secrets":
                task, secrets = await self._secret_task(agent)
                listed = await secrets.available(task.project_id)
                return {
                    "id": task.id,
                    "secrets": [
                        {"name": s.name, "level": s.level, "description": s.description}
                        for s in listed
                    ],
                }
            case "secret_values":
                return await self._secret_values(agent, args.get("names"))
            case "describe":
                description = args.get("description")
                if not isinstance(description, str):
                    raise InvalidTask("describe needs the new description.")
                await self._no_secret(agent, "description", description)
                await self._board.agent_describe(agent, description)
            case "summary":
                text = args.get("text")
                if not isinstance(text, str):
                    raise InvalidTask("summary needs the summary's text.")
                await self._no_secret(agent, "summary", text)
                await self._board.agent_summarize(agent, text)
            case "workflow":
                name = args.get("name")
                if name is None:
                    return await self._workflows(agent)
                if not isinstance(name, str) or not name.strip():
                    raise InvalidTask(
                        "workflow takes the name or number of the workflow to follow, or nothing to list them."
                    )
                before = await self._board.task_of_agent(agent)
                await self._board.agent_workflow(
                    agent, await self._workflow_named(name)
                )
                changed = (
                    await self._board.task_of_agent(agent)
                ).workflow_id != before.workflow_id
                taken = {"changed": changed}
            case "move":
                stage = args.get("stage")
                if not isinstance(stage, str):
                    raise InvalidTask("move needs the column to move the task to.")
                # Told before the move, which the listeners hear as it happens; taken back ("") when it moved nothing.
                offered = None
                heads = self._heads
                if heads is not None and isinstance(args.get("head"), str):
                    offered = (await self._board.task_of_agent(agent)).id
                    heads(offered, args["head"])
                try:
                    taken = await self._taken(
                        await self._board.agent_take(agent, stage, entering)
                    )
                except BaseException:
                    if heads is not None and offered is not None:
                        heads(offered, "")
                    raise
                if heads is not None and offered is not None and not taken["moved"]:
                    heads(offered, "")
            case "note":
                body = args.get("body")
                if not isinstance(body, str):
                    raise InvalidTask("note needs the note's text.")
                await self._no_secret(agent, "note", body)
                await self._board.agent_note(agent, body)
            case "note_to":
                task_id, body = args.get("task"), args.get("body")
                if not isinstance(task_id, int) or isinstance(task_id, bool):
                    raise InvalidTask(
                        "note_to needs the number of the task to add the note to."
                    )
                if not isinstance(body, str):
                    raise InvalidTask("note_to needs the note's text.")
                await self._no_secret(agent, "note", body)
                return {
                    "id": (
                        await self._board.agent_note_to(agent, task_id, body)
                    ).task_id
                }
            case "note_at":
                await self._note_at(agent, args.get("comment"))
            case "approve":
                taken = await self._taken(
                    await self._board.agent_take(agent, entering=entering)
                )
            case "land":
                task = await self._board.task_for_agent(agent)
                check_agent_land(await self._board.workflow_of(task), task.stage)
                await self._landings.land(task.id, agent)
            case "split":
                taken = {"kept": await self._split(agent, args.get("plan"))}
            case "add_subtask":
                return await self._add_subtask(agent, args)
            case "create_task":
                return await self._create_task(agent, args)
            case _:
                raise InvalidTask(f"Unknown command {op!r}; use {OPS}.")
        task = await self._board.task_of_agent(agent)
        notes = await self._board.notes(task.id)
        workflow = await self._board.workflow_of(task)
        return {
            **await self._task_json(task),
            "label": workflow.label(task.stage),
            "approved": approved(task, notes),
            **_moves(workflow, task.stage),
            # Why the work service moves it on no more (approving a held task leaves it where it is), or None.
            "held": hold_reason(task, workflow),
            **taken,
        }

    async def _note_at(self, agent: AgentLink, comment: Any) -> None:
        """A note holding one comment on code lines, as the agent's tools worked it out from the task's checkout: refused
        for a task that has none yet, and for lines or a comment holding a secret's value."""
        if not isinstance(comment, Mapping):
            raise InvalidTask(
                "note_at needs the comment: its path, lines, commit, quoted text and body."
            )
        [anchored] = line_comments([comment])
        task = await self._board.task_of_agent(agent)
        if self._work is not None:
            work = (await self._of([task], await self._board.workflows_of([task])))[
                task.id
            ]
            if (
                work.branch is None
                and task.started_at is None
                and not (await self._board.view(task.id)).effective_family_branch
            ):
                raise InvalidTask(
                    f"#{task.id} has no checkout yet: its build hasn't started, so there are no changes to comment on. "
                    "`task_note` without `at` adds a note."
                )
        # Every field the comment stores: a file named after a secret's value would otherwise get past the guard.
        await self._no_secret(
            agent,
            "note",
            f"{anchored.path}\n{anchored.commit}\n{anchored.text}\n{anchored.body}",
        )
        await self._board.agent_note(agent, "", [anchored])

    async def _workflows(self, agent: AgentLink) -> dict[str, Any]:
        """The saved workflows, the one the agent's task follows marked, and whether it can still change."""
        task = await self._board.task_of_agent(agent)
        current = await self._board.workflow_of(task)
        workflows = await self._board.workflows()
        by_id = {workflow.id: workflow for workflow in workflows}
        return {
            "id": task.id,
            "workflow": {"id": current.id, "name": current.name},
            "fixed": await self._board.fixed(task),
            "workflows": [
                {
                    "id": workflow.id,
                    "name": workflow.name,
                    "columns": [
                        {"id": column.id, "label": column.label}
                        for column in workflow.columns
                    ],
                    "splits": by_id.get(workflow.subtasks or -1) is not None
                    and any(c.split for c in workflow.columns),
                    "current": workflow.id == current.id,
                    # False: agents land its tasks alone, so only a person chooses it, for a task they make.
                    "choosable": agent_may_choose(current, workflow),
                }
                for workflow in workflows
            ],
        }

    async def _workflow_named(self, name: str) -> int:
        """The saved workflow `name` means: its name, ignoring case, or its number."""
        wanted = name.strip()
        workflows = await self._board.workflows()
        named = [w for w in workflows if w.name.casefold() == wanted.casefold()]
        if not named and wanted.isdigit():
            named = [w for w in workflows if w.id == int(wanted)]
        if not named:
            raise InvalidTask(
                f"There is no workflow called {wanted!r}: `task_workflow` lists them."
            )
        if len(named) > 1:
            ids = ", ".join(str(w.id) for w in named)
            raise InvalidTask(
                f"More than one workflow is called {wanted!r}: run `task_workflow` with the number of the one you mean ({ids})."
            )
        return named[0].id

    async def _no_secret(self, agent: AgentLink, what: str, text: str) -> None:
        """Refuses `text` when it holds the value of a secret the agent's task's project gives its agents."""
        if self._secrets is None:
            return
        task = await self._board.task_of_agent(agent)
        check_no_secret(what, text, await self._secrets.masks(task.project_id))

    async def _taken(self, taken: Taken) -> dict[str, Any]:
        """What a move or an approval did: whether the task left its column, whether it recorded an approval, and for a
        vote that moved nothing yet, where the votes stand. A move also says from where and to where (`MOVED_ALONG`),
        for its record: `WorkService.agent_task` takes it out of the agent's answer."""
        ballot = taken.ballot
        vote = None
        if ballot is not None and ballot.carried is None:
            vote = {
                **ballot_json(ballot, await self._board.workflow_of(taken.task)),
                "you": taken.voter,
            }
        return {
            "moved": taken.moved,
            "approval": taken.approval is not None,
            "vote": vote,
            **(
                {MOVED_ALONG: (taken.before.stage, taken.task.stage)}
                if taken.moved
                else {}
            ),
        }

    async def _chunk(self, agent: AgentLink, args: dict[str, Any]) -> dict[str, Any]:
        """Up to MAX_CHUNK bytes of a file of the agent's own task, from `offset`, in base64."""
        file_id, offset = args.get("id"), args.get("offset")
        if (
            not isinstance(file_id, int)
            or isinstance(file_id, bool)
            or not isinstance(offset, int)
            or isinstance(offset, bool)
            or offset < 0
        ):
            raise InvalidTask("file takes a file's id and an offset, from 0.")
        file, data = await self._board.agent_read_file(
            agent, file_id, offset, MAX_CHUNK
        )
        return {
            "id": file.id,
            "offset": offset,
            "size": file.size,
            "sha256": file.sha256,
            "data": base64.b64encode(data).decode(),
        }

    def _attaching(self) -> AgentUploads:
        if self._uploads is None:
            raise InvalidTask("This work service takes no files from agents.")
        return self._uploads

    async def _upload_chunk(
        self, agent: AgentLink, args: dict[str, Any]
    ) -> dict[str, Any]:
        """Up to MAX_CHUNK bytes of a file of the agent's upload, in base64, from `offset`."""
        upload_id, index, offset, data = (
            args.get("upload"),
            args.get("file"),
            args.get("offset"),
            args.get("data"),
        )
        if (
            not isinstance(upload_id, str)
            or not isinstance(index, int)
            or isinstance(index, bool)
            or not isinstance(offset, int)
            or isinstance(offset, bool)
            or not isinstance(data, str)
        ):
            raise InvalidTask(
                "upload_chunk takes the upload's id, a file's position in it, an offset and base64 data."
            )
        try:
            chunk = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as error:
            raise InvalidTask(
                "That chunk isn't base64: nothing was attached."
            ) from error
        return {
            "received": await self._attaching().chunk(
                agent, upload_id, index, offset, chunk
            )
        }

    async def _secret_task(self, agent: AgentLink) -> tuple[Task, TaskSecrets]:
        """The task linked to the agent, if its agents may have its project's secrets: not an archived one's, nor its
        landing agent's, which only clears git. That is the agent of the column that lands (Done), and any agent while
        the task is there, yours linked by hand included; yours gets them again once the task leaves it."""
        if self._task_secrets is None:
            raise InvalidTask("This work service hands out no secrets.")
        task = await self._board.task_of_agent(agent)
        if task.archived:
            raise InvalidTask(f"#{task.id} is archived: its agents get no secrets.")
        landing = (await self._board.workflow_of(task)).landing
        stay = task.stays.get(agent)
        # An agent you linked follows its task: its column is the one the task is in. The runs domain names secrets in
        # briefs by the same rule (`Workflow.gives_secrets`).
        column = task.stage if stay is None or stay.by_hand else stay.stage
        if landing is not None and landing in (task.stage, column):
            raise InvalidTask(LANDING_AGENTS)
        return task, self._task_secrets

    async def _secret_values(self, agent: AgentLink, names: Any) -> dict[str, Any]:
        """The values of the named secrets of the agent's project, for one command, with a use of each recorded first.
        They go back to the asking sandbox only, in this reply: never in a log or an error."""
        if (
            not isinstance(names, list)
            or not names
            or not all(isinstance(name, str) for name in names)
        ):
            raise InvalidTask(
                "secret_values takes the names of the secrets to hand out, at least one."
            )
        task, secrets = await self._secret_task(agent)
        values = await secrets.values(task.project_id, names)
        await secrets.record_use(
            task.project_id, list(values), task.id, task.stage, agent.session_id
        )
        return {"id": task.id, "values": values}

    async def _split(self, agent: AgentLink, plan: Any) -> list[dict[str, Any]]:
        """The agent of a column that splits (Scoping) splits its own task with the plan it agreed with you. A plan
        replaces the subtasks that haven't started and keeps the others: those come back, so the command can say
        which."""
        if not isinstance(plan, str):
            raise InvalidTask(
                "split needs the plan: one section per subtask, each starting with a line `=== <title>`."
            )
        task = await self._board.task_for_agent(agent)
        await self._no_secret(agent, "plan", plan)
        workflow = await self._board.workflow_of(task)
        if not (column := workflow.column(task.stage)) or not column.split:
            who = (
                f"Only a {columns.lower()} agent splits its task: #{task.id} is in {workflow.label(task.stage)}."
                if (columns := split_columns(workflow))
                else f"#{task.id} can't be split: its workflow has no column where an agent splits a task."
            )
            raise InvalidTask(f"{who} Ask me to add subtasks from its panel instead.")
        drafts = parse_plan(plan)
        subtasks = await self._board.subtasks(task.id)
        work = await self._of(subtasks, await self._board.workflows_of(subtasks))
        started = {task_id for task_id, w in work.items() if w.sessions}
        added = {
            t.id for t in await self._board.split(task.id, drafts, started, by=agent)
        }
        kept = [t for t in await self._board.subtasks(task.id) if t.id not in added]
        workflows = await self._board.workflows_of(kept)
        work = await self._of(kept, workflows)
        return [
            {
                "id": t.id,
                "title": t.title,
                "stage": t.stage,
                "label": workflows[t.id].label(t.stage),
                "landed": work[t.id].landed,
            }
            for t in kept
        ]

    async def _add_subtask(
        self, agent: AgentLink, args: dict[str, Any]
    ) -> dict[str, Any]:
        """An agent of a top-level task adds one subtask to it, after the siblings it names: what happened to the
        task comes back, so the command can say what it means for the agent. A subtask's agent adds a sibling, and
        only a CLI that says so (`siblings`): an older one would tell the agent its session ends, and it goes on."""
        title, description, after = (
            args.get("title"),
            args.get("description", ""),
            args.get("after", []),
        )
        if not isinstance(title, str):
            raise InvalidTask("add_subtask needs the subtask's title.")
        if not isinstance(description, str):
            raise InvalidTask("add_subtask takes the description as text.")
        if not isinstance(after, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in after
        ):
            raise InvalidTask(
                "add_subtask takes the task numbers of the siblings it comes after as a list."
            )
        await self._no_secret(agent, "title", title)
        await self._no_secret(agent, "description", description)
        added = await self._board.agent_add_subtask(agent, title, description, after)
        workflow = await self._board.workflow_of(added.parent)
        return {
            **(
                {"sibling": True, "waiting": list(added.waiting)}
                if added.sibling
                else {}
            ),
            "id": added.parent.id,
            "subtask": {"id": added.subtask.id, "title": added.subtask.title},
            "stage": added.parent.stage,
            "label": workflow.label(added.parent.stage),
            "back": added.back,
            "moved": added.moved,
            "stopped": added.stopped,
            "family_branch": added.parent.family_branch if added.fixed_family else None,
            "go": workflow.label(workflow.go) if workflow.go else None,
            "final_review": workflow.label(workflow.final_review)
            if workflow.final_review
            else None,
            "held": hold_reason(added.parent, workflow),
        }

    async def _create_task(
        self, agent: AgentLink, args: dict[str, Any]
    ) -> dict[str, Any]:
        """Any agent adds a task to its project's Incoming. It names neither the project, the workflow nor the
        column: whatever else `args` holds is ignored. In a project whose coordinator is on, it is a proposal for
        the coordinator instead (`proposal`, with no `task`), unless the coordinator couldn't take it and it was filed
        at once (`task`, with `proposal` and `why`)."""
        title, description = args.get("title"), args.get("description", "")
        if not isinstance(title, str):
            raise InvalidTask("create_task needs the task's title.")
        if not isinstance(description, str):
            raise InvalidTask("create_task takes the description as text.")
        await self._no_secret(agent, "title", title)
        await self._no_secret(agent, "description", description)
        added = await self._board.agent_create_task(agent, title, description)
        task = added.task
        made: dict[str, Any] = {"id": added.origin.id}
        if task is not None:
            made["task"] = {
                "id": task.id,
                "title": task.title,
                "stage": task.stage,
                "label": added.column,
            }
        if added.proposal is not None:
            made["proposal"] = {
                "id": added.proposal,
                "title": title.strip(),
                "why": added.why,
            }
        return made

    async def _other(self, agent: AgentLink, task_id: Any) -> dict[str, Any]:
        """Another task of the agent's project, read-only."""
        own = await self._board.task_of_agent(agent)
        if not isinstance(task_id, int) or isinstance(task_id, bool):
            raise InvalidTask(f"show takes a task number, like {own.id}.")
        try:
            other = await self._board.task(task_id)
        except TaskError:
            other = None
        if other is None or other.project_id != own.project_id:
            # A task its task is linked to in another project included: who drives this agent may not see it.
            raise InvalidTask(
                f"#{task_id} isn't a task of this project: agents read the tasks of their own project."
            )
        return {
            **await self._task_json(other, files=False),
            "approved": approved(other, await self._board.notes(other.id)),
        }

    async def _family(self, agent: AgentLink) -> dict[str, Any]:
        own = await self._board.task_of_agent(agent)
        family = await self._board.family(own.id)
        if family is None:
            raise InvalidTask(
                f"#{own.id} isn't split into subtasks, and isn't a subtask of another task."
            )
        parent, subtasks = family
        workflows = await self._board.workflows_of([parent, *subtasks])
        work = await self._of([parent, *subtasks], workflows)
        return {
            "you": own.id,
            "parent": {
                **_member(parent, work[parent.id]),
                "parallel": parent.parallel,
                # Where its subtasks land, and where the whole job lands from there.
                "family_branch": parent.family_branch,
                "lands_on": parent.base or parent.target,
                # Where it lands with no branch chosen: None, the remote's default when the build starts.
                "default_branch": await self._default_branch(parent.project_id),
            },
            "subtasks": _members(parent, subtasks, work, workflows),
        }

    async def _task_json(self, task: Task, files: bool = True) -> dict[str, Any]:
        """With its `files` for the agent's own task only."""
        task = await self._board.view(task.id)
        notes = await self._board.notes(task.id)
        parent = (
            await self._board.task(task.parent_id)
            if task.parent_id is not None
            else None
        )
        subtasks = await self._board.subtasks(task.id)
        workflows = await self._board.workflows_of([task, *subtasks])
        workflow = workflows[task.id]
        work = await self._of([task, *subtasks], workflows)
        return {
            "id": task.id,
            "title": task.title,
            "stage": task.stage,
            # The workflow it follows, and why it can't change any more, or None while it can.
            "workflow": {"id": workflow.id, "name": workflow.name},
            "workflow_fixed": (await self._board.fixed(task)),
            "description": task.description,
            # What its agents say they did, signed by the agent of the workflow that wrote it, or "you".
            "summary": task.summary,
            "summary_by": task.summary_by,
            "summary_at": task.summary_at.isoformat() if task.summary_at else None,
            "links": list(task.links),
            "notes": [
                {
                    "author": n.author,
                    "by": n.by.name
                    if n.by is not None
                    else None,  # who wrote a note signed "you"
                    "kind": n.kind.value,
                    "body": n.body,
                    "created_at": n.created_at.isoformat(),
                    "from_task_id": n.from_task_id,  # the task whose session added it, for a family note
                    "comments": [
                        _comment(c) for c in n.comments
                    ],  # pinned to code lines
                }
                for n in notes
            ],
            **(
                {"files": [_file(f) for f in await self._board.files(task.id)]}
                if files
                else {}
            ),
            "parent": {"id": parent.id, "title": parent.title, "stage": parent.stage}
            if parent
            else None,
            # The task whose agent made it: its number alone once that task was deleted; None for any other.
            "from_task": from_task_json(task, await self._board.origins([task])),
            "after": list(task.after),
            # The tasks it comes after and those that come after it, of any project, and what holds it; those of
            # another project by number, kind and whether they landed alone.
            **(
                links_seen(
                    after_json(await self._order.state(task)),
                    lambda project_id: project_id == task.project_id,
                )
                if self._order is not None
                else {}
            ),
            "subtasks": _members(task, subtasks, work, workflows),
            # Its live agents. One that waits for a free place starts by itself, once the `ahead` ones before it did.
            "agents": [dataclasses.asdict(agent) for agent in work[task.id].agents],
            "branch": work[task.id].branch,
            "landing": _landing(work[task.id]),
            # Its pull request at the forge, or why it has none.
            "pull_request": _pull(work[task.id]),
            # Where its work lands, and whether: you choose both, never an agent.
            "target": task.effective_target,
            "base": task.effective_base,
            # The remote branch of that base its work was cut from, `origin/main`: what its changes compare with.
            "base_remote": task.effective_base_remote,
            # A split task's family branch, its own or its parent's, and where the whole job lands from it.
            "family_branch": task.effective_family_branch,
            "family_lands_on": (parent.base or parent.target)
            if parent
            else (task.base or task.target),
            # Whether the branch it lands on is one its build makes (its family's, for a subtask), from where,
            # and where it was made from once it was.
            "new_branch": task.effective_new_branch,
            "new_from": task.effective_new_from,
            "made_from": task.effective_made_from,
            # The project's default branch: where it lands, and a new branch is made from, with none chosen.
            # None: the remote's default when the build starts, else the project checkout's branch then.
            "default_branch": await self._default_branch(task.project_id),
            "lands": task.lands,
            "landed": task.landed,
            # Where the votes of its column's agents stand, once one voted during its stay.
            "ballot": ballot_json(ballot, workflow)
            if (ballot := await self._board.ballot(task, workflow))
            else None,
        }

    async def _default_branch(self, project_id: int) -> str | None:
        return (
            await self._default_branches(project_id)
            if self._default_branches is not None
            else None
        )

    async def _of(
        self, tasks: list[Task], workflows: dict[int, Workflow]
    ) -> dict[int, TaskWork]:
        """Each task's work, `workflows` holding each one's workflow by id."""
        if self._work is None:
            return {task.id: TaskWork() for task in tasks}
        return await self._work.of(tasks, landing_columns(workflows))


def _members(
    parent: Task,
    subtasks: list[Task],
    work: dict[int, TaskWork],
    workflows: dict[int, Workflow],
) -> list[dict[str, Any]]:
    if not subtasks:
        return []
    waits = release(
        parent, subtasks, {t.id for t in subtasks if work[t.id].landed}, workflows
    ).waits
    return [
        {
            **_member(t, work[t.id]),
            "waits": w.text(parent.id) if (w := waits.get(t.id)) else None,
        }
        for t in subtasks
    ]


def from_task_json(
    task: Task, origins: Mapping[int, str | None]
) -> dict[str, Any] | None:
    """The task whose agent made `task`, for agents and the service alike: its id and title, its id alone once it was
    deleted, None for a task made otherwise. `origins` as `TaskBoard.origins` gives them."""
    if task.from_task_id is None:
        return None
    title = origins.get(task.id)
    return {"id": task.from_task_id, **({"title": title} if title is not None else {})}


def ballot_json(ballot: Ballot, workflow: Workflow) -> dict[str, Any]:
    """Where the votes of the agents of a task's column stand: who voted to move it where, who it still waits
    for, and who failed or exited without voting, which blocks the move until you restart it or move the task. For
    agents and the board snapshot alike."""
    return {
        "votes": [
            {"agent": agent, "to": to, "label": workflow.label(to)}
            for agent, to in sorted(ballot.votes.items())
        ],
        "waiting": list(ballot.waiting),
        "blocked": list(ballot.blocked),
    }


def _moves(workflow: Workflow, column: str) -> dict[str, Any]:
    """The moves the workflow allows from the task's column: `moves`, where its agents may move it, and `edges`, every
    move with who takes it and what it needs first."""
    edges = workflow.edges_from(column)
    return {
        "moves": [edge.target for edge in edges if edge.by is By.AGENTS],
        "edges": [
            {
                "to": edge.target,
                "label": workflow.label(edge.target),
                "by": edge.by.value,
                "note": edge.note,
                "approves": edge.approves,
                "limit": edge.limit,
                "backward": workflow.backward(edge),
            }
            for edge in edges
        ],
    }


def _file(file: TaskFile) -> dict[str, Any]:
    return {
        "id": file.id,
        "name": file.name,
        "content_type": file.content_type,
        "size": file.size,
        "sha256": file.sha256,
        "added_at": file.added_at.isoformat(),
        "added_by": file.added_by,
    }


def _attached(attached: Attached) -> dict[str, Any]:
    """A file an agent attached, and the name of the one of its own it replaced, or None."""
    return {
        **_file(attached.file),
        "replaced": attached.replaced.name if attached.replaced else None,
    }


def _declared(files: Any) -> list[StagedFile]:
    """The files `upload_start` declares, each with its name, content type, size in bytes and sha256 (hex), cleaned."""
    if not isinstance(files, list) or not files:
        raise InvalidTask("upload_start takes the files to attach, at least one.")
    declared = []
    for file in files:
        if not isinstance(file, dict):
            raise InvalidTask(
                "upload_start takes each file's name, content type, size and sha256."
            )
        name, content_type, size, sha256 = (
            file.get(k) for k in ("name", "content_type", "size", "sha256")
        )
        if (
            not isinstance(name, str)
            or not isinstance(content_type, str)
            or not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or not isinstance(sha256, str)
            or not SHA256.fullmatch(sha256)
        ):
            raise InvalidTask(
                "upload_start takes each file's name, content type, size in bytes and sha256, in hex."
            )
        declared.append(
            StagedFile(clean_name(name), clean_content_type(content_type), size, sha256)
        )
    return declared


def _comment(comment: LineComment) -> dict[str, Any]:
    return {**dataclasses.asdict(comment), "side": comment.side.value}


def _landing(work: TaskWork) -> dict[str, Any] | None:
    if work.landing is None and not work.landed:
        return None
    return {
        "status": work.landing,
        "base": work.base,
        "onto": work.onto,
        "commit": work.commit,
        "landed": work.landed,
        "pushed_to": work.pushed_to,
        "pull_request": work.pull_request,
        "branch_note": work.branch_note,
        "pull_number": work.pull_number,
        "waiting": work.waiting,
        "error": work.landing_error,
        # "no_repository": its project names none, so its work is on no branch, only in its sandbox and files.
        "nothing": work.nothing,
    }


def _pull(work: TaskWork) -> dict[str, Any] | None:
    if work.pull is None:
        return None
    pull = work.pull
    return {
        "number": pull.number, "url": pull.url, "state": pull.state, "reason": pull.reason, "failed": pull.failed,
        "checks": [{"name": name, "state": state} for name, state in pull.checks],
    }  # fmt: skip


def _member(task: Task, work: TaskWork) -> dict[str, Any]:
    return {
        "id": task.id,
        "title": task.title,
        "stage": task.stage,
        "after": list(task.after),
        "branch": work.branch,
        "landed": work.landed,
        "nothing": work.nothing,
        "onto": work.onto,
        "commit": work.commit,
    }
