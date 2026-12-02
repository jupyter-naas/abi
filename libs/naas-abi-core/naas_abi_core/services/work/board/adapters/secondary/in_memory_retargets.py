from naas_abi_core.services.work.board.domain.models import (
    InvalidTask,
    Retarget,
    Retargeted,
)


class InMemoryRetargets:
    """A repository as tests set it: it accepts every branch unless told to refuse it, makes the local branch of one
    only a remote has (`origin/release` lands on `release`), and keeps the base each task's sessions report."""

    def __init__(self) -> None:
        self.checked: list[Retarget] = []
        self.undone: list[tuple[Retarget, Retargeted]] = []
        self.recorded: list[tuple[Retarget, Retargeted]] = []
        self.followed: list[tuple[Retarget, Retargeted]] = []
        self._refusals: dict[str, str] = {}
        self._bases: dict[int, str] = {}  # the base each task's sessions report
        self.on_check = None  # a callable run while the repository answers, as other work goes on meanwhile
        self.on_record = (
            None  # a callable run as the board records the change, under its lock
        )
        self.on_follow = None  # a callable run as the task's landing follows

    def refuse(self, branch: str, reason: str) -> None:
        self._refusals[branch] = reason

    def built(self, task_id: int, base: str) -> None:
        self._bases[task_id] = base

    def base(self, task_id: int) -> str | None:
        return self._bases.get(task_id)

    async def check(self, change: Retarget) -> Retargeted:
        self.checked.append(change)
        if self.on_check is not None:
            await self.on_check(change)
        if reason := self._refusals.get(change.new):
            raise InvalidTask(reason)
        remote, _, name = change.new.partition("/")
        base = name if remote in ("origin", "upstream") and name else change.new
        if base == change.old:
            return Retargeted(base)
        return Retargeted(base, made="made" if change.create else None)

    async def undo(self, change: Retarget, done: Retargeted) -> None:
        self.undone.append((change, done))

    async def record(self, change: Retarget, done: Retargeted) -> None:
        if self.on_record is not None:
            await self.on_record(change, done)
        self.recorded.append((change, done))
        for task_id in (change.task_id, *change.subtask_ids):
            if self._bases.get(task_id) == change.old:
                self._bases[task_id] = done.base

    async def follow(self, change: Retarget, done: Retargeted) -> None:
        if self.on_follow is not None:
            await self.on_follow(change)
        self.followed.append((change, done))
