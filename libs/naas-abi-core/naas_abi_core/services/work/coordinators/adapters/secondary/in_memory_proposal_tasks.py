from dataclasses import dataclass, field

from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalRefused,
)


@dataclass
class Made:
    project_id: int
    title: str = ""
    description: str = ""
    stage: str = "in_progress"
    from_task_id: int | None = None
    parent_id: int | None = None
    archived: bool = False
    owner_id: str | None = None
    notes: list[tuple[str, str]] = field(default_factory=list)


class InMemoryProposalTasks:
    """A board of tasks by id. `refuse` makes the next filing or subtask fail with that reason; `incoming` names the
    column filed tasks go to (None: the project has none)."""

    def __init__(self) -> None:
        self.tasks: dict[int, Made] = {}
        self.refuse: str | None = None
        self.incoming: str | None = "Incoming"
        self._next = 1
        self._filed: dict[int, int] = {}  # each proposal's task, by its idempotency key
        self._subtasks: dict[int, int] = {}  # each proposal's subtask, likewise

    def add(
        self,
        project_id: int,
        archived: bool = False,
        stage: str = "in_progress",
        owner_id: str | None = None,
    ) -> int:
        task_id = self._next
        self._next += 1
        self.tasks[task_id] = Made(
            project_id,
            f"Task {task_id}",
            stage=stage,
            archived=archived,
            owner_id=owner_id,
        )
        return task_id

    def archive(self, task_id: int) -> None:
        """The task and its subtasks leave the board."""
        for made_id, made in self.tasks.items():
            if made_id == task_id or made.parent_id == task_id:
                made.archived = True

    async def project_of(self, task_id: int) -> int | None:
        task = self.tasks.get(task_id)
        return task.project_id if task is not None and not task.archived else None

    async def owner_of(self, task_id: int) -> str | None:
        task = self.tasks.get(task_id)
        return task.owner_id if task is not None and not task.archived else None

    async def file(self, proposal: Proposal, author: str, note: str) -> tuple[int, str]:
        self._check()
        if self.incoming is None:
            raise ProposalRefused("Standard has no Incoming column.")
        filed = self._filed.get(proposal.id)
        if filed is not None:
            if (author, note) not in self.tasks[filed].notes:
                self.tasks[filed].notes.append((author, note))
            return filed, self.incoming
        task_id = self._made(
            Made(
                proposal.project_id,
                proposal.title,
                proposal.description,
                "incoming",
                proposal.origin_id,
            )
        )
        self.tasks[task_id].notes.append((author, note))
        self._filed[proposal.id] = task_id
        return task_id, self.incoming

    async def subtask(self, proposal: Proposal, parent_id: int, note: str) -> int:
        self._check()
        made = self._subtasks.get(proposal.id)
        if made is None and await self.project_of(parent_id) is None:
            raise ProposalRefused(f"Task {parent_id} is gone or archived.")
        if made is not None:
            if ("coordinator", note) not in self.tasks[made].notes:
                self.tasks[made].notes.append(("coordinator", note))
            return made
        task_id = self._made(
            Made(
                proposal.project_id,
                proposal.title,
                proposal.description,
                "ready",
                parent_id=parent_id,
            )
        )
        self.tasks[task_id].notes.append(("coordinator", note))
        self._subtasks[proposal.id] = task_id
        return task_id

    async def note(self, task_id: int, author: str, body: str) -> None:
        task = self.tasks.get(task_id)
        if task is None or task.archived:
            raise ProposalRefused(f"Task {task_id} is gone or archived.")
        task.notes.append((author, body))

    def _check(self) -> None:
        if self.refuse is not None:
            refused, self.refuse = self.refuse, None
            raise ProposalRefused(refused)

    def _made(self, made: Made) -> int:
        task_id = self._next
        self._next += 1
        self.tasks[task_id] = made
        return task_id
