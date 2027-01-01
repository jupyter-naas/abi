"""The contract of the `Work` interface, for every binding: the service in process, and its NATS client.

A binding subclasses `WorkContract` and gives two fixtures:

- `service`: the `WorkService` that serves (on the document adapters of `work_store`, without IAM);
- `work`: the `Work` under test, which reaches `service`: the service itself, or a client.

Each test acts through `work` only, as the engine (`as_service_account("engine")`), and checks what comes back: the
values, and the errors (`WorkNotFound`, `WorkInvalid`, `WorkConflict` with the stored version, `WorkBusy` with the
open task). The schedules' operations (`WorkSchedules`) are part of it. The IAM refusals are in `work_nats_test.py`
(over NATS), `WorkService_iam_test.py` and `WorkService_schedules_test.py` (in process).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    NOT_AVAILABLE,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewSchedule,
    NewTask,
    Project,
    ProjectChanges,
    ScheduleChanges,
    ScheduleChoice,
    TaskChanges,
    TaskState,
    Work,
    WorkBusy,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkSchedules,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
# Binary bytes over several transfer chunks (a chunk is 1 MB at most): every byte value, in an order that repeats
# only every 251 bytes.
FILE = bytes((i * 7) % 251 for i in range(2 * 1024 * 1024 + 123))


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def served(work_store, object_storage) -> Iterator[WorkService]:
    """A serving `WorkService` on the document adapters, without IAM."""
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(work_store, object_storage, lease_seconds=10.0)
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield WorkService(host, InMemoryHistory())
    finally:
        host.stop()


class WorkContract:
    @pytest.fixture
    def service(self, served: WorkService) -> WorkService:
        return served

    @pytest.fixture
    def work(self, service: WorkService) -> Work:
        raise NotImplementedError

    @pytest.fixture(autouse=True)
    def _as_engine(self) -> Iterator[None]:
        with as_service_account("engine"):
            yield

    @pytest.fixture
    def project(self, work: Work) -> Project:
        return work.create_project(WS, NewProject("web"))

    # Projects

    def test_a_project_is_created_read_listed_changed_and_deleted(self, work: Work):
        web = work.create_project(
            WS,
            NewProject(
                "web",
                instructions="Use pytest.",
                use_organisation=False,
                default_branch="main",
            ),
        )
        assert (web.workspace_id, web.name, web.instructions) == (
            WS,
            "web",
            "Use pytest.",
        )
        assert (web.use_workspace, web.use_organisation, web.pull_requests) == (
            True,
            False,
            True,
        )
        assert web.default_branch == "main" and web.workflow_id is not None
        assert work.get_project(web.id) == web
        assert work.list_projects(WS) == [web]
        assert work.list_projects("ws-2") == []

        renamed = work.update_project(web.id, ProjectChanges(name="site", issues=True))
        assert (renamed.name, renamed.instructions, renamed.issues) == (
            "site",
            "Use pytest.",
            True,
        )
        assert renamed.version > web.version

        work.delete_project(web.id)
        with pytest.raises(WorkNotFound):
            work.get_project(web.id)

    def test_a_project_s_instructions_and_setup_are_changed_then_cleared(
        self, work: Work, project: Project
    ):
        setup = "uv sync\nmake install"
        changed = work.update_project(
            project.id, ProjectChanges(instructions="Use pytest.\n", setup=f"{setup}\n")
        )
        assert (changed.instructions, changed.setup) == ("Use pytest.\n", setup)
        renamed = work.update_project(project.id, ProjectChanges(name="site"))
        assert (renamed.instructions, renamed.setup) == ("Use pytest.\n", setup)

        cleared = work.update_project(
            project.id, ProjectChanges(instructions="", setup="")
        )
        assert (cleared.instructions, cleared.setup) == ("", "")
        assert work.get_project(project.id) == cleared

    def test_a_project_s_instructions_and_setup_have_a_limit_in_characters(
        self, work: Work, project: Project
    ):
        full = work.update_project(
            project.id, ProjectChanges(instructions="🙂" * 20_000, setup="🙂" * 4_000)
        )
        assert (len(full.instructions), len(full.setup)) == (20_000, 4_000)
        for changes in (
            ProjectChanges(instructions="🙂" * 20_001),
            ProjectChanges(setup="🙂" * 4_001),
        ):
            with pytest.raises(WorkInvalid, match="limited to"):
                work.update_project(project.id, changes)
        assert work.get_project(project.id) == full

    def test_a_project_with_tasks_is_not_deleted(self, work: Work, project: Project):
        work.create_task(project.id, NewTask("Fix the login"))
        with pytest.raises(WorkInvalid, match="has tasks"):
            work.delete_project(project.id)

    def test_an_unknown_resource_is_not_found(self, work: Work, project: Project):
        for call in (
            lambda: work.get_project(999_999),
            lambda: work.get_task(999_999),
            lambda: work.create_task(999_999, NewTask("Lost")),
            lambda: work.read_file(999_999, 1),
            lambda: work.add_file(999_999, "a.txt", "text/plain", b"a"),
            lambda: work.board("ws-2", project_id=project.id),
        ):
            with pytest.raises(WorkNotFound):
                call()

    # Tasks

    def test_the_board_of_a_task_s_life(self, work: Work, project: Project):
        task = work.create_task(
            project.id,
            NewTask(
                "Fix the login",
                "It fails.",
                stage="ready",
                links=("https://example.com/issue/1",),
            ),
        )
        assert (task.workspace_id, task.project_id, task.stage) == (
            WS,
            project.id,
            "ready",
        )
        assert (task.description, task.links) == (
            "It fails.",
            ("https://example.com/issue/1",),
        )
        assert task.created_at.tzinfo is not None and task.archived_at is None
        other = work.create_task(project.id, NewTask("Write the spec"))

        assert [t.id for t in work.board(WS).tasks] == [other.id, task.id]
        assert [t.id for t in work.board(WS, stage="ready").tasks] == [task.id]
        assert [t.id for t in work.board(WS, project_id=project.id).tasks] == [
            other.id,
            task.id,
        ]

        edited = work.update_task(
            task.id,
            TaskChanges(title="Fix the login page", versions=dict(task.edits)),
        )
        assert edited.title == "Fix the login page" and edited.edits["title"] == 1
        # Links cleared: an empty list is a change, not "keep".
        assert work.update_task(task.id, TaskChanges(links=())).links == ()
        note = work.add_note(task.id, "Check the redirect.")
        assert (note.task_id, note.body) == (task.id, "Check the redirect.")
        link = work.link_tasks(task.id, other.id)
        assert (link.other_id, link.kind, link.landed) == (other.id, "starts", False)
        assert link.title == "Write the spec"

        detail = work.get_task(task.id)
        assert detail.task.title == "Fix the login page"
        assert [n.id for n in detail.notes] == [note.id]
        assert [lk.other_id for lk in detail.links] == [other.id]
        assert "edited" in [e.kind for e in detail.history]

        work.unlink_tasks(task.id, other.id)
        assert work.get_task(task.id).links == ()

        assert work.move_task(task.id, "done").stage == "done"
        archived = work.archive_task(task.id)
        assert archived.archived_at is not None
        assert [t.id for t in work.board(WS, archived=True).tasks] == [task.id]
        assert work.unarchive_task(task.id).archived_at is None

        work.delete_task(other.id)
        with pytest.raises(WorkNotFound):
            work.get_task(other.id)

    def test_a_move_names_the_task_it_goes_before(self, work: Work, project: Project):
        first = work.create_task(project.id, NewTask("First", stage="ready"))
        second = work.create_task(project.id, NewTask("Second", stage="ready"))
        ordered = [t.id for t in work.board(WS, stage="ready").tasks]
        work.move_task(ordered[-1], "ready", before=ordered[0])
        assert [t.id for t in work.board(WS, stage="ready").tasks] == [
            ordered[-1],
            ordered[0],
        ]
        assert {first.id, second.id} == set(ordered)

    def test_an_edit_from_an_old_version_of_a_field_is_a_conflict(
        self, work: Work, service: WorkService, project: Project
    ):
        task = work.create_task(project.id, NewTask("Fix the login"))
        read_at = {"title": task.edits.get("title", 0)}
        # Someone else edits the title after it was read.
        with as_service_account("someone-else"):
            service.update_task(task.id, TaskChanges(title="One", versions=read_at))
        with pytest.raises(
            WorkConflict, match="someone-else changed its title"
        ) as conflict:
            work.update_task(task.id, TaskChanges(title="Two", versions=read_at))
        stored = work.get_task(task.id).task
        assert stored.title == "One"
        # A field's conflict: no task version; the field's edit count is in `edits`.
        assert conflict.value.version is None
        again = work.update_task(
            task.id, TaskChanges(title="Two", versions={"title": stored.edits["title"]})
        )
        assert again.title == "Two"

    def test_a_repeat_of_an_idempotency_key_finds_its_task(
        self, work: Work, project: Project
    ):
        first = work.create_task(project.id, NewTask("Nightly", idempotency_key="k1"))
        again = work.create_task(project.id, NewTask("Nightly", idempotency_key="k1"))
        assert again.id == first.id
        assert first.idempotency_key == f"project/{project.id}/k1"

    def test_a_link_kind_is_starts_or_lands(self, work: Work, project: Project):
        task = work.create_task(project.id, NewTask("Fix the login"))
        other = work.create_task(project.id, NewTask("Write the spec"))
        assert work.link_tasks(task.id, other.id, "lands").kind == "lands"
        with pytest.raises(WorkInvalid, match="'starts' or 'lands'"):
            work.link_tasks(other.id, task.id, "blocks")

    def test_a_stage_that_waits_for_you_is_approved(self, work: Work, project: Project):
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
        with pytest.raises(WorkInvalid, match="no approval"):
            work.approve_stage(work.create_task(project.id, NewTask("Other")).id)
        assert work.approve_stage(task.id, "done").stage == "done"

    # Files

    def test_a_file_s_bytes_come_back_as_they_went(self, work: Work, project: Project):
        task = work.create_task(project.id, NewTask("Fix the login"))
        added = work.add_file(task.id, "trace.bin", "application/octet-stream", FILE)
        assert (added.task_id, added.name, added.size) == (
            task.id,
            "trace.bin",
            len(FILE),
        )
        empty = work.add_file(task.id, "empty.txt", "text/plain", b"")
        assert empty.size == 0

        read = work.read_file(task.id, added.id)
        assert read.file == added and read.data == FILE
        assert work.read_file(task.id, empty.id).data == b""
        assert [f.id for f in work.get_task(task.id).files] == [added.id, empty.id]
        with pytest.raises(WorkNotFound):
            work.read_file(task.id, 999_999)

    def test_a_removed_file_is_gone_and_an_unknown_one_is_not_found(
        self, work: Work, project: Project
    ):
        task = work.create_task(project.id, NewTask("Fix the login"))
        kept = work.add_file(task.id, "keep.txt", "text/plain", b"keep")
        gone = work.add_file(task.id, "gone.txt", "text/plain", b"gone")

        removed = work.remove_file(task.id, gone.id)

        assert removed == gone
        assert [f.id for f in work.get_task(task.id).files] == [kept.id]
        with pytest.raises(WorkNotFound):
            work.read_file(task.id, gone.id)
        with pytest.raises(WorkNotFound):
            work.remove_file(task.id, gone.id)
        with pytest.raises(WorkNotFound):
            work.remove_file(999_999, kept.id)

    def test_a_file_over_25_mb_is_refused(self, work: Work, project: Project):
        task = work.create_task(project.id, NewTask("Fix the login"))
        with pytest.raises(WorkInvalid, match="at most 25 MB"):
            work.add_file(task.id, "big.bin", "", b"\0" * (25 * 1024 * 1024 + 1))
        assert work.get_task(task.id).files == ()

    # Runs

    def test_a_run_starts_and_an_unknown_one_does_not_stop(
        self, work: Work, service: WorkService, project: Project
    ):
        task = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        run = work.start_run(task.id, "build")
        assert (run.task_id, run.agent) == (task.id, "build")
        service.host.run_settled()
        runs = work.get_task(task.id).runs
        assert run.id in [r.id for r in runs]
        # No agent session service is bound here: each start fails, and says why.
        assert all(NOT_AVAILABLE in (r.error or "") for r in runs)
        with pytest.raises(WorkNotFound):
            work.stop_run(task.id, "no-such-run")

    def test_the_board_gives_each_card_its_state(
        self, work: Work, service: WorkService, project: Project
    ):
        first = work.create_task(project.id, NewTask("Write the spec", stage="ready"))
        waiting = work.create_task(project.id, NewTask("Build it", stage="ready"))
        work.link_tasks(waiting.id, first.id)
        work.move_task(waiting.id, "in_progress")
        running = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        work.start_run(running.id, "build")
        service.host.run_settled()

        board = work.board(WS)
        assert [s.task_id for s in board.states] == [t.id for t in board.tasks]
        states = {s.task_id: s for s in board.states}
        assert states[first.id] == TaskState(first.id)
        # Its build waits for the task it comes after: no run starts.
        assert states[waiting.id] == TaskState(waiting.id, None, (first.id,), "starts")
        # Each start fails here (no agent session service): the card keeps the newest of its agent.
        runs = states[running.id].runs
        assert [(r.agent, r.column, r.status) for r in runs] == [
            ("build", "in_progress", "failed")
        ]
        assert runs[0].id == work.get_task(running.id).runs[0].id

        work.move_task(running.id, "done")
        work.archive_task(running.id)
        assert work.board(WS, archived=True).states == (TaskState(running.id),)

    def test_a_task_is_read_without_its_page(self, work: Work, project: Project):
        task = work.create_task(project.id, NewTask("Fix the login"))
        work.add_note(task.id, "a note")

        page, card = work.get_task(task.id), work.get_task(task.id, card_only=True)

        assert len(page.notes) == 1
        assert not (card.notes or card.files or card.links or card.history)
        assert not (card.runs or card.kept)
        assert (card.task.id, card.task.title, card.task.version) == (
            task.id,
            page.task.title,
            page.task.version,
        )
        assert card.task.workspace_id == page.task.workspace_id
        with pytest.raises(WorkNotFound):
            work.get_task(999_999, card_only=True)

    def test_a_board_read_of_named_tasks_gives_them_alone_with_their_states(
        self, work: Work, project: Project
    ):
        first = work.create_task(project.id, NewTask("Write the spec", stage="ready"))
        waiting = work.create_task(project.id, NewTask("Build it", stage="ready"))
        work.link_tasks(waiting.id, first.id)
        work.move_task(waiting.id, "in_progress")
        work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        whole = work.board(WS)
        states = {s.task_id: s for s in whole.states}

        named = work.board(WS, task_ids=[waiting.id, first.id, 999_999])
        assert [t.id for t in named.tasks] == [first.id, waiting.id]
        assert named.states == (states[first.id], states[waiting.id])
        assert [
            t.id
            for t in work.board(
                WS, stage="ready", task_ids=[first.id, waiting.id]
            ).tasks
        ] == [first.id]
        assert work.board(WS, archived=True, task_ids=[first.id]).tasks == ()

    # Workflows

    def test_workflows_are_listed_copied_changed_made_default_and_deleted(
        self, work: Work, project: Project
    ):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        assert work.get_workflow(WS, standard.id) == standard
        assert standard.definition and standard.workspace_id == WS

        copy = work.create_workflow(WS, "Light", copy_of=standard.id)
        assert (copy.name, copy.default) == ("Light", False)
        assert work.create_workflow(WS).name
        definition = {**copy.definition, "name": "Lighter"}
        changed = work.update_workflow(WS, copy.id, definition, copy.version)
        assert changed.name == "Lighter" and changed.version > copy.version
        with pytest.raises(WorkConflict) as conflict:
            work.update_workflow(WS, copy.id, definition, copy.version)
        assert conflict.value.version == changed.version

        assert work.set_default_workflow(WS, copy.id).default is True
        work.set_default_workflow(WS, standard.id)
        work.delete_workflow(WS, copy.id)
        assert copy.id not in [w.id for w in work.list_workflows(WS)]
        with pytest.raises(WorkNotFound):
            work.get_workflow(WS, copy.id)

    def test_a_workflow_the_rules_refuse_is_invalid(self, work: Work, project: Project):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        with pytest.raises(WorkInvalid):
            work.update_workflow(
                WS, standard.id, {"name": "Broken", "columns": []}, standard.version
            )

    # Schedules

    def test_a_schedule_is_created_read_listed_changed_and_deleted(
        self, work: Any, project: Project
    ):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id,
            NewSchedule(
                "Nightly report",
                "0 2 * * *",
                "Europe/Paris",
                description="Sum up the day.",
                stage="ready",
                links=("https://example.com/report",),
                lands=False,
                choice=ScheduleChoice("provider-a", model="model-a", effort="high"),
            ),
        )
        assert (made.project_id, made.workspace_id, made.title) == (
            project.id,
            WS,
            "Nightly report",
        )
        assert (made.cron, made.timezone, made.stage, made.lands) == (
            "0 2 * * *",
            "Europe/Paris",
            "ready",
            False,
        )
        assert made.links == ("https://example.com/report",)
        assert made.choice == ScheduleChoice("provider-a", "model-a", "high")
        # Its owner is the caller (the engine in process, the client's token over NATS).
        assert made.owner_id in ("engine", "api") and made.paused is False
        assert made.next_run is not None and made.next_run > datetime.now(UTC)
        assert made.last_run is None and made.files == ()
        assert schedules.get_schedule(made.id) == made
        assert schedules.list_schedules(WS) == [made]
        assert schedules.list_schedules(WS, project.id) == [made]
        assert schedules.list_schedules("ws-2") == []

        other = work.create_project(WS, NewProject("api"))
        changed = schedules.update_schedule(
            made.id,
            ScheduleChanges(title="Weekly report", links=(), clear=("stage", "choice")),
            made.version,
        )
        assert (changed.title, changed.links, changed.choice) == (
            "Weekly report",
            (),
            None,
        )
        # A cleared stage is the workflow's first column.
        assert changed.stage not in (None, "ready")
        assert changed.description == "Sum up the day." and changed.lands is False
        assert changed.version > made.version
        moved = schedules.update_schedule(made.id, ScheduleChanges(project_id=other.id))
        assert moved.project_id == other.id
        assert schedules.list_schedules(WS, project.id) == []
        assert [s.id for s in schedules.list_schedules(WS, other.id)] == [made.id]

        schedules.delete_schedule(made.id)
        with pytest.raises(WorkNotFound):
            schedules.get_schedule(made.id)
        assert schedules.list_schedules(WS) == []

    def test_a_schedule_is_paused_resumed_and_handed_over(
        self, work: Any, project: Project
    ):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
        paused = schedules.pause_schedule(made.id)
        assert paused.paused is True and paused.next_run is None
        assert paused.paused_reason is None
        resumed = schedules.resume_schedule(made.id)
        assert resumed.paused is False and resumed.next_run is not None
        handed = schedules.hand_over_schedule(made.id, "usr_bob")
        assert handed.owner_id == "usr_bob"
        with pytest.raises(WorkInvalid):
            schedules.hand_over_schedule(made.id, "  ")

    def test_a_run_now_makes_a_task_and_is_busy_while_it_is_open(
        self, work: Any, project: Project
    ):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id,
            NewSchedule("Report", "@daily", "UTC", description="Sum up the day."),
        )
        ran = schedules.run_schedule(made.id)
        assert ran.latest_task is not None and ran.last_run is not None
        assert ran.last_run.task_id == ran.latest_task
        assert ran.last_run.outcome == f"created #{ran.latest_task}"
        task = work.get_task(ran.latest_task).task
        # The template's title, then the date of the run (`titles.run_title`).
        assert task.title.startswith("Report")
        assert (task.project_id, task.owner_id) == (project.id, made.owner_id)
        with pytest.raises(WorkBusy) as busy:
            schedules.run_schedule(made.id)
        assert busy.value.task_id == ran.latest_task
        # Once that task is closed (in its final column), a run makes the next one.
        work.move_task(task.id, "done")
        again = schedules.run_schedule(made.id)
        assert again.latest_task not in (None, task.id)

    def test_a_schedule_changed_since_it_was_read_is_a_conflict(
        self, work: Any, project: Project
    ):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
        changed = schedules.update_schedule(made.id, ScheduleChanges(title="Other"))
        with pytest.raises(WorkConflict) as conflict:
            schedules.update_schedule(
                made.id, ScheduleChanges(title="Mine"), made.version
            )
        assert conflict.value.version == changed.version
        assert schedules.get_schedule(made.id).title == "Other"

    def test_an_invalid_schedule_says_why(self, work: Any, project: Project):
        schedules: WorkSchedules = work
        with pytest.raises(WorkInvalid, match="cron|field"):
            schedules.create_schedule(
                project.id, NewSchedule("Report", "every day", "UTC")
            )
        with pytest.raises(WorkInvalid):
            schedules.create_schedule(
                project.id, NewSchedule("Report", "@daily", "Mars/Olympus")
            )
        made = schedules.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
        with pytest.raises(WorkInvalid):
            schedules.update_schedule(made.id, ScheduleChanges(clear=("title",)))
        with pytest.raises(WorkInvalid):
            schedules.preview_schedule(WS, "61 * * * *", "UTC")
        with pytest.raises(WorkInvalid):
            schedules.preview_schedule(WS, "@daily", "UTC", 0)
        assert schedules.list_schedules(WS) == [schedules.get_schedule(made.id)]

    def test_a_preview_gives_the_next_due_times(self, work: Any, project: Project):
        schedules: WorkSchedules = work
        due = schedules.preview_schedule(WS, "30 8 * * *", "Europe/Paris")
        assert len(due) == 3 and due == sorted(due)
        assert all(at.tzinfo is not None and at > datetime.now(UTC) for at in due)
        assert [at.astimezone(UTC).minute for at in due] == [30, 30, 30]
        assert len(schedules.preview_schedule(WS, "@hourly", "UTC", 5)) == 5
        # For a project of the workspace: the same times.
        assert [
            at.astimezone(UTC).minute
            for at in schedules.preview_schedule(
                WS, "30 8 * * *", "Europe/Paris", project_id=project.id
            )
        ] == [30, 30, 30]
        with pytest.raises(WorkNotFound):
            schedules.preview_schedule(WS, "@daily", "UTC", project_id=999_999)

    def test_a_schedule_file_s_bytes_come_back_as_they_went(
        self, work: Any, project: Project
    ):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
        added = schedules.add_schedule_file(
            made.id, "trace.bin", "application/octet-stream", FILE
        )
        assert (added.schedule_id, added.name, added.size) == (
            made.id,
            "trace.bin",
            len(FILE),
        )
        empty = schedules.add_schedule_file(made.id, "empty.txt", "text/plain", b"")
        read = schedules.read_schedule_file(made.id, added.id)
        assert read.file == added and read.data == FILE
        assert schedules.read_schedule_file(made.id, empty.id).data == b""
        assert [f.id for f in schedules.get_schedule(made.id).files] == [
            added.id,
            empty.id,
        ]
        removed = schedules.remove_schedule_file(made.id, empty.id)
        assert removed.id == empty.id
        assert [f.id for f in schedules.get_schedule(made.id).files] == [added.id]
        with pytest.raises(WorkNotFound):
            schedules.read_schedule_file(made.id, empty.id)
        with pytest.raises(WorkNotFound):
            schedules.remove_schedule_file(made.id, empty.id)

    def test_a_schedule_file_over_25_mb_is_refused(self, work: Any, project: Project):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
        with pytest.raises(WorkInvalid, match="at most 25 MB"):
            schedules.add_schedule_file(
                made.id, "big.bin", "", b"\0" * (25 * 1024 * 1024 + 1)
            )
        assert schedules.get_schedule(made.id).files == ()

    def test_an_unknown_schedule_is_not_found(self, work: Any, project: Project):
        schedules: WorkSchedules = work
        for call in (
            lambda: schedules.get_schedule(999_999),
            lambda: schedules.update_schedule(999_999, ScheduleChanges(title="x")),
            lambda: schedules.pause_schedule(999_999),
            lambda: schedules.resume_schedule(999_999),
            lambda: schedules.run_schedule(999_999),
            lambda: schedules.hand_over_schedule(999_999, "usr_bob"),
            lambda: schedules.delete_schedule(999_999),
            lambda: schedules.add_schedule_file(999_999, "a.txt", "text/plain", b"a"),
            lambda: schedules.remove_schedule_file(999_999, 1),
            lambda: schedules.read_schedule_file(999_999, 1),
            lambda: schedules.create_schedule(
                999_999, NewSchedule("Lost", "@daily", "UTC")
            ),
            lambda: schedules.list_schedules("ws-2", project.id),
        ):
            with pytest.raises(WorkNotFound):
                call()

    def test_each_schedule_read_gives_what_the_service_reads(
        self, work: Any, service: WorkService, project: Project
    ):
        schedules: WorkSchedules = work
        made = schedules.create_schedule(
            project.id,
            NewSchedule("Report", "@daily", "UTC", choice=ScheduleChoice("p")),
        )
        schedules.add_schedule_file(made.id, "brief.md", "text/markdown", b"# Brief")
        schedules.run_schedule(made.id)
        reads: list[tuple[Any, Any]] = [
            (schedules.list_schedules(WS), service.list_schedules(WS)),
            (schedules.get_schedule(made.id), service.get_schedule(made.id)),
            (
                schedules.preview_schedule(WS, "@daily", "UTC"),
                service.preview_schedule(WS, "@daily", "UTC"),
            ),
        ]
        for through, local in reads:
            assert through == local

    # What the binding gives is what the service gives

    def test_each_read_gives_what_the_service_reads(
        self, work: Work, service: WorkService, project: Project
    ):
        task = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        # Both in Ready, where no agent starts: a run the host starts meanwhile would change the board between reads.
        other = work.create_task(project.id, NewTask("Write the spec", stage="ready"))
        work.link_tasks(task.id, other.id)
        work.add_note(task.id, "Check the redirect.")
        work.add_file(task.id, "spec.md", "text/markdown", b"# Spec")
        work.update_task(task.id, TaskChanges(summary="Done soon."))
        # The run of the task in Scoping starts in the background: settled first, or one read sees it and the other
        # does not.
        service.host.run_settled()
        reads: list[tuple[Any, Any]] = [
            (work.list_projects(WS), service.list_projects(WS)),
            (work.get_project(project.id), service.get_project(project.id)),
            (work.board(WS), service.board(WS)),
            (work.get_task(task.id), service.get_task(task.id)),
            (work.list_workflows(WS), service.list_workflows(WS)),
        ]
        for through, local in reads:
            assert through == local
