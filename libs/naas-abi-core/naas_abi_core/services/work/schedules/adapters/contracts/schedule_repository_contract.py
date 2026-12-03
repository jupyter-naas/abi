"""Generic tests every ScheduleRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.domain.models import (
    LastRun,
    Schedule,
    ScheduleChanged,
    StartChoice,
    Template,
)

T0 = datetime(2026, 10, 18, 9, 0, tzinfo=UTC)
PDF = FileUpload("spec.pdf", "application/pdf", b"%PDF-1.7\n" + bytes(range(256)) * 4)
PNG = FileUpload("shot.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"\0" * 100)


def draft(**changes) -> Schedule:
    """A schedule not stored yet: its id is the repository's to give."""
    template = Template(1, 2, "ready", "Security audit")
    return Schedule(0, template, "0 8 * * 1", "Europe/Paris", T0, T0, T0, **changes)


class ScheduleRepositoryContract:
    async def test_a_schedule_gets_an_id_and_keeps_every_field(self, repository):
        template = Template(
            3,
            5,
            "review",
            "Audit",
            "Why\nHow",
            ("https://example.com/a",),
            "release",
            False,
            False,
            None,
            StartChoice("codex", "gpt-6.1-sol", "high"),
        )
        last = LastRun(
            T0 + timedelta(days=7), T0 + timedelta(days=7, seconds=3), 41, "caught up"
        )
        added = await repository.add(
            dataclasses.replace(
                draft(paused=True, last_run=last, latest_task=41),
                id=99,
                template=template,
                cron="@weekly",
            )
        )

        assert added.id != 99
        assert added == dataclasses.replace(
            draft(paused=True, last_run=last, latest_task=41),
            id=added.id,
            template=template,
            cron="@weekly",
        )
        assert await repository.schedule(added.id) == added
        assert await repository.schedules() == [added]

    async def test_a_schedule_keeps_its_owner_and_changes_hands_when_saved(
        self, repository
    ):
        mine, no_one_s = (
            await repository.add(draft(owner_id="user:3")),
            await repository.add(draft()),
        )

        await repository.save(dataclasses.replace(mine, owner_id="user:4"))

        assert (
            (await repository.schedule(mine.id)).owner_id,
            (await repository.schedule(no_one_s.id)).owner_id,
        ) == ("user:4", None)

    async def test_a_schedule_keeps_why_the_work_service_paused_it(self, repository):
        added = await repository.add(
            draft(
                paused=True,
                paused_reason="Paused: its owner no longer works on its project.",
            )
        )

        assert (
            await repository.schedule(added.id)
        ).paused_reason == "Paused: its owner no longer works on its project."
        await repository.save(
            dataclasses.replace(added, paused=False, paused_reason=None)
        )
        assert (await repository.schedule(added.id)).paused_reason is None

    async def test_a_new_branch_keeps_where_to_make_it_from(self, repository):
        template = Template(
            1, 2, "ready", "t", new_branch=True, new_from="origin/develop"
        )
        added = await repository.add(dataclasses.replace(draft(), template=template))

        assert (await repository.schedule(added.id)).template == template

    async def test_schedules_come_oldest_first_and_an_unknown_one_is_none(
        self, repository
    ):
        first, second = (
            await repository.add(draft()),
            await repository.add(draft(paused=True)),
        )

        assert [s.id for s in await repository.schedules()] == [first.id, second.id]
        assert second.id != first.id
        assert await repository.schedule(404) is None

    async def test_the_ids_come_oldest_first_without_anything_else(self, repository):
        assert await repository.ids() == []
        first, second = (
            await repository.add(draft(), [PDF]),
            await repository.add(draft()),
        )
        await repository.delete(first.id)
        third = await repository.add(draft())

        assert await repository.ids() == [second.id, third.id]

    async def test_a_schedule_without_a_last_run_or_a_choice_keeps_none(
        self, repository
    ):
        added = await repository.add(draft())

        found = await repository.schedule(added.id)
        assert (
            found.last_run,
            found.latest_task,
            found.template.choice,
            found.files,
        ) == (None, None, None, ())

    async def test_saving_replaces_a_schedule_and_leaves_the_others_and_its_files_alone(
        self, repository
    ):
        one = await repository.add(draft(), [PDF])
        other = await repository.add(draft())
        last = LastRun(
            T0 + timedelta(days=7), T0 + timedelta(days=7, seconds=1), 8, "created #8"
        )

        await repository.save(
            dataclasses.replace(
                one,
                template=dataclasses.replace(
                    one.template, title="Renamed", choice=StartChoice("claude")
                ),
                cron="0 9 * * *",
                timezone="UTC",
                paused=True,
                cursor=T0 + timedelta(days=7),
                updated_at=T0 + timedelta(days=8),
                last_run=last,
                latest_task=8,
                files=(),  # files change through their own operations
                created_at=T0 + timedelta(days=99),  # and it was made when it was made
            )
        )

        saved = await repository.schedule(one.id)
        assert (
            saved.template.title,
            saved.template.choice,
            saved.cron,
            saved.timezone,
            saved.paused,
        ) == (
            "Renamed",
            StartChoice("claude"),
            "0 9 * * *",
            "UTC",
            True,
        )
        assert (saved.cursor, saved.updated_at, saved.last_run, saved.latest_task) == (
            T0 + timedelta(days=7),
            T0 + timedelta(days=8),
            last,
            8,
        )
        assert saved.created_at == T0
        assert [f.name for f in saved.files] == ["spec.pdf"]
        assert await repository.schedule(other.id) == other

    async def test_saving_a_last_run_that_is_gone_clears_it(self, repository):
        added = await repository.add(
            draft(last_run=LastRun(T0, T0, None, "failed: no model"))
        )

        await repository.save(dataclasses.replace(added, last_run=None))

        assert (await repository.schedule(added.id)).last_run is None

    async def test_saving_one_that_is_gone_raises(self, repository):
        added = await repository.add(draft())
        await repository.delete(added.id)

        with pytest.raises(LookupError):
            await repository.save(added)

    async def test_files_come_with_the_schedule_and_keep_their_bytes(self, repository):
        added = await repository.add(draft(), [PDF, PNG])

        assert [
            (f.name, f.content_type, f.size, f.sha256, f.added_at) for f in added.files
        ] == [
            (
                "spec.pdf",
                "application/pdf",
                len(PDF.data),
                hashlib.sha256(PDF.data).hexdigest(),
                T0,
            ),
            ("shot.png", "image/png", len(PNG.data), PNG.sha256, T0),
        ]
        assert {f.schedule_id for f in added.files} == {added.id}
        assert [await repository.read_file(f.id) for f in added.files] == [
            PDF.data,
            PNG.data,
        ]
        assert (await repository.schedule(added.id)).files == added.files
        assert (await repository.schedules())[0].files == added.files

    async def test_reads_take_a_byte_range(self, repository):
        [pdf] = (await repository.add(draft(), [PDF])).files

        assert await repository.read_file(pdf.id, 0, 4) == b"%PDF"
        assert await repository.read_file(pdf.id, 9, 3) == bytes([0, 1, 2])
        assert await repository.read_file(pdf.id, len(PDF.data) - 2) == PDF.data[-2:]
        assert await repository.read_file(pdf.id, len(PDF.data)) == b""

    async def test_an_empty_file_is_a_file(self, repository):
        [empty] = (
            await repository.add(draft(), [FileUpload("empty.txt", "text/plain", b"")])
        ).files

        assert (empty.size, await repository.read_file(empty.id)) == (0, b"")

    async def test_files_are_added_to_a_schedule_and_found_by_their_id(
        self, repository
    ):
        added = await repository.add(draft(), [PDF])
        other = await repository.add(draft())

        [png] = await repository.add_files(added.id, [PNG], T0 + timedelta(hours=1))

        assert png.added_at == T0 + timedelta(hours=1)
        assert await repository.file(png.id) == png
        assert [f.name for f in (await repository.schedule(added.id)).files] == [
            "spec.pdf",
            "shot.png",
        ]
        assert (await repository.schedule(other.id)).files == ()
        assert await repository.file(404) is None
        assert await repository.read_file(404) is None

    async def test_a_file_goes_alone(self, repository):
        pdf, png = (await repository.add(draft(), [PDF, PNG])).files

        await repository.delete_file(pdf.id)

        assert await repository.file(pdf.id) is None
        assert await repository.read_file(pdf.id) is None
        assert [f.id for f in (await repository.schedule(png.schedule_id)).files] == [
            png.id
        ]
        assert await repository.read_file(png.id) == PNG.data

    async def test_deleting_a_schedule_deletes_its_files_and_only_its_own(
        self, repository
    ):
        gone = await repository.add(draft(), [PDF])
        kept = await repository.add(draft(), [PNG])

        await repository.delete(gone.id)

        assert await repository.schedule(gone.id) is None
        assert await repository.file(gone.files[0].id) is None
        assert await repository.read_file(gone.files[0].id) is None
        assert await repository.schedules() == [kept]
        assert await repository.read_file(kept.files[0].id) == PNG.data

    async def test_deleting_one_that_is_gone_changes_nothing(self, repository):
        kept = await repository.add(draft())

        await repository.delete(404)

        assert await repository.schedules() == [kept]

    async def test_ids_are_never_given_again(self, repository):
        first = await repository.add(draft())
        await repository.delete(first.id)

        assert (await repository.add(draft())).id != first.id

    async def test_a_save_gives_the_schedule_as_stored_with_a_new_version(
        self, repository
    ):
        added = await repository.add(draft())

        saved = await repository.save(dataclasses.replace(added, paused=True))

        assert saved == dataclasses.replace(added, paused=True)
        assert saved.version > added.version > 0
        assert (await repository.schedule(added.id)).version == saved.version

    async def test_a_save_of_a_schedule_changed_since_it_was_read_is_refused(
        self, repository
    ):
        read = await repository.add(draft())
        await repository.save(dataclasses.replace(read, paused=True))

        with pytest.raises(ScheduleChanged):
            await repository.save(dataclasses.replace(read, cron="@daily"))

        found = await repository.schedule(read.id)
        assert (found.paused, found.cron) == (True, "0 8 * * 1")
        # Version 0: not read from the store, it replaces whatever is stored.
        await repository.save(dataclasses.replace(found, cron="@daily", version=0))
        assert (await repository.schedule(read.id)).cron == "@daily"

    async def test_files_added_since_a_schedule_was_read_make_its_save_stale(
        self, repository
    ):
        read = await repository.add(draft())
        await repository.add_files(read.id, [PDF], T0)

        with pytest.raises(ScheduleChanged):
            await repository.save(dataclasses.replace(read, paused=True))

    async def test_a_schedule_moved_to_another_project_keeps_its_id_its_files_and_its_place(
        self, repository
    ):
        first = await repository.add(draft(), [PDF])
        second = await repository.add(draft())
        moved_template = dataclasses.replace(
            first.template, project_id=3, workflow_id=7
        )

        moved = await repository.save(
            dataclasses.replace(first, template=moved_template)
        )

        assert (moved.id, moved.template, moved.files) == (
            first.id,
            moved_template,
            first.files,
        )
        assert await repository.schedule(first.id) == moved
        assert await repository.schedules() == [moved, second]
        assert await repository.ids() == [first.id, second.id]
        assert await repository.read_file(first.files[0].id) == PDF.data
        assert await repository.file(first.files[0].id) == first.files[0]
        with pytest.raises(ScheduleChanged):
            await repository.save(dataclasses.replace(first, paused=True))
        await repository.save(dataclasses.replace(moved, paused=True))
        assert (await repository.schedule(first.id)).paused

    async def test_adding_files_to_a_schedule_that_is_gone_raises(self, repository):
        gone = await repository.add(draft())
        await repository.delete(gone.id)

        with pytest.raises(LookupError):
            await repository.add_files(gone.id, [PDF], T0)
        assert await repository.ids() == []

    async def test_a_schedule_deleted_before_its_move_is_saved_stays_deleted(
        self, repository
    ):
        read = await repository.add(draft(), [PDF])
        await repository.delete(read.id)

        with pytest.raises(LookupError):
            await repository.save(
                dataclasses.replace(
                    read, template=dataclasses.replace(read.template, project_id=3)
                )
            )

        assert (await repository.schedule(read.id), await repository.ids()) == (
            None,
            [],
        )
        assert await repository.read_file(read.files[0].id) is None
