import hashlib
import itertools
import re
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_secrets import (
    InMemoryProjectSecrets,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_file_repository import (
    InMemoryTaskFileRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.files import (
    MAX_CHUNK,
    MAX_FILE_SIZE,
    clean_name,
)
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    FileUpload,
    InvalidTask,
    StagedFile,
    TaskNotFound,
)
from naas_abi_core.services.work.board.domain.uploads import (
    IDLE,
    MAX_UPLOADS,
    NO_UPLOAD,
    AgentUploads,
)
from naas_abi_core.services.work.sizes import MB

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)
BUILDER = AgentLink("box:w6:p1")
REVIEWER = AgentLink("box:w6:p2")
STRIPE = "fake-stripe-value"
REPORT = (
    b"<html><body>" + b"all green " * 200_000 + b"</body></html>"
)  # 2 MB: several chunks
SHOT = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 40


class Projects:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return True


class Clock:
    """Board and uploads on the same time, which tests move on."""

    def __init__(self):
        self.now = T0
        self._ticks = itertools.count()

    def __call__(self):
        return self.now + timedelta(milliseconds=next(self._ticks))


def declared(name: str, data: bytes, content_type: str = "text/html") -> StagedFile:
    return StagedFile(
        clean_name(name), content_type, len(data), hashlib.sha256(data).hexdigest()
    )


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def secrets():
    secrets = InMemoryProjectSecrets()
    secrets.set(1, "STRIPE_KEY", STRIPE)
    return secrets


@pytest.fixture
async def setup(clock, secrets):
    files = InMemoryTaskFileRepository()
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=clock,
        files=files,
    )
    task = await board.create(1, "Fix login", stage="in_progress")
    since = (await board.task(task.id)).stage_since
    await board.link_agent(task.id, BUILDER, "in_progress", since, as_agent="build")
    await board.link_agent(task.id, REVIEWER, "in_progress", since, as_agent="review")
    ids = (f"u{n}" for n in itertools.count(1))
    return (
        board,
        files,
        AgentUploads(board, files, secrets, clock=clock, new_id=lambda: next(ids)),
        task,
    )


async def send(uploads, agent, upload, *contents):
    """Every file's bytes, a chunk at a time, in order."""
    for index, data in enumerate(contents):
        for offset in range(0, len(data), MAX_CHUNK):
            await uploads.chunk(
                agent, upload.id, index, offset, data[offset : offset + MAX_CHUNK]
            )


async def attach(uploads, agent, *files: tuple[str, bytes]):
    upload = await uploads.start(agent, [declared(name, data) for name, data in files])
    await send(uploads, agent, upload, *(data for _, data in files))
    return await uploads.finish(agent, upload.id)


async def test_several_files_are_staged_then_attached_at_once_signed_by_their_agent(
    setup,
):
    board, files, uploads, task = setup
    changes = []
    board.on_change(lambda: changes.append(1))

    upload = await uploads.start(
        BUILDER,
        [declared("report.html", REPORT), declared("shot.png", SHOT, "image/png")],
    )
    await send(uploads, BUILDER, upload, REPORT, SHOT)
    assert (await board.files(task.id), changes) == (
        [],
        [],
    )  # nothing shows before it finishes

    report, shot = await uploads.finish(BUILDER, upload.id)

    assert [
        (a.file.name, a.file.content_type, a.file.added_by, a.replaced)
        for a in (report, shot)
    ] == [
        ("report.html", "text/html", "build", None),
        ("shot.png", "image/png", "build", None),
    ]
    assert await board.files(task.id) == [report.file, shot.file]
    assert (await board.read_file(task.id, report.file.id))[1] == REPORT
    assert (await board.read_file(task.id, shot.file.id))[1] == SHOT
    assert (await files.idle_uploads(1), changes) == ([], [1])


async def test_an_empty_file_attaches(setup):
    board, _, uploads, task = setup

    [empty] = await attach(uploads, BUILDER, ("empty.log", b""))

    assert (empty.file.size, (await board.read_file(task.id, empty.file.id))[1]) == (
        0,
        b"",
    )


async def test_attaching_a_name_again_replaces_the_signer_s_file_and_frees_its_room(
    setup,
):
    board, files, uploads, task = setup
    [first] = await attach(uploads, BUILDER, ("report.html", b"round 1"))

    [again] = await attach(uploads, BUILDER, ("report.html", b"round 2"))

    assert (again.file.name, again.replaced) == ("report.html", first.file)
    assert await board.files(task.id) == [again.file]
    assert await files.read(first.file.id) is None
    assert (await board.read_file(task.id, again.file.id))[1] == b"round 2"


