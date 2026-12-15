"""Review rounds in the stage engine: a task sent back to its builder gets the head of its branch read on the forge and
recorded on the round; its builder is told the round's note and that head, and its next reviewers read the changes since
it."""

import dataclasses

import pytest

from naas_abi_core.services.work.runs.domain.briefs import round_head, since_round
from naas_abi_core.services.work.runs.domain.models import ForgeInfo
from naas_abi_core.services.work.runs.domain.service_test import (
    BRANCH,
    NO_REVIEWERS,
    STANDARD,
    WEB,
    all_sessions,
    at_rest,
    brief_of,
    moved,
    setup,
    started_for,
    task,
)

pytestmark = pytest.mark.anyio

HEAD = "c0ffee" + "1" * 34
REPOSITORY = "github:acme/web"


class Rounds:
    """The board's rounds as the stage engine records and reads them: the head of each task's latest round."""

    def __init__(self) -> None:
        self.recorded: list[tuple] = []
        self.latest: dict[int, str] = {}

    async def record_head(self, task_id, source, target, head):
        self.recorded.append((task_id, source, target, head))
        self.latest[task_id] = head
        return True

    async def latest_head(self, task_id):
        return self.latest.get(task_id)


class Heads:
    """The forge's branches: `found` for each branch asked for, or `fails` raised."""

    def __init__(self, found=HEAD, fails=None) -> None:
        self.found, self.fails = found, fails
        self.asked: list[tuple[str, str]] = []

    async def head(self, repository, branch):
        self.asked.append((repository, branch))
        if self.fails is not None:
            raise self.fails
        return self.found


async def sent_back(heads, workflow=NO_REVIEWERS, project=None):
    """A built task, reviewed and sent back to its builder with a note."""
    rounds = Rounds()
    w = await setup(
        task(stage="ready"),
        workflow=workflow,
        project=project or dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        rounds=rounds,
        heads=heads,
    )
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    at_rest(w, build)
    await moved(w, "review")
    w.tasks.note("you", "## Findings\n- `login.py:12` leaks the token")
    await moved(w, "in_progress")
    return w, rounds, build


async def test_a_task_sent_back_records_its_branch_s_head_and_its_builder_is_told_it():
    heads = Heads()

    w, rounds, build = await sent_back(heads)

    assert heads.asked == [(REPOSITORY, BRANCH)]
    assert rounds.recorded == [(12, "review", "in_progress", HEAD)]
    [(resumed, note)] = w.sessions.resumed
    assert resumed == build.session_id
    assert note.startswith(
        "Task #12 is back in In progress, sent back from Review, with these notes"
    )
    assert "`login.py:12` leaks the token" in note
    assert round_head(HEAD) in note
    assert f"`git diff {HEAD}..HEAD`" in note


async def test_a_forward_move_or_a_move_back_into_a_column_that_does_not_build_reads_no_head():
    heads = Heads()
    rounds = Rounds()
    w = await setup(
        task(stage="ready"),
        workflow=NO_REVIEWERS,
        project=dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        rounds=rounds,
        heads=heads,
    )
    await moved(w, "in_progress")
    await moved(w, "review")
    await moved(w, "security")
    await moved(w, "review")

    assert (heads.asked, rounds.recorded) == ([], [])


async def test_a_forge_that_fails_records_nothing_and_the_builder_still_resumes():
    w, rounds, build = await sent_back(Heads(fails=ConnectionError("no answer")))

    assert rounds.recorded == []
    [(resumed, note)] = w.sessions.resumed
    assert resumed == build.session_id
    assert "This round starts at" not in note


async def test_a_branch_the_forge_lacks_or_a_project_with_no_repository_records_nothing():
    _, rounds, _ = await sent_back(Heads(found=None))
    assert rounds.recorded == []

    heads = Heads()
    _, rounds, _ = await sent_back(heads, project=WEB)
    assert (heads.asked, rounds.recorded) == ([], [])


async def test_a_new_build_of_a_task_sent_back_is_told_the_round_s_head():
    rounds = Rounds()
    rounds.latest[12] = HEAD
    w = await setup(
        task(stage="ready"),
        workflow=NO_REVIEWERS,
        project=dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        rounds=rounds,
        heads=Heads(),
    )

    await moved(w, "in_progress")

    [build] = await all_sessions(w)
    assert round_head(HEAD) in brief_of(w, build)


async def test_the_next_reviewer_reads_what_changed_since_the_round_s_head():
    heads = Heads()
    w, _, _ = await sent_back(heads, workflow=STANDARD)
    [first_review] = started_for(w, "review")
    reviewer = next(r for r in await all_sessions(w) if r.agent == "review")
    at_rest(w, reviewer)
    at_rest(w, *[r for r in await all_sessions(w) if r.agent == "build"])
    w.sessions.resumed.clear()

    await moved(w, "review")

    resumed = dict(w.sessions.resumed)
    assert first_review is not None
    assert since_round(HEAD) in resumed[reviewer.session_id]
