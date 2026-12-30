"""Generic tests every TaskAgents adapter must pass. Provide an `agents` fixture holding task 44 of project 3, in
`in_progress` on a workflow where agents move it to `review` and only the owner to `done` (which lands), with a live
run `s7` of its `build` agent on the agent session `a7`, whose open request is "Allow? (y/n)", and an ended run `s6` of
the same agent on the agent session `a6`; and task 45 of project 3 in `done`, landing on, whose latest landing failed
because its pull request, number 7, was closed on the forge. `s7` takes a reminder, and `s6` a resume.
Project 3's new tasks follow Standard (Incoming, Scoping, Ready, then In progress, which builds); there is
no project 42. Neither task comes after another yet."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import ActionRefused


class TaskAgentsContract:
    async def link_notes(self, agents, task_id: int) -> list[str]:
        """The notes on the task that say who linked it: each adapter's test reads them where it keeps them."""
        raise NotImplementedError

    async def run_acts(self, agents) -> list[tuple[str, str]]:
        """The reminders and the resumes that reached the runs, `(op, run id)`, in their order."""
        raise NotImplementedError

    async def test_an_unknown_task_is_none(self, agents):
        assert await agents.task(999) is None

    async def test_a_task_comes_with_its_columns_moves_and_sessions(self, agents):
        task = await agents.task(44)

        assert (task.id, task.project_id, task.stage) == (44, 3, "in_progress")
        assert "review" in task.moves and "done" not in task.moves
        assert task.column("done").lands
        session = next(s for s in task.sessions if s.id == "s7")
        assert (session.agent, session.session_id, session.live) == (
            "build",
            "a7",
            True,
        )

    async def test_the_session_is_read_from_its_agent_session(self, agents):
        assert "Allow? (y/n)" in await agents.session("a7", 20)

    async def test_an_agent_session_unknown_is_refused(self, agents):
        with pytest.raises(ActionRefused):
            await agents.session("a9", 20)

    # A reminder and a resume name a task and a run of it

    async def test_a_run_of_the_task_is_reminded_or_resumed(self, agents):
        await agents.remind(44, "s7")
        await agents.resume(44, "s6")

        assert await self.run_acts(agents) == [("remind", "s7"), ("resume", "s6")]

    @pytest.mark.parametrize("op", ["remind", "resume"])
    @pytest.mark.parametrize(
        ("task_id", "run_id"),
        [(999, "s7"), (45, "s7"), (44, "s99"), (44, "a7")],
        ids=[
            "an-unknown-task",
            "a-run-of-another-task",
            "an-unknown-run",
            "an-agent-session-s-id",
        ],
    )
    async def test_what_is_not_a_run_of_the_task_is_refused(
        self, agents, op, task_id, run_id
    ):
        with pytest.raises(ActionRefused, match=f"#{task_id}"):
            await getattr(agents, op)(task_id, run_id)
        assert await self.run_acts(agents) == []

    async def test_a_note_lands_on_the_task(self, agents):
        await agents.note(44, "coordinator", "The builder is unstuck.")

    async def test_a_note_on_no_task_is_refused(self, agents):
        with pytest.raises(ActionRefused):
            await agents.note(999, "coordinator", "Nobody reads this.")

    async def test_a_move_goes_along_an_agents_edge_only(self, agents):
        with pytest.raises(ActionRefused):
            await agents.move(44, "done", "in_progress", "The acme/web coordinator")

        await agents.move(44, "review", "in_progress", "The acme/web coordinator")

        assert (await agents.task(44)).stage == "review"

    async def test_a_task_whose_landing_failed_reads_so_with_landing_on(self, agents):
        task = await agents.task(45)

        assert (task.stage, task.lands, task.landing, task.held) == (
            "done",
            True,
            "failed",
            None,
        )
        assert "PR #7" in task.landing_error

    async def test_a_closed_pull_request_is_reopened_then_the_landing_retried(
        self, agents
    ):
        assert await agents.reopen_pull(45) == 7

        await agents.retry_landing(45)

        assert (await agents.task(45)).landing == "landing"

    async def test_a_task_without_a_closed_pull_request_has_none_to_reopen(
        self, agents
    ):
        with pytest.raises(ActionRefused):
            await agents.reopen_pull(44)

    async def test_a_landing_is_retried_only_where_the_task_lands(self, agents):
        with pytest.raises(ActionRefused):
            await agents.retry_landing(44)
        with pytest.raises(ActionRefused):
            await agents.retry_landing(999)

    async def test_a_move_from_a_column_the_task_left_is_refused(self, agents):
        with pytest.raises(ActionRefused):
            await agents.move(44, "review", "scoping", "The acme/web coordinator")
        assert (await agents.task(44)).stage == "in_progress"

    # A coordinator creates a task

    async def test_a_new_task_goes_to_the_project_s_incoming(self, agents):
        created = await agents.new_task(
            3, "Export as CSV", "The owner asked.", None, "The organisation coordinator"
        )

        assert (created.title, created.column) == ("Export as CSV", "Incoming")
        task = await agents.task(created.task_id)
        assert (task.project_id, task.title, task.stage) == (
            3,
            "Export as CSV",
            "incoming",
        )

    async def test_a_new_task_goes_to_a_column_named_left_of_the_first_that_builds(
        self, agents
    ):
        created = await agents.new_task(
            3, "Plan it", "", "ready", "The organisation coordinator"
        )

        assert created.column == "Ready"
        assert (await agents.task(created.task_id)).stage == "ready"

    async def test_a_new_task_in_a_column_that_builds_is_refused(self, agents):
        with pytest.raises(ActionRefused, match="Incoming, Scoping or Ready"):
            await agents.new_task(
                3, "Too far", "", "in_progress", "The organisation coordinator"
            )

    async def test_a_new_task_in_no_project_is_refused(self, agents):
        with pytest.raises(ActionRefused, match="No project 42"):
            await agents.new_task(
                42, "Nowhere", "", None, "The organisation coordinator"
            )

    @pytest.mark.parametrize(
        "column", ["in-progress", "In progress", "IN_PROGRESS", "review"]
    )
    async def test_a_new_task_in_a_column_that_builds_or_later_is_refused_however_it_is_spelled(
        self, agents, column
    ):
        with pytest.raises(
            ActionRefused, match="not in (In progress|Review): the owner moves them on"
        ):
            await agents.new_task(
                3, "Too far", "", column, "The organisation coordinator"
            )

    @pytest.mark.parametrize(
        ("column", "label"),
        [("SCOPING", "Scoping"), ("  ready ", "Ready"), ("Incoming", "Incoming")],
    )
    async def test_a_new_task_s_column_is_named_by_id_or_label_in_any_case(
        self, agents, column, label
    ):
        assert (
            await agents.new_task(3, "Plan", "", column, "The organisation coordinator")
        ).column == label

    async def test_a_column_the_workflow_doesn_t_have_is_refused_naming_the_allowed_ones(
        self, agents
    ):
        with pytest.raises(
            ActionRefused,
            match=r"has no column 'nowhere': a coordinator creates tasks in Incoming, Scoping or Ready",
        ):
            await agents.new_task(
                3, "Lost", "", "nowhere", "The organisation coordinator"
            )

    async def test_a_new_task_repeated_with_its_key_is_the_task_the_first_one_made(
        self, agents
    ):
        who = "The organisation coordinator"
        first = await agents.new_task(3, "Export", "", None, who, idempotency_key="k1")
        again = await agents.new_task(3, "Export", "", None, who, idempotency_key="k1")
        other = await agents.new_task(3, "Export", "", None, who, idempotency_key="k2")

        assert again == first and other.task_id != first.task_id

    async def test_a_key_is_found_with_its_project_and_task(self, agents):
        who = "The organisation coordinator"
        assert await agents.made_with("k1") is None

        first = await agents.new_task(3, "Export", "", None, who, idempotency_key="k1")

        assert await agents.made_with("k1") == (3, first)
        with pytest.raises(ActionRefused, match="another project"):
            await agents.new_task(4, "Export", "", None, who, idempotency_key="k1")

    # Links a coordinator sets on your behalf

    async def test_a_link_is_set_changed_and_removed(self, agents):
        assert await agents.link(44, 45, False, "The organisation coordinator") is True
        assert (
            await agents.link(44, 45, True, "The organisation coordinator") is True
        )  # the other kind: the same link, changed

        assert await agents.unlink(44, 45, "The organisation coordinator") is True
        assert await agents.unlink(44, 45, "The organisation coordinator") is False

    async def test_linking_again_with_the_same_kind_changes_and_notes_nothing(
        self, agents
    ):
        await agents.link(44, 45, True, "The organisation coordinator")
        before = await self.link_notes(agents, 44)

        assert await agents.link(44, 45, True, "The organisation coordinator") is False

        assert await self.link_notes(agents, 44) == before
        assert await agents.unlink(44, 45, "The organisation coordinator") is True

    async def test_a_loop_itself_and_an_unknown_task_are_refused(self, agents):
        await agents.link(44, 45, False, "The organisation coordinator")

        with pytest.raises(ActionRefused, match="#45 can't come after #44"):
            await agents.link(45, 44, True, "The organisation coordinator")
        with pytest.raises(ActionRefused, match="itself"):
            await agents.link(44, 44, False, "The organisation coordinator")
        with pytest.raises(ActionRefused, match="999"):
            await agents.link(44, 999, False, "The organisation coordinator")