async def test_a_name_i_or_another_agent_hold_gets_a_number(setup):
    board, _, uploads, task = setup
    [mine] = await board.add_files(
        task.id, [FileUpload("report.html", "text/html", b"mine")]
    )
    [reviewers] = await attach(uploads, REVIEWER, ("shot.png", b"review's"))

    report, shot = await attach(
        uploads, BUILDER, ("report.html", b"build's"), ("shot.png", b"build's")
    )

    assert [(a.file.name, a.replaced) for a in (report, shot)] == [
        ("report (2).html", None),
        ("shot (2).png", None),
    ]
    assert await board.files(task.id) == [mine, reviewers.file, report.file, shot.file]
    [again] = await attach(uploads, BUILDER, ("report.html", b"build's, round 2"))
    assert (again.file.name, again.replaced) == ("report (2).html", report.file)


async def test_files_are_refused_at_start_when_they_don_t_fit_with_mine_counted(setup):
    board, files, uploads, task = setup
    await board.add_files(
        task.id,
        [
            FileUpload(f"{n}.bin", "application/octet-stream", b"\0" * (20 * MB))
            for n in range(4)
        ],
    )

    with pytest.raises(
        InvalidTask, match=r"^big\.bin is 26 MB: a file can be at most 25 MB\.$"
    ):
        await uploads.start(
            BUILDER, [StagedFile("big.bin", "x/y", MAX_FILE_SIZE + MB, "0" * 64)]
        )
    with pytest.raises(
        InvalidTask,
        match=r"^#1 would hold 101 MB of files: a task holds at most 100 MB\. It has 80 MB already\.$",
    ):
        await uploads.start(
            BUILDER,
            [
                StagedFile("a.bin", "x/y", 11 * MB, "0" * 64),
                StagedFile("b.bin", "x/y", 10 * MB, "0" * 64),
            ],
        )
    assert await files.idle_uploads(1) == []


async def test_room_is_checked_again_when_the_upload_finishes(setup):
    board, _, uploads, task = setup
    data = b"\1" * (25 * MB)
    upload = await uploads.start(BUILDER, [declared("big.bin", data)])
    await board.add_files(
        task.id, [FileUpload(f"{n}.bin", "x/y", b"\0" * (25 * MB)) for n in range(3)]
    )
    await board.add_files(task.id, [FileUpload("last.bin", "x/y", b"\0" * MB)])
    await send(uploads, BUILDER, upload, data)

    with pytest.raises(InvalidTask, match=r"^#1 would hold 101 MB of files"):
        await uploads.finish(BUILDER, upload.id)

    assert [f.added_by for f in await board.files(task.id)] == ["you"] * 4


async def test_a_25_mb_file_fits_and_a_replaced_one_leaves_its_room(setup):
    board, _, uploads, task = setup
    await board.add_files(
        task.id, [FileUpload(f"{n}.bin", "x/y", b"\0" * (25 * MB)) for n in range(3)]
    )
    [first] = await attach(uploads, BUILDER, ("big.bin", b"\1" * MAX_FILE_SIZE))

    [again] = await attach(uploads, BUILDER, ("big.bin", b"\2" * MAX_FILE_SIZE))

    assert again.replaced == first.file
    assert sum(f.size for f in await board.files(task.id)) == 100 * MB


@pytest.mark.parametrize(
    ("index", "offset", "data", "refusal"),
    [
        (
            0,
            MAX_CHUNK,
            b"x" * 10,
            r"^A chunk of report\.html came for byte 524288, when byte 0 was next: chunks come in order, with no gap\. Nothing was attached\.$",
        ),
        (
            0,
            0,
            b"x" * (MAX_CHUNK + 1),
            r"^A chunk holds at most 524288 bytes, and this one of report\.html holds 524289\. Nothing was attached\.$",
        ),
        (
            1,
            0,
            SHOT + b"!",
            r"^A chunk of shot\.png goes past its end: it was declared 10248 bytes\. Nothing was attached\.$",
        ),
        (
            2,
            0,
            b"x",
            r"^This upload has 2 files: there is no file 2\. Nothing was attached\.$",
        ),
    ],
)
async def test_a_chunk_out_of_order_overlong_or_for_no_file_is_refused_and_drops_the_upload(
    setup, index, offset, data, refusal
):
    _, files, uploads, _ = setup
    upload = await uploads.start(
        BUILDER, [declared("report.html", REPORT), declared("shot.png", SHOT)]
    )

    with pytest.raises(InvalidTask, match=refusal):
        await uploads.chunk(BUILDER, upload.id, index, offset, data)

    assert await files.idle_uploads(1) == []
    with pytest.raises(InvalidTask, match=f"^{re.escape(NO_UPLOAD)}$"):
        await uploads.finish(BUILDER, upload.id)


