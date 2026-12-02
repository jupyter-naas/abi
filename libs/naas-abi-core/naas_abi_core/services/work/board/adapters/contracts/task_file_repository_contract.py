"""Generic tests every TaskFileRepository adapter must pass. Subclass and provide a `repository` fixture."""

import hashlib
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    FileUpload,
    StagedFile,
    TaskFile,
    Upload,
)

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
PDF = FileUpload("spec.pdf", "application/pdf", b"%PDF-1.7\n" + bytes(range(256)) * 4)
PNG = FileUpload("shot.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"\0" * 100)


class TaskFileRepositoryContract:
    async def test_files_get_ids_and_keep_every_field(self, repository):
        [pdf, png] = await repository.add(1, 12, [PDF, PNG], T0, "you")

        assert pdf == TaskFile(
            pdf.id,
            12,
            "spec.pdf",
            "application/pdf",
            len(PDF.data),
            hashlib.sha256(PDF.data).hexdigest(),
            T0,
            "you",
        )
        assert png.id != pdf.id
        assert (png.name, png.size, png.sha256) == ("shot.png", 108, PNG.sha256)
        assert await repository.of_task(12) == [pdf, png]
        assert await repository.of_task(99) == []

    async def test_files_keep_their_bytes(self, repository):
        [pdf] = await repository.add(1, 12, [PDF], T0, "you")

        assert await repository.read(pdf.id) == PDF.data

    async def test_an_empty_file_is_a_file(self, repository):
        [empty] = await repository.add(
            1, 12, [FileUpload("empty.txt", "text/plain", b"")], T0, "you"
        )

        assert (empty.size, await repository.read(empty.id)) == (0, b"")

    async def test_reads_take_a_byte_range(self, repository):
        [pdf] = await repository.add(1, 12, [PDF], T0, "you")

        assert await repository.read(pdf.id, 0, 4) == b"%PDF"
        assert await repository.read(pdf.id, 9, 3) == bytes([0, 1, 2])
        assert await repository.read(pdf.id, len(PDF.data) - 2) == PDF.data[-2:]
        assert await repository.read(pdf.id, len(PDF.data) - 2, 100) == PDF.data[-2:]
        assert await repository.read(pdf.id, len(PDF.data)) == b""
        assert await repository.read(pdf.id, len(PDF.data) + 10, 5) == b""

    async def test_an_unknown_file_reads_as_none(self, repository):
        assert await repository.read(404) is None
        assert await repository.get(404) is None

    async def test_one_file_is_found_by_its_id(self, repository):
        [pdf, png] = await repository.add(1, 12, [PDF, PNG], T0, "you")

        assert (await repository.get(pdf.id), await repository.get(png.id)) == (
            pdf,
            png,
        )
        await repository.delete(pdf.id)
        assert await repository.get(pdf.id) is None

    async def test_every_task_s_files_come_in_the_order_they_were_added(
        self, repository
    ):
        [first] = await repository.add(1, 12, [PDF], T0, "you")
        [other] = await repository.add(1, 7, [PNG], T0 - timedelta(hours=1), "you")
        [second] = await repository.add(1, 12, [PNG], T0, "you")

        assert await repository.of_task(12) == [first, second]
        assert await repository.of_project(1) == [first, other, second]

    async def test_a_deleted_file_goes_with_its_contents(self, repository):
        [pdf, png] = await repository.add(1, 12, [PDF, PNG], T0, "you")

        await repository.delete(pdf.id)
        await repository.delete(pdf.id)

        assert await repository.of_task(12) == [png]
        assert await repository.read(pdf.id) is None
        assert await repository.read(png.id) == PNG.data

    async def test_a_deleted_task_s_files_go_with_it(self, repository):
        [pdf] = await repository.add(1, 12, [PDF], T0, "you")
        [kept] = await repository.add(1, 7, [PNG], T0, "you")

        await repository.delete_task(12)
        await repository.delete_task(12)

        assert (await repository.of_task(12), await repository.of_project(1)) == (
            [],
            [kept],
        )
        assert await repository.read(pdf.id) is None


# Agents' uploads

AGENT = AgentLink("box:w6:p1")
REPORT = b"<html>" + bytes(range(256)) * 3 + b"</html>"
SHOT = b"\x89PNG" + b"\0" * 10


def staged(data: bytes, name: str) -> StagedFile:
    return StagedFile(name, "text/html", len(data), hashlib.sha256(data).hexdigest())


def upload(upload_id="u1", task_id=12, files=None, at=T0, agent=AGENT) -> Upload:
    files = files or (staged(REPORT, "report.html"), staged(SHOT, "shot.png"))
    return Upload(upload_id, task_id, agent, tuple(files), at, 1)


class UploadStagingContract:
    async def test_an_upload_is_kept_with_nothing_received(self, repository):
        await repository.stage(upload())

        assert await repository.upload("u1") == upload()
        assert await repository.idle_uploads(1) == [upload()]
        assert await repository.upload("nope") is None

    async def test_an_agent_s_uploads_are_listed_without_the_others(self, repository):
        other = AgentLink("box:w6:p2")
        await repository.stage(upload("u1"))
        await repository.stage(upload("u2", agent=other))
        await repository.stage(upload("u3"))

        assert [u.id for u in await repository.uploads(AGENT)] == ["u1", "u3"]
        assert await repository.uploads(other) == [upload("u2", agent=other)]
        assert await repository.uploads(AgentLink("other:w6:p1")) == []
        assert [u.id for u in await repository.idle_uploads(1)] == ["u1", "u2", "u3"]

    async def test_chunks_go_in_order_and_count_as_received(self, repository):
        await repository.stage(upload())

        assert await repository.write_chunk(
            "u1", 0, 0, REPORT[:100], T0 + timedelta(minutes=1)
        )
        assert await repository.write_chunk(
            "u1", 0, 100, REPORT[100:], T0 + timedelta(minutes=2)
        )
        assert await repository.write_chunk(
            "u1", 1, 0, SHOT[:4], T0 + timedelta(minutes=3)
        )

        kept = await repository.upload("u1")
        assert [f.received for f in kept.files] == [len(REPORT), 4]
        assert kept.touched_at == T0 + timedelta(minutes=3)
        assert await repository.read_staged("u1", 0, 0, len(REPORT)) == REPORT
        assert await repository.read_staged("u1", 0, 6, 3) == bytes([0, 1, 2])
        assert await repository.read_staged("u1", 1, 0, 4) == SHOT[:4]
        assert (
            await repository.read_staged("u1", 0, len(REPORT) - 2, 100) == REPORT[-2:]
        )
        assert await repository.read_staged("u1", 0, len(REPORT) + 5, 10) == b""

    async def test_a_file_with_no_chunk_yet_reads_as_nothing_received(self, repository):
        await repository.stage(upload())

        await repository.write_chunk("u1", 1, 0, SHOT[:4], T0)

        assert await repository.read_staged("u1", 0, 0, 10) == b""
        assert (
            await repository.read_staged("u1", 1, 0, 100) == SHOT[:4]
        )  # what was received, never its room
        assert await repository.read_staged("u1", 5, 0, 10) is None

    async def test_a_chunk_out_of_order_or_past_the_size_writes_nothing(
        self, repository
    ):
        await repository.stage(upload())
        await repository.write_chunk("u1", 0, 0, REPORT[:100], T0)

        assert not await repository.write_chunk(
            "u1", 0, 200, REPORT[200:300], T0 + timedelta(minutes=1)
        )  # a gap
        assert not await repository.write_chunk(
            "u1", 0, 0, REPORT[:100], T0 + timedelta(minutes=1)
        )  # again
        assert not await repository.write_chunk(
            "u1", 0, 100, REPORT[100:] + b"more", T0 + timedelta(minutes=1)
        )
        assert not await repository.write_chunk(
            "u1", 2, 0, b"x", T0 + timedelta(minutes=1)
        )  # no such file
        assert not await repository.write_chunk(
            "nope", 0, 0, b"x", T0 + timedelta(minutes=1)
        )

        kept = await repository.upload("u1")
        assert ([f.received for f in kept.files], kept.touched_at) == ([100, 0], T0)

    async def test_committing_adds_every_file_with_its_bytes_and_drops_the_upload(
        self, repository
    ):
        await repository.stage(upload())
        await repository.write_chunk("u1", 0, 0, REPORT, T0)
        await repository.write_chunk("u1", 1, 0, SHOT, T0)

        report, shot = await repository.commit(
            "u1", 12, ["report (2).html", "shot.png"], [], T0, "build"
        )

        assert report == TaskFile(
            report.id,
            12,
            "report (2).html",
            "text/html",
            len(REPORT),
            hashlib.sha256(REPORT).hexdigest(),
            T0,
            "build",
        )
        assert (shot.name, shot.size, shot.added_by) == ("shot.png", len(SHOT), "build")
        assert await repository.of_task(12) == [report, shot]
        assert (await repository.read(report.id), await repository.read(shot.id)) == (
            REPORT,
            SHOT,
        )
        assert (await repository.upload("u1"), await repository.idle_uploads(1)) == (
            None,
            [],
        )

    async def test_committing_replaces_the_files_it_names_at_once(self, repository):
        [mine, old] = await repository.add(
            1, 12, [PDF, FileUpload("report.html", "text/html", b"old")], T0, "build"
        )
        await repository.stage(upload(files=[staged(REPORT, "report.html")]))
        await repository.write_chunk("u1", 0, 0, REPORT, T0)

        [new] = await repository.commit(
            "u1", 12, ["report.html"], [old.id], T0, "build"
        )

        assert await repository.of_task(12) == [mine, new]
        assert (await repository.read(old.id), await repository.read(new.id)) == (
            None,
            REPORT,
        )

    async def test_an_unknown_upload_commits_nothing(self, repository):
        [kept] = await repository.add(1, 12, [PDF], T0, "you")

        assert (
            await repository.commit("nope", 12, ["x"], [kept.id], T0, "build") is None
        )
        assert await repository.of_task(12) == [kept]

    async def test_an_empty_file_commits(self, repository):
        await repository.stage(upload(files=[staged(b"", "empty.txt")]))

        [empty] = await repository.commit("u1", 12, ["empty.txt"], [], T0, "build")

        assert (empty.size, await repository.read(empty.id)) == (0, b"")

    async def test_a_dropped_upload_goes_with_what_it_staged(self, repository):
        await repository.stage(upload())
        await repository.write_chunk("u1", 0, 0, REPORT, T0)

        await repository.drop("u1")
        await repository.drop("u1")

        assert (
            await repository.upload("u1"),
            await repository.read_staged("u1", 0, 0, 10),
        ) == (None, None)
        assert (
            await repository.commit(
                "u1", 12, ["report.html", "shot.png"], [], T0, "build"
            )
            is None
        )

    async def test_a_project_s_idle_uploads_are_listed_and_every_one_without_a_time(
        self, repository
    ):
        await repository.stage(upload("old", at=T0))
        await repository.stage(upload("busy", at=T0))
        await repository.stage(upload("new", at=T0 + timedelta(minutes=9)))
        other = Upload("elsewhere", 30, AGENT, (staged(SHOT, "shot.png"),), T0, 2)
        await repository.stage(other)
        await repository.write_chunk(
            "busy", 0, 0, REPORT[:10], T0 + timedelta(minutes=8)
        )

        assert [
            u.id for u in await repository.idle_uploads(1, T0 + timedelta(minutes=5))
        ] == ["old"]
        assert [u.id for u in await repository.idle_uploads(1)] == [
            "old",
            "busy",
            "new",
        ]
        assert await repository.idle_uploads(2) == [other]

    async def test_a_project_s_files_are_listed_without_the_others(self, repository):
        [mine] = await repository.add(1, 12, [PDF], T0, "you")
        [theirs] = await repository.add(2, 30, [PNG], T0, "you")

        assert (await repository.of_project(1), await repository.of_project(2)) == (
            [mine],
            [theirs],
        )
        assert await repository.of_project(3) == []

    async def test_a_deleted_task_keeps_no_upload_s_files_but_an_upload_commits_to_nothing_else(
        self, repository
    ):
        """An upload names its task: committing it adds to that task only."""
        await repository.stage(upload(task_id=7, files=[staged(SHOT, "shot.png")]))
        await repository.write_chunk("u1", 0, 0, SHOT, T0)

        [shot] = await repository.commit("u1", 7, ["shot.png"], [], T0, "review")

        assert (shot.task_id, await repository.of_task(12)) == (7, [])
