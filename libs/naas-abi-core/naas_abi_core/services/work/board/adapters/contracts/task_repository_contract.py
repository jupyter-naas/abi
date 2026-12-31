"""Generic tests every TaskRepository adapter must pass. Subclass and provide a `repository` fixture."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.domain.models import (
    AgentChoice,
    AgentLink,
    AgentStay,
    InvalidTask,
    SubtaskDraft,
    Task,
    TaskChanged,
    TaskExists,
    TaskNotFound,
)
from naas_abi_core.services.work.store.ops import STAGE_OPS_KEPT, new_op_id, stage_op

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)


class TaskRepositoryContract:
    async def test_creation_saves_choices_and_agent_together(self, repository):
        choices = {"scoping": AgentChoice("codex", "gpt-6.1-sol", "high")}
        agent = AgentLink("mac:w1:p1")
        task = await repository.add(1, "t", "", (), "scoping", 1.0, T0, agent, choices)

        saved = await repository.get(task.id)
        assert saved == task
        assert saved.choices == choices
        assert saved.agents == (agent,)
        assert saved.stays == {agent: AgentStay("scoping", T0, by_hand=True)}

    async def test_the_last_rank_of_a_column_is_of_its_tasks_on_the_board(
        self, repository
    ):
        await repository.add(1, "a", "", (), "ready", 1.0, T0)
        last = await repository.add(1, "b", "", (), "ready", 3.0, T0)
        await repository.add(1, "c", "", (), "review", 8.0, T0)
        await repository.add(2, "d", "", (), "ready", 9.0, T0)
        gone = await repository.add(1, "e", "", (), "ready", 7.0, T0)
        await repository.save_many([dataclasses.replace(gone, archived_at=T0)])

        assert await repository.last_rank(1, "ready") == 3.0
        assert await repository.last_rank(1, "ready", but=(last.id,)) == 1.0
        assert await repository.last_rank(1, "done") is None

    async def test_an_agent_s_task_is_found_by_its_link(self, repository):
        agent = AgentLink("mac:w1:p1")
        await repository.add(1, "other", "", (), "scoping", 1.0, T0)
        task = await repository.add(1, "t", "", (), "scoping", 2.0, T0, agent, {})

        assert (await repository.of_agent(agent)).id == task.id
        assert await repository.of_agent(AgentLink("mac:w9:p1")) is None
        assert await repository.of_agent(AgentLink("pi:w1:p1")) is None

    async def test_tasks_get_ids_and_keep_every_field(self, repository):
        task = await repository.add(
            project_id=3,
            title="Fix login",
            description="## Steps\n- [ ] repro",
            links=("https://git.example.com/acme/web/issues/4",),
            stage="scoping",
            rank=1024.0,
            now=T0,
        )

        assert task == Task(
            id=task.id,
            project_id=3,
            title="Fix login",
            description="## Steps\n- [ ] repro",
            links=("https://git.example.com/acme/web/issues/4",),
            stage="scoping",
            rank=1024.0,
            agents=(),
            created_at=T0,
            updated_at=T0,
            choices={},
            stage_since=T0,
            in_progress_since=None,
            started_at=None,
            send_backs=0,
            landing_refusals=0,
            archived_at=None,
            archived_by=None,
            parent_id=None,
            after=(),
            parallel=3,
            target=None,
            base=None,
            lands=True,
            landed=False,
            summary="",
            summary_by=None,
            summary_at=None,
        )
        assert await repository.get(task.id) == task
        assert await repository.get(9999) is None

    async def test_saving_updates_a_task(self, repository):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)

        changed = Task(
            **{
                **task.__dict__,
                "title": "b",
                "stage": "review",
                "agents": (AgentLink("mac:w2:p1"), AgentLink("mac:w1:p1")),
                "choices": {
                    "in_progress": AgentChoice("codex", "gpt-6.1-sol", "high"),
                    "review": AgentChoice("claude"),
                },
                "stage_since": T0 + timedelta(hours=2),
                "in_progress_since": T0 + timedelta(hours=1),
                "started_at": T0 + timedelta(minutes=30),
                "send_backs": 2,
                "landing_refusals": 1,
                "archived_at": T0 + timedelta(days=8),
                "archived_by": "work",
                "parallel": 7,
                "target": "origin/release-2.3",
                "base": "release-2.3",
                "base_remote": "origin/release-2.3",
                "family_branch": "work/1-a",
                "new_branch": True,
                "new_from": "origin/release-2.3",
                "made_from": "release-2.3",
                "lands": False,
                "landed": True,
                "workflow_id": 3,
                "edge_counts": {("perf", "in_progress"): 2, ("review", "perf"): 1},
                "votes": {"code": "security", "docs": "docs_review"},
                "disputed": True,
                "merged_pull": 7,
                "merged_pull_in": "in_progress",
                "summary": "## What changed\n- the login form\n\n[Preview](https://preview.example.com/4)",
                "summary_by": "build",
                "summary_at": T0 + timedelta(hours=3),
            }
        )
        await repository.save_many([changed])

        assert await repository.get(task.id) == changed
        assert [t for t in await repository.of_project(1) if t.id == task.id] == [
            changed
        ]

    async def test_a_task_keeps_the_workflow_it_was_added_on_and_its_subtasks_theirs(
        self, repository
    ):
        parent = await repository.add(
            1, "parent", "", (), "scoping", 1.0, T0, workflow_id=3
        )
        [part] = await repository.add_subtasks(
            parent, [SubtaskDraft("part")], "ready", [1.0], T0, workflow_id=4
        )
        before = await repository.add(
            1, "from before workflows", "", (), "review", 2.0, T0
        )

        assert [
            (await repository.get(t.id)).workflow_id for t in (parent, part, before)
        ] == [3, 4, None]

    async def test_edge_counts_are_forgotten_once_saved_without_them(self, repository):
        task = await repository.add(1, "a", "", (), "perf", 1.0, T0, workflow_id=3)
        await repository.save_many(
            [Task(**{**task.__dict__, "edge_counts": {("perf", "in_progress"): 2}})]
        )

        await repository.save_many([dataclasses.replace(task, version=0)])

        assert (await repository.get(task.id)).edge_counts == {}

    async def test_unarchiving_forgets_when_and_by_whom(self, repository):
        task = await repository.add(1, "a", "", (), "done", 1.0, T0)
        await repository.save_many(
            [Task(**{**task.__dict__, "archived_at": T0, "archived_by": "you"})]
        )

        await repository.save_many([dataclasses.replace(task, version=0)])

        assert (await repository.get(task.id)).archived_at is None
        assert (await repository.get(task.id)).archived_by is None

    async def test_a_cleared_summary_is_forgotten_with_its_signer(self, repository):
        task = await repository.add(1, "a", "", (), "review", 1.0, T0)
        await repository.save_many(
            [
                Task(
                    **{
                        **task.__dict__,
                        "summary": "Done.",
                        "summary_by": "you",
                        "summary_at": T0,
                    }
                )
            ]
        )

        await repository.save_many([dataclasses.replace(task, version=0)])

        saved = await repository.get(task.id)
        assert (saved.summary, saved.summary_by, saved.summary_at) == ("", None, None)

    async def test_subtasks_keep_their_parent_and_the_siblings_they_come_after(
        self, repository
    ):
        parent = await repository.add(1, "parent", "", (), "scoping", 1.0, T0)
        a, b, c = [
            await repository.add(1, name, "", (), "ready", 1.0, T0) for name in "abc"
        ]

        await repository.save_many(
            [
                Task(**{**a.__dict__, "parent_id": parent.id}),
                Task(**{**b.__dict__, "parent_id": parent.id, "after": (a.id,)}),
                Task(**{**c.__dict__, "parent_id": parent.id, "after": (a.id, b.id)}),
            ]
        )
        await repository.save_many(
            [Task(**{**(await repository.get(c.id)).__dict__, "after": (b.id,)})]
        )

        assert [(await repository.get(t.id)).after for t in (a, b, c)] == [
            (),
            (a.id,),
            (b.id,),
        ]
        assert {
            t.id for t in await repository.of_project(1) if t.parent_id == parent.id
        } == {
            a.id,
            b.id,
            c.id,
        }

    async def test_a_family_is_read_without_the_rest_of_its_project(self, repository):
        parent = await repository.add(1, "parent", "", (), "scoping", 1.0, T0)
        other = await repository.add(1, "other", "", (), "ready", 1.0, T0)
        a, b = [
            await repository.add(1, name, "", (), "ready", 1.0, T0) for name in "ab"
        ]
        await repository.save_many(
            [
                Task(**{**a.__dict__, "parent_id": parent.id}),
                Task(**{**b.__dict__, "parent_id": parent.id}),
            ]
        )

        family = await repository.of_family(parent.id)

        assert sorted(t.id for t in family) == sorted([parent.id, a.id, b.id])
        assert {t.id: t.version for t in family} == {
            t.id: (await repository.get(t.id)).version for t in family
        }
        assert [t.id for t in await repository.of_family(other.id)] == [other.id]
        assert [t.id for t in await repository.of_family(a.id)] == [a.id]
        assert await repository.of_family(999_999) == []

    async def test_subtasks_are_added_together_with_their_links(self, repository):
        parent = await repository.add(2, "parent", "", (), "scoping", 1.0, T0)
        sibling = await repository.add(2, "sibling", "", (), "ready", 1.0, T0)
        await repository.save_many(
            [Task(**{**sibling.__dict__, "parent_id": parent.id})]
        )
        later = T0 + timedelta(minutes=3)
        drafts = [
            SubtaskDraft("one", "First", after=(sibling.id,)),
            SubtaskDraft("two", "", after_drafts=(0, 2)),
            SubtaskDraft("three", "Last"),
        ]

        one, two, three = await repository.add_subtasks(
            parent, drafts, "ready", [5.0, 6.0, 7.0], later
        )

        assert (
            one.title,
            one.description,
            one.project_id,
            one.parent_id,
            one.stage,
            one.rank,
        ) == ("one", "First", 2, parent.id, "ready", 5.0)
        assert (one.created_at, one.updated_at, one.stage_since, one.agents) == (
            later,
            later,
            later,
            (),
        )
        assert (one.after, two.after, three.after) == (
            (sibling.id,),
            tuple(sorted((one.id, three.id))),
            (),
        )
        assert [await repository.get(t.id) for t in (one, two, three)] == [
            one,
            two,
            three,
        ]

    async def test_adding_subtasks_can_replace_others_at_once(self, repository):
        parent = await repository.add(1, "parent", "", (), "scoping", 1.0, T0)
        old = await repository.add_subtasks(
            parent,
            [SubtaskDraft("a"), SubtaskDraft("b", after_drafts=(0,))],
            "ready",
            [1.0, 2.0],
            T0,
        )

        new = await repository.add_subtasks(
            parent,
            [SubtaskDraft("c")],
            "ready",
            [3.0],
            T0,
            replacing=[t.id for t in old],
        )

        assert [
            t.title for t in await repository.of_project(1) if t.parent_id == parent.id
        ] == ["c"]
        assert [await repository.get(t.id) for t in old] == [None, None]
        assert await repository.get(new[0].id) == new[0]

    async def test_adding_subtasks_after_a_task_that_does_not_exist_adds_nothing(
        self, repository
    ):
        parent = await repository.add(1, "parent", "", (), "scoping", 1.0, T0)
        old = await repository.add_subtasks(
            parent, [SubtaskDraft("a")], "ready", [1.0], T0
        )

        with pytest.raises(TaskNotFound):
            await repository.add_subtasks(
                parent,
                [SubtaskDraft("b"), SubtaskDraft("c", after=(9999,))],
                "ready",
                [2.0, 3.0],
                T0,
                replacing=[old[0].id],
            )

        assert [t.title for t in await repository.of_project(1)] == ["parent", "a"]

    async def test_deleting_many_deletes_them_all_and_the_links_to_them(
        self, repository
    ):
        parent = await repository.add(1, "parent", "", (), "scoping", 1.0, T0)
        a, b, c = await repository.add_subtasks(
            parent,
            [
                SubtaskDraft("a"),
                SubtaskDraft("b", after_drafts=(0,)),
                SubtaskDraft("c", after_drafts=(0, 1)),
            ],
            "ready",
            [1.0, 2.0, 3.0],
            T0,
        )

        await repository.delete_many([a.id])
        assert (
            (await repository.get(b.id)).after,
            (await repository.get(c.id)).after,
        ) == ((), (b.id,))

        await repository.delete_many([b.id, c.id, parent.id])
        assert await repository.of_project(1) == []

    async def test_all_lists_every_task(self, repository):
        a = await repository.add(1, "a", "", (), "ready", 2.0, T0)
        b = await repository.add(1, "b", "", (), "ready", 1.0, T0)

        assert {t.id for t in await repository.of_project(1)} == {a.id, b.id}

    async def test_tasks_can_be_deleted(self, repository):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        await repository.save_many(
            [Task(**{**task.__dict__, "agents": (AgentLink("mac:w1:p1"),)})]
        )

        await repository.delete(task.id)

        assert await repository.get(task.id) is None
        # Its agents are free to work on another task.
        other = await repository.add(1, "b", "", (), "ready", 2.0, T0)
        await repository.save_many(
            [Task(**{**other.__dict__, "agents": (AgentLink("mac:w1:p1"),)})]
        )
        assert (await repository.get(other.id)).agents == (AgentLink("mac:w1:p1"),)

    async def test_links_follow_the_tasks_they_are_saved_with(self, repository):
        a = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        b = await repository.add(1, "b", "", (), "ready", 2.0, T0)
        agent = AgentLink("mac:w1:p1")
        await repository.save_many([Task(**{**a.__dict__, "agents": (agent,)})])

        await repository.save_many(
            [
                Task(**{**a.__dict__, "agents": (), "version": 0}),
                Task(**{**b.__dict__, "agents": (agent,)}),
            ]
        )

        assert (
            (await repository.get(a.id)).agents,
            (await repository.get(b.id)).agents,
        ) == ((), (agent,))

    async def test_a_new_task_keeps_its_target_and_whether_it_lands(self, repository):
        task = await repository.add(
            1, "a", "", (), "scoping", 1.0, T0, target="release", lands=False
        )

        assert (task.target, task.lands, task.base, task.landed) == (
            "release",
            False,
            None,
            False,
        )
        assert await repository.get(task.id) == task

    async def test_a_new_task_keeps_whether_it_makes_its_branch_and_from_where(
        self, repository
    ):
        task = await repository.add(
            1,
            "a",
            "",
            (),
            "scoping",
            1.0,
            T0,
            target="1-a",
            new_branch=True,
            new_from="develop",
        )
        default = await repository.add(1, "b", "", (), "scoping", 2.0, T0)

        assert (task.target, task.new_branch, task.new_from, task.made_from) == (
            "1-a",
            True,
            "develop",
            None,
        )
        assert (default.new_branch, default.new_from, default.made_from) == (
            False,
            None,
            None,
        )
        assert [await repository.get(t.id) for t in (task, default)] == [task, default]

    async def test_a_new_task_keeps_the_schedule_that_made_it_and_the_due_time(
        self, repository
    ):
        due = T0 + timedelta(days=2)
        made = await repository.add(
            1, "a", "", (), "scoping", 1.0, T0, schedule_id=7, scheduled_for=due
        )
        by_hand = await repository.add(1, "b", "", (), "scoping", 2.0, T0)

        assert (made.schedule_id, made.scheduled_for) == (7, due)
        assert (by_hand.schedule_id, by_hand.scheduled_for) == (None, None)
        assert [await repository.get(t.id) for t in (made, by_hand)] == [made, by_hand]

    async def test_a_new_task_keeps_the_task_it_came_from_once_that_one_is_deleted(
        self, repository
    ):
        origin = await repository.add(1, "origin", "", (), "review", 1.0, T0)
        made = await repository.add(
            1, "a", "", (), "incoming", 2.0, T0, from_task_id=origin.id
        )
        by_hand = await repository.add(1, "b", "", (), "scoping", 3.0, T0)

        assert (made.from_task_id, by_hand.from_task_id) == (origin.id, None)
        assert [await repository.get(t.id) for t in (made, by_hand)] == [made, by_hand]
        await repository.save_many([Task(**{**made.__dict__, "title": "renamed"})])
        await repository.delete(origin.id)
        assert (await repository.get(made.id)).from_task_id == origin.id
        assert {t.id: t.from_task_id for t in await repository.of_project(1)} == {
            made.id: origin.id,
            by_hand.id: None,
        }

    async def test_a_task_keeps_its_owner_and_changes_hands_when_saved(
        self, repository
    ):
        mine = await repository.add(
            1, "a", "", (), "scoping", 1.0, T0, owner_id="user:3"
        )
        before_users = await repository.add(1, "b", "", (), "scoping", 2.0, T0)

        await repository.save_many([dataclasses.replace(mine, owner_id="user:4")])

        assert ((await repository.get(mine.id)).owner_id, before_users.owner_id) == (
            "user:4",
            None,
        )
        assert await repository.get(before_users.id) == before_users

    async def test_subtasks_keep_the_owner_they_are_given(self, repository):
        parent = await repository.add(
            1, "p", "", (), "scoping", 1.0, T0, owner_id="user:3"
        )

        [given] = await repository.add_subtasks(
            parent, [SubtaskDraft("a")], "ready", [1.0], T0, owner_id="user:5"
        )
        [none] = await repository.add_subtasks(
            parent, [SubtaskDraft("b")], "ready", [2.0], T0
        )

        assert (given.owner_id, none.owner_id) == ("user:5", None)
        assert [await repository.get(t.id) for t in (given, none)] == [given, none]

    async def test_create_with_an_agent_persists_both_together(self, repository):
        agent = AgentLink("mac:w1:p1")
        task = await repository.add(1, "a", "", (), "scoping", 1.0, T0, agent)
        assert task.agents == (agent,)
        assert task.stays == {
            agent: AgentStay("scoping", T0, by_hand=True)
        }  # linked by you, as it was created
        assert await repository.get(task.id) == task

    async def test_votes_are_forgotten_once_saved_without_them(self, repository):
        task = await repository.add(1, "a", "", (), "review", 1.0, T0, workflow_id=3)
        await repository.save_many(
            [Task(**{**task.__dict__, "votes": {"code": "security"}, "disputed": True})]
        )

        await repository.save_many([dataclasses.replace(task, version=0)])

        saved = await repository.get(task.id)
        assert (saved.votes, saved.disputed) == ({}, False)

    async def test_each_agent_keeps_the_stay_it_was_linked_for(self, repository):
        task = await repository.add(1, "a", "", (), "review", 1.0, T0)
        builder, reviewer, docs = (
            AgentLink("mac:w1:p1"),
            AgentLink("box:w2:p1"),
            AgentLink("box:w2:p2"),
        )
        stays = {
            builder: AgentStay("in_progress", T0, by_hand=False),
            reviewer: AgentStay("review", T0 + timedelta(minutes=5), by_hand=True),
            docs: AgentStay(
                "review", T0 + timedelta(minutes=5), agent="docs"
            ),  # the agent of the workflow it acts as
        }

        await repository.save_many(
            [
                Task(
                    **{
                        **task.__dict__,
                        "agents": (docs, reviewer, builder),
                        "stays": stays,
                    }
                )
            ]
        )

        assert (await repository.get(task.id)).stays == stays
        await repository.save_many(
            [
                Task(
                    **{
                        **task.__dict__,
                        "agents": (reviewer,),
                        "stays": {reviewer: stays[reviewer]},
                        "version": 0,
                    }
                )
            ]
        )
        assert (await repository.get(task.id)).stays == {reviewer: stays[reviewer]}

    async def test_each_column_choice_is_independent_and_resettable(self, repository):
        from dataclasses import replace

        task = await repository.add(1, "a", "", (), "scoping", 1.0, T0)
        choices = {
            stage: AgentChoice("codex", stage, "high")
            for stage in ("scoping", "in_progress", "review", "security", "qa")
        }
        await repository.save_many([replace(task, choices=choices, version=0)])
        assert (await repository.get(task.id)).choices == choices
        saved = await repository.get(task.id)
        expected = dict(choices)
        del choices["review"]
        assert saved.choices == expected
        assert (await repository.get(task.id)).choices == expected
        with pytest.raises(TypeError):
            saved.choices["review"] = AgentChoice("claude")
        assert (await repository.get(task.id)).choices == expected
        await repository.save_many([replace(task, choices=choices, version=0)])
        assert (await repository.get(task.id)).choices == choices

    async def test_tasks_remain_hashable_with_column_choices(self, repository):
        from dataclasses import replace

        task = await repository.add(1, "a", "", (), "scoping", 1.0, T0)
        choices = {"review": AgentChoice("claude"), "scoping": AgentChoice("codex")}
        saved = replace(task, choices=choices)
        equivalent = replace(task, choices=dict(reversed(list(choices.items()))))
        assert saved == equivalent
        assert len({saved, equivalent}) == 1
        choices.clear()
        assert saved == equivalent

    async def test_a_task_in_qa_with_its_helper_s_stay_reads_back_as_it_was_saved(
        self, repository
    ):
        """QA is a stage like the others; its helper is linked for it."""
        from dataclasses import replace

        task = await repository.add(1, "a", "", (), "security", 1.0, T0)
        helper = AgentLink("mac:w9:p1")
        later = T0 + timedelta(hours=1)
        in_qa = replace(
            task,
            stage="qa",
            stage_since=later,
            agents=(helper,),
            stays={helper: AgentStay("qa", later)},
        )
        await repository.save_many([in_qa])

        saved = await repository.get(task.id)
        assert (saved.stage, saved.stage_since, saved.stays) == (
            "qa",
            later,
            {helper: AgentStay("qa", later)},
        )
        assert [t.id for t in await repository.of_project(1) if t.stage == "qa"] == [
            task.id
        ]

    # The store's rules

    async def test_a_save_gives_each_task_its_new_version(self, repository):
        a = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        b = await repository.add(1, "b", "", (), "ready", 2.0, T0)

        saved_a, saved_b = await repository.save_many(
            [dataclasses.replace(a, title="A"), b]
        )

        assert (
            saved_a.title,
            saved_a.version > a.version,
            saved_b.version > b.version,
        ) == ("A", True, True)
        assert [
            (t.title, t.version)
            for t in [await repository.get(a.id), await repository.get(b.id)]
        ] == [
            ("A", saved_a.version),
            ("b", saved_b.version),
        ]

    async def test_a_save_of_a_task_changed_since_it_was_read_is_refused(
        self, repository
    ):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        other = await repository.add(1, "b", "", (), "ready", 2.0, T0)
        [saved] = await repository.save_many([dataclasses.replace(task, title="first")])

        with pytest.raises(TaskChanged) as refused:
            await repository.save_many(
                [
                    dataclasses.replace(other, title="B"),
                    dataclasses.replace(task, title="second"),
                ]
            )

        assert refused.value.won is None  # no change with history came in between
        assert (await repository.get(task.id)).title == "first"
        assert (await repository.get(other.id)).title == "b"  # all of it, or none
        await repository.save_many([dataclasses.replace(saved, title="second")])
        assert (await repository.get(task.id)).title == "second"

    async def test_a_save_of_version_0_saves_over_whatever_is_stored(self, repository):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        await repository.save_many([dataclasses.replace(task, title="first")])

        await repository.save_many([dataclasses.replace(task, title="mine", version=0)])

        assert (await repository.get(task.id)).title == "mine"

    async def test_a_save_of_a_task_that_is_gone_is_refused(self, repository):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        await repository.delete(task.id)

        with pytest.raises(TaskNotFound):
            await repository.save_many([dataclasses.replace(task, title="b")])
        assert await repository.get(task.id) is None

    async def test_a_save_with_an_op_keeps_it_in_the_task_s_last_stage_ops(
        self, repository
    ):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        op = new_op_id()

        [saved] = await repository.save_many(
            [dataclasses.replace(task, stage="review")], op
        )

        assert saved.stage_ops == (stage_op(op, task.version),)
        assert (await repository.get(task.id)).stage_ops == (
            stage_op(op, task.version),
        )
        ops = [new_op_id() for _ in range(STAGE_OPS_KEPT)]
        for each in ops:
            [saved] = await repository.save_many([saved], each)
        assert len(saved.stage_ops) == STAGE_OPS_KEPT
        assert stage_op(op, task.version) not in saved.stage_ops
        assert saved.stage_ops[-1].startswith(ops[-1])

    async def test_a_save_refused_after_a_change_with_history_names_it(
        self, repository
    ):
        task = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        op = new_op_id()
        await repository.save_many([dataclasses.replace(task, stage="review")], op)

        with pytest.raises(TaskChanged) as refused:
            await repository.save_many(
                [dataclasses.replace(task, stage="security")], new_op_id()
            )

        assert refused.value.won == stage_op(op, task.version)
        assert (await repository.get(task.id)).stage == "review"

    async def test_an_agent_works_on_one_task_at_a_time(self, repository):
        agent = AgentLink("mac:w1:p1")
        first = await repository.add(1, "a", "", (), "ready", 1.0, T0, agent)
        other = await repository.add(1, "b", "", (), "ready", 2.0, T0)

        with pytest.raises(InvalidTask, match=f"already works on task #{first.id}"):
            await repository.save_many([dataclasses.replace(other, agents=(agent,))])
        with pytest.raises(InvalidTask, match=f"already works on task #{first.id}"):
            await repository.add(1, "c", "", (), "ready", 3.0, T0, agent)

        assert (
            (await repository.get(other.id)).agents,
            (await repository.of_agent(agent)).id,
        ) == ((), first.id)
        assert [t.title for t in await repository.of_project(1)] == ["a", "b"]

    async def test_an_agent_freed_by_one_task_can_join_another(self, repository):
        agent = AgentLink("mac:w1:p1")
        first = await repository.add(1, "a", "", (), "ready", 1.0, T0, agent)
        other = await repository.add(1, "b", "", (), "ready", 2.0, T0)

        await repository.save_many([dataclasses.replace(first, agents=(), stays={})])
        [joined] = await repository.save_many(
            [dataclasses.replace(other, agents=(agent,))]
        )

        assert (await repository.of_agent(agent)).id == joined.id

    async def test_the_work_that_made_a_task_makes_no_second_one(self, repository):
        made = await repository.add(
            1, "a", "", (), "incoming", 1.0, T0, idempotency_key="proposal:7"
        )

        with pytest.raises(TaskExists) as again:
            await repository.add(
                1, "a again", "", (), "incoming", 2.0, T0, idempotency_key="proposal:7"
            )

        assert again.value.task == made and made.idempotency_key == "proposal:7"
        other = await repository.add(
            1, "b", "", (), "incoming", 2.0, T0, idempotency_key="proposal:8"
        )
        assert [t.title for t in await repository.of_project(1)] == [
            "a",
            "b",
        ] and other.idempotency_key == "proposal:8"

    async def test_a_schedule_makes_one_task_per_due_time(self, repository):
        due = T0 + timedelta(days=1)
        made = await repository.add(
            1, "a", "", (), "scoping", 1.0, T0, schedule_id=7, scheduled_for=due
        )

        with pytest.raises(TaskExists) as again:
            await repository.add(
                1, "a", "", (), "scoping", 2.0, T0, schedule_id=7, scheduled_for=due
            )

        assert again.value.task == made
        assert await repository.made_by(7, due) == made
        assert await repository.made_by(7, T0) is None
        later = await repository.add(
            1, "a", "", (), "scoping", 2.0, T0, schedule_id=7, scheduled_for=T0
        )
        assert await repository.made_by(7, T0) == later

    async def test_a_task_is_found_by_its_idempotency_key(self, repository):
        made = await repository.add(
            1, "a", "", (), "scoping", 1.0, T0, idempotency_key="proposal:o1:7"
        )

        assert await repository.with_key("proposal:o1:7") == made
        assert await repository.with_key("proposal:o2:7") is None

    async def test_a_project_s_tasks_without_the_others(self, repository):
        mine = await repository.add(1, "a", "", (), "ready", 1.0, T0)
        theirs = await repository.add(2, "b", "", (), "ready", 1.0, T0)

        assert await repository.of_project(1) == [mine]
        assert await repository.of_project(2) == [theirs]
        assert await repository.of_project(3) == []
        assert await repository.get(theirs.id) == theirs

    async def test_task_ids_are_unique_across_projects(self, repository):
        ids = [
            (await repository.add(project, "t", "", (), "ready", 1.0, T0)).id
            for project in (1, 2, 1, 3)
        ]

        assert len(set(ids)) == 4