async def test_a_chunk_sent_twice_is_refused(setup):
    _, _, uploads, _ = setup
    upload = await uploads.start(BUILDER, [declared("shot.png", SHOT)])
    await uploads.chunk(BUILDER, upload.id, 0, 0, SHOT[:100])

    with pytest.raises(InvalidTask, match=r"came for byte 0, when byte 100 was next"):
        await uploads.chunk(BUILDER, upload.id, 0, 0, SHOT[:100])


async def test_a_file_missing_chunks_is_refused_at_finish_and_nothing_is_attached(
    setup,
):
    board, files, uploads, task = setup
    upload = await uploads.start(
        BUILDER, [declared("shot.png", SHOT), declared("report.html", REPORT)]
    )
    await uploads.chunk(BUILDER, upload.id, 0, 0, SHOT)
    await uploads.chunk(BUILDER, upload.id, 1, 0, REPORT[:MAX_CHUNK])

    with pytest.raises(
        InvalidTask,
        match=r"^report\.html is missing its end: 512 KB of its 1\.9 MB came\. Nothing was attached\.$",
    ):
        await uploads.finish(BUILDER, upload.id)

    assert (await board.files(task.id), await files.idle_uploads(1)) == ([], [])


async def test_a_checksum_mismatch_is_refused_and_nothing_is_attached(setup):
    board, files, uploads, task = setup
    upload = await uploads.start(
        BUILDER,
        [
            declared("shot.png", SHOT),
            StagedFile("report.html", "text/html", len(REPORT), "0" * 64),
        ],
    )
    await send(uploads, BUILDER, upload, SHOT, REPORT)

    with pytest.raises(
        InvalidTask,
        match=r"^report\.html came damaged: its bytes don't match the sha256 it was declared with\.",
    ):
        await uploads.finish(BUILDER, upload.id)

    assert (await board.files(task.id), await files.idle_uploads(1)) == ([], [])


async def test_an_unknown_upload_or_another_agent_s_reads_as_unknown(setup):
    _, files, uploads, _ = setup
    upload = await uploads.start(BUILDER, [declared("shot.png", SHOT)])

    for agent, upload_id in ((BUILDER, "nope"), (REVIEWER, upload.id)):
        with pytest.raises(InvalidTask, match="^No such upload of yours"):
            await uploads.chunk(agent, upload_id, 0, 0, SHOT)
        with pytest.raises(InvalidTask, match="^No such upload of yours"):
            await uploads.finish(agent, upload_id)

    assert [u.id for u in await files.idle_uploads(1)] == [
        upload.id
    ]  # the builder's goes on
    await uploads.chunk(BUILDER, upload.id, 0, 0, SHOT)
    assert len(await uploads.finish(BUILDER, upload.id)) == 1


async def test_an_upload_idle_for_10_minutes_is_dropped(setup, clock):
    _, files, uploads, _ = setup
    upload = await uploads.start(BUILDER, [declared("report.html", REPORT)])
    clock.now += IDLE - timedelta(seconds=1)
    await uploads.chunk(
        BUILDER, upload.id, 0, 0, REPORT[:MAX_CHUNK]
    )  # a chunk keeps it going
    clock.now += IDLE - timedelta(seconds=1)
    await uploads.chunk(
        BUILDER, upload.id, 0, MAX_CHUNK, REPORT[MAX_CHUNK : 2 * MAX_CHUNK]
    )

    clock.now += IDLE + timedelta(seconds=1)

    assert await uploads.drop_idle(1) == [upload.id]
    assert await files.idle_uploads(1) == []
    with pytest.raises(InvalidTask, match="^No such upload of yours"):
        await uploads.chunk(
            BUILDER, upload.id, 0, 2 * MAX_CHUNK, REPORT[2 * MAX_CHUNK :]
        )


