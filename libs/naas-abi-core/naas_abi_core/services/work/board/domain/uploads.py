"""Files agents attach to their task, as `work task attach` sends them through the node, whose messages
hold 1 MB: an upload starts with each file's name, type, size and sha256, takes their bytes in chunks, in order, then
finishes, which attaches them all at once, or none. Chunks are staged next to the task's files, never in memory."""

import hashlib
import secrets
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.files import MAX_CHUNK
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    Attached,
    InvalidTask,
    SecretMasks,
    StagedFile,
    Upload,
)
from naas_abi_core.services.work.board.domain.secret_guard import (
    ByteScan,
    check_file_no_secret,
    check_no_secret,
)
from naas_abi_core.services.work.board.ports import ProjectSecrets, TaskFileRepository
from naas_abi_core.services.work.sizes import MB, human_size

# An upload that takes no chunk for this long is dropped, with what it staged.
IDLE = timedelta(minutes=10)
# How much of a staged file is read at a time, to check its sha256 and look for secrets' values.
READ_PIECE = MB
# Uploads one agent keeps going at once: its attaches may run side by side, each staging up to the task's room.
MAX_UPLOADS = 4
NO_UPLOAD = (
    "No such upload of yours: it finished, was refused, or was dropped after 10 minutes without a chunk, when "
    f"The work service restarted, or when you started {MAX_UPLOADS} more after it. Nothing was attached: run "
    "`work task attach` again."
)


def _new_id() -> str:
    return secrets.token_hex(12)


class AgentUploads:
    """What `work task attach` does for the agent that runs it. Each upload belongs to the agent that started it:
    another one's id reads as unknown. An agent keeps up to `MAX_UPLOADS` going at once, so attaches it runs side by side
    each go through: starting one more drops its oldest. An upload is dropped when it finishes, whether it attached its
    files or was refused, when one of its chunks is refused, and after `IDLE` without a chunk (`drop_idle`, the sweep rule
    of a project's uploads). Each finish checks the task's room again under the board lock, with what the others
    attached."""

    def __init__(
        self,
        board: TaskBoard,
        files: TaskFileRepository,
        secrets: ProjectSecrets | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        new_id: Callable[[], str] = _new_id,
    ) -> None:
        """Without `secrets`, nothing is checked for a secret's value."""
        self._board = board
        self._files = files
        self._secrets = secrets
        self._clock = clock
        self._new_id = new_id

    async def start(self, agent: AgentLink, files: Sequence[StagedFile]) -> Upload:
        """Checks the agent may attach these files to its task now, and that they fit, before any of their bytes come;
        then keeps the upload, with room for them, and the agent's others up to `MAX_UPLOADS`."""
        if not files:
            raise InvalidTask("attach needs at least one file.")
        task = await self._board.agent_may_attach(agent, files)
        await self.drop_idle(task.project_id)
        masks = await self._masks(task.project_id)
        for file in files:
            check_no_secret("file name", file.name, masks)
        earlier = await self._files.uploads(agent)
        for oldest in earlier[: max(0, len(earlier) - MAX_UPLOADS + 1)]:
            await self._files.drop(oldest.id)
        upload = Upload(
            self._new_id(), task.id, agent, tuple(files), self._clock(), task.project_id
        )
        await self._files.stage(upload)
        return upload

    async def chunk(
        self, agent: AgentLink, upload_id: str, index: int, offset: int, data: bytes
    ) -> int:
        """Stages `data` in file `index` of the agent's upload, at `offset`: where that file's bytes received so far
        end. How much of the file is in, once it is. A refused chunk drops the upload."""
        upload = await self._own(agent, upload_id)
        try:
            if not 0 <= index < len(upload.files):
                raise InvalidTask(
                    f"This upload has {len(upload.files)} files: there is no file {index}. Nothing was attached."
                )
            file = upload.files[index]
            if len(data) > MAX_CHUNK:
                raise InvalidTask(
                    f"A chunk holds at most {MAX_CHUNK} bytes, and this one of {file.name} holds {len(data)}. Nothing "
                    "was attached."
                )
            if offset != file.received:
                raise InvalidTask(
                    f"A chunk of {file.name} came for byte {offset}, when byte {file.received} was next: chunks come in "
                    "order, with no gap. Nothing was attached."
                )
            if offset + len(data) > file.size:
                raise InvalidTask(
                    f"A chunk of {file.name} goes past its end: it was declared {file.size} bytes. Nothing was attached."
                )
            if not await self._files.write_chunk(
                upload.id, index, offset, data, self._clock()
            ):
                raise InvalidTask(
                    f"A chunk of {file.name} came out of order. Nothing was attached."
                )
        except InvalidTask:
            await self._files.drop(upload.id)
            raise
        return offset + len(data)

    async def finish(self, agent: AgentLink, upload_id: str) -> list[Attached]:
        """Checks every file came whole, matches its sha256 and holds no value of a secret of the task's project, then
        attaches them all at once (`TaskBoard.agent_attach`). The upload goes either way."""
        upload = await self._own(agent, upload_id)
        try:
            masks = await self._masks(
                (await self._board.task(upload.task_id)).project_id
            )
            for index, file in enumerate(upload.files):
                await self._check(upload, index, file, masks)
            attached = await self._board.agent_attach(agent, upload)
        finally:
            await self._files.drop(upload.id)
        if attached is None:
            raise InvalidTask(NO_UPLOAD)
        return attached

    async def drop_idle(self, project_id: int) -> list[str]:
        """Drops the project's uploads that took no chunk for `IDLE`, with what they staged: their ids. The sweep rule
        of uploads, run for each project of the board."""
        idle = await self._files.idle_uploads(project_id, self._clock() - IDLE)
        for upload in idle:
            await self._files.drop(upload.id)
        return [upload.id for upload in idle]

    async def _check(
        self, upload: Upload, index: int, file: StagedFile, masks: Sequence[SecretMasks]
    ) -> None:
        """The file came whole and as declared, reading it a piece at a time."""
        if file.received != file.size:
            raise InvalidTask(
                f"{file.name} is missing its end: {human_size(file.received)} of its {human_size(file.size)} came. "
                "Nothing was attached."
            )
        digest, scan = hashlib.sha256(), ByteScan(masks)
        for offset in range(0, file.size, READ_PIECE):
            piece = await self._files.read_staged(upload.id, index, offset, READ_PIECE)
            if piece is None:
                raise InvalidTask(NO_UPLOAD)
            digest.update(piece)
            scan.feed(piece)
        if digest.hexdigest() != file.sha256:
            raise InvalidTask(
                f"{file.name} came damaged: its bytes don't match the sha256 it was declared with. Nothing was "
                "attached: attach it again."
            )
        check_file_no_secret(file.name, scan.held)

    async def _own(self, agent: AgentLink, upload_id: str) -> Upload:
        """The agent's own upload: another agent's reads as unknown, as an idle one does, dropped then. Other idle
        uploads are left to `UploadSweeper` and to the next start: a chunk writes nothing else."""
        upload = await self._files.upload(upload_id)
        if upload is not None and upload.touched_at < self._clock() - IDLE:
            await self._files.drop(upload.id)
            upload = None
        if upload is None or upload.agent != agent:
            raise InvalidTask(NO_UPLOAD)
        return upload

    async def _masks(self, project_id: int) -> list[SecretMasks]:
        return (
            await self._secrets.masks(project_id) if self._secrets is not None else []
        )