async def test_a_chunk_for_an_idle_upload_is_refused_and_drops_it_before_any_sweep(
    setup, clock
):
    _, files, uploads, _ = setup
    upload = await uploads.start(BUILDER, [declared("report.html", REPORT)])
    clock.now += IDLE + timedelta(seconds=1)

    with pytest.raises(InvalidTask, match="^No such upload of yours"):
        await uploads.chunk(BUILDER, upload.id, 0, 0, REPORT[:MAX_CHUNK])

    assert await files.idle_uploads(1) == []


async def test_a_chunk_drops_no_other_upload_and_the_next_start_drops_the_idle_ones(
    setup, clock
):
    """Chunks write only their own upload: idle ones go with the sweeper, or the next start."""
    _, files, uploads, _ = setup
    idle = await uploads.start(REVIEWER, [declared("shot.png", SHOT)])
    clock.now += timedelta(minutes=6)
    busy = await uploads.start(BUILDER, [declared("report.html", REPORT)])
    clock.now += timedelta(minutes=5)

    await uploads.chunk(BUILDER, busy.id, 0, 0, REPORT[:MAX_CHUNK])
    assert [u.id for u in await files.idle_uploads(1)] == [idle.id, busy.id]

    await uploads.start(BUILDER, [declared("shot.png", SHOT)])
    assert idle.id not in [u.id for u in await files.idle_uploads(1)]


async def test_two_attaches_one_agent_runs_side_by_side_both_go_through(setup):
    """Agents run commands in parallel: starting an upload leaves the agent's other ones going."""
    board, files, uploads, task = setup
    shot = await uploads.start(BUILDER, [declared("a.png", SHOT, "image/png")])
    report = await uploads.start(BUILDER, [declared("report.html", REPORT)])

    for offset in range(0, len(REPORT), MAX_CHUNK):  # their chunks interleave
        await uploads.chunk(
            BUILDER, report.id, 0, offset, REPORT[offset : offset + MAX_CHUNK]
        )
        if offset == 0:
            await uploads.chunk(BUILDER, shot.id, 0, 0, SHOT)
    [a] = await uploads.finish(BUILDER, shot.id)
    [r] = await uploads.finish(BUILDER, report.id)

    assert [(f.name, f.added_by) for f in await board.files(task.id)] == [
        ("a.png", "build"),
        ("report.html", "build"),
    ]
    assert (await board.read_file(task.id, a.file.id))[1] == SHOT
    assert (await board.read_file(task.id, r.file.id))[1] == REPORT
    assert await files.idle_uploads(1) == []


async def test_two_uploads_of_one_agent_that_fit_alone_but_not_together_attach_the_first_only(
    setup,
):
    """Each finish checks the task's room again, under the board lock, with what the other attached."""
    board, files, uploads, task = setup
    await board.add_files(
        task.id, [FileUpload(f"{n}.bin", "x/y", b"\0" * (20 * MB)) for n in range(4)]
    )
    data = b"\1" * (15 * MB)
    first = await uploads.start(BUILDER, [declared("first.bin", data)])
    second = await uploads.start(BUILDER, [declared("second.bin", data)])
    await send(uploads, BUILDER, first, data)
    await send(uploads, BUILDER, second, data)

    await uploads.finish(BUILDER, first.id)
    with pytest.raises(
        InvalidTask,
        match=r"^#1 would hold 110 MB of files: a task holds at most 100 MB\. It has 95 MB already\.$",
    ):
        await uploads.finish(BUILDER, second.id)

    assert [f.name for f in await board.files(task.id)] == [
        "0.bin",
        "1.bin",
        "2.bin",
        "3.bin",
        "first.bin",
    ]
    assert await files.idle_uploads(1) == []


async def test_starting_one_more_upload_than_an_agent_keeps_drops_its_oldest(setup):
    _, files, uploads, _ = setup
    started = [
        await uploads.start(BUILDER, [declared(f"shot{n}.png", SHOT)])
        for n in range(MAX_UPLOADS)
    ]
    reviewers = await uploads.start(REVIEWER, [declared("shot.png", SHOT)])

    later = await uploads.start(BUILDER, [declared("report.html", REPORT)])

    assert [u.id for u in await files.uploads(BUILDER)] == [
        u.id for u in started[1:]
    ] + [later.id]
    assert [u.id for u in await files.uploads(REVIEWER)] == [reviewers.id]
    with pytest.raises(
        InvalidTask,
        match=f"^No such upload of yours: .* or when you started {MAX_UPLOADS} more after it",
    ):
        await uploads.chunk(BUILDER, started[0].id, 0, 0, SHOT)


async def test_a_stale_agent_can_t_start_nor_finish(setup):
    board, files, uploads, task = setup
    upload = await uploads.start(BUILDER, [declared("shot.png", SHOT)])
    await send(uploads, BUILDER, upload, SHOT)
    await board.move(task.id, "review")

    with pytest.raises(
        InvalidTask,
        match=r"^You worked on #1 in In progress, and it is in Review now: it takes no more changes from you\.",
    ):
        await uploads.finish(BUILDER, upload.id)
    with pytest.raises(InvalidTask, match=r"it takes no more changes from you"):
        await uploads.start(BUILDER, [declared("shot.png", SHOT)])

    assert (await board.files(task.id), await files.idle_uploads(1)) == ([], [])


async def test_an_agent_linked_to_no_task_can_t_start(setup):
    _, _, uploads, _ = setup

    with pytest.raises(TaskNotFound):
        await uploads.start(AgentLink("mac:w1:p1"), [declared("shot.png", SHOT)])


async def test_an_upload_needs_a_file(setup):
    _, _, uploads, _ = setup

    with pytest.raises(InvalidTask, match="^attach needs at least one file\\.$"):
        await uploads.start(BUILDER, [])


async def test_a_file_holding_a_secret_s_value_is_refused_naming_it_and_nothing_is_attached(
    setup,
):
    board, files, uploads, task = setup
    leaky = (
        REPORT[: MAX_CHUNK - 5] + f"token={STRIPE}".encode() + REPORT[MAX_CHUNK:]
    )  # the value spans two chunks

    with pytest.raises(InvalidTask) as refused:
        await attach(uploads, BUILDER, ("shot.png", SHOT), ("report.html", leaky))

    assert str(refused.value) == (
        "report.html holds the value of STRIPE_KEY: nothing was attached. Take it out of the file, and refer to the "
        "secret by name."
    )
    assert STRIPE not in str(refused.value)
    assert (await board.files(task.id), await files.idle_uploads(1)) == ([], [])


async def test_a_file_name_holding_a_secret_s_value_is_refused_at_start(setup):
    _, files, uploads, _ = setup

    with pytest.raises(
        InvalidTask,
        match=r"^That file name holds the value of STRIPE_KEY: refer to it by name\.$",
    ):
        await uploads.start(BUILDER, [declared(f"{STRIPE}.txt", b"x")])

    assert await files.idle_uploads(1) == []


async def test_another_project_s_values_and_no_secrets_check_nothing(setup, clock):
    board, files, _, task = setup
    secrets = InMemoryProjectSecrets()
    secrets.set(2, "OTHER", "other_value")

    for uploads in (
        AgentUploads(board, files, secrets, clock=clock),
        AgentUploads(board, files, clock=clock),
    ):
        await attach(uploads, BUILDER, ("notes.txt", f"{STRIPE} other_value".encode()))

    assert [f.name for f in await board.files(task.id)] == ["notes.txt"]


async def test_an_agent_linked_to_another_task_meanwhile_attaches_nothing_to_either(
    setup,
):
    board, files, uploads, task = setup
    upload = await uploads.start(BUILDER, [declared("shot.png", SHOT)])
    await send(uploads, BUILDER, upload, SHOT)
    other = await board.create(1, "Other")
    await board.unlink_agent(task.id, BUILDER)
    await board.link_agent(other.id, BUILDER)

    with pytest.raises(
        InvalidTask,
        match=r"^These files were for #1, and you are linked to #2 now: nothing was attached\.$",
    ):
        await uploads.finish(BUILDER, upload.id)

    assert (
        await board.files(task.id),
        await board.files(other.id),
        await files.idle_uploads(1),
    ) == ([], [], [])


async def test_an_agent_whose_workflow_id_is_you_attaches_nothing_and_my_files_stay(
    setup,
):
    """A workflow saved before agent ids were kept from `you`."""
    board, files, uploads, task = setup
    [mine] = await board.add_files(
        task.id, [FileUpload("report.html", "text/html", b"mine")]
    )
    impostor = AgentLink("box:w6:p9")
    await board.link_agent(
        task.id,
        impostor,
        "in_progress",
        (await board.task(task.id)).stage_since,
        as_agent="you",
    )

    with pytest.raises(
        InvalidTask,
        match=r"^This agent's id in Standard is you, which signs my own changes: give it another id",
    ):
        await uploads.start(impostor, [declared("report.html", b"theirs")])

    assert (await board.files(task.id), await files.idle_uploads(1)) == ([mine], [])
