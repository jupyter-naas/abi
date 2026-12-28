"""Review rounds in the stage engine: a task sent back to its builder gets the head of its branch read on the forge and
recorded on the round; its builder is told the round's note and that head, and its next reviewers read the changes since
it."""

import asyncio
import dataclasses
from datetime import timedelta

import pytest

from naas_abi_core.services.work.runs.domain import service as run_service
from naas_abi_core.services.work.runs.domain.briefs import round_head, since_round
from naas_abi_core.services.work.runs.domain.models import ForgeInfo, RunRefused
from naas_abi_core.services.work.runs.domain.service_test import (
    BRANCH,
    NO_REVIEWERS,
    STANDARD,
    T0,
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
SENT = T0 + timedelta(
    hours=1
)  # when the task was sent back: its `stage_since` in In progress


class Rounds:
    """The board's rounds as the stage engine records and reads them: the head of each task's latest round."""

    def __init__(self) -> None:
        self.recorded: list[tuple] = []
        self.latest: dict[int, str] = {}

    async def record_head(self, task_id, source, target, at, head):
        self.recorded.append((task_id, source, target, at, head))
        self.latest[task_id] = head
        return True

    async def latest_head(self, task_id):
        return self.latest.get(task_id)


class Heads:
    """The forge's branches: `found` for each branch asked for, or `fails` raised. `held`: whether a branch still holds
    a commit asked about."""

    def __init__(self, found=HEAD, fails=None, held=True) -> None:
        self.found, self.fails, self.held = found, fails, held
        self.asked: list[tuple[str, str]] = []
        self.checked: list[tuple[str, str, str]] = []

    async def head(self, repository, branch):
        self.asked.append((repository, branch))
        if self.fails is not None:
            raise self.fails
        return self.found

    async def holds(self, repository, branch, commit):
        self.checked.append((repository, branch, commit))
        return self.held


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
    await moved(w, "in_progress", entered=SENT)
    return w, rounds, build


async def test_a_task_sent_back_records_its_branch_s_head_and_its_builder_is_told_it():
    heads = Heads()

    w, rounds, build = await sent_back(heads)

    assert heads.asked == [(REPOSITORY, BRANCH)]
    assert rounds.recorded == [(12, "review", "in_progress", SENT, HEAD)]
    assert heads.checked == [(REPOSITORY, BRANCH, HEAD)]  # the branch still holds it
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
    heads = Heads()
    w = await setup(
        task(stage="ready"),
        workflow=NO_REVIEWERS,
        project=dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        rounds=rounds,
        heads=heads,
    )

    await moved(w, "in_progress")

    [build] = await all_sessions(w)
    assert round_head(HEAD) in brief_of(w, build)
    assert heads.checked == [(REPOSITORY, BRANCH, HEAD)]


async def test_a_round_s_head_the_branch_no_longer_holds_is_not_told():
    # The branch was rebased, or made again by a new build: a diff since the old head would not be the round's.
    rounds = Rounds()
    rounds.latest[12] = HEAD
    w = await setup(
        task(stage="ready"),
        workflow=NO_REVIEWERS,
        project=dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        rounds=rounds,
        heads=Heads(held=False),
    )

    await moved(w, "in_progress")

    [build] = await all_sessions(w)
    assert "This round starts at" not in brief_of(w, build)


async def test_a_slow_read_records_its_head_on_the_round_of_its_own_move():
    first_read = asyncio.Event()

    class Slow(Heads):
        """The first read waits until the task was sent back again; the second answers at once."""

        async def head(self, repository, branch):
            self.asked.append((repository, branch))
            if len(self.asked) == 1:
                await first_read.wait()
                return HEAD
            return "f" * 40

    rounds = Rounds()
    w = await setup(
        task(stage="ready"),
        workflow=NO_REVIEWERS,
        project=dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        rounds=rounds,
        heads=Slow(),
    )
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    at_rest(w, build)
    await moved(w, "review")
    later = SENT + timedelta(seconds=5)

    previous = w.tasks.put_in("in_progress")
    w.service.task_moved(12, "in_progress", previous, None, SENT)
    await asyncio.sleep(0.05)  # the first read waits
    w.tasks.put_in("review")
    w.service.task_moved(12, "review", "in_progress")
    await asyncio.sleep(0.05)
    previous = w.tasks.put_in("in_progress")
    w.service.task_moved(12, "in_progress", previous, None, later)
    await asyncio.sleep(0.05)
    first_read.set()
    await w.service.settled()

    assert sorted(rounds.recorded, key=lambda r: r[3]) == [
        (12, "review", "in_progress", SENT, HEAD),
        (12, "review", "in_progress", later, "f" * 40),
    ]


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


# A build moves its task on only once the forge has its work

CLONE_HEAD = "c1" * 20


async def at_work(heads, project=None):
    """A build at work on its branch, and what asks whether it may move on."""
    w = await setup(
        task(stage="ready"),
        workflow=NO_REVIEWERS,
        project=project or dataclasses.replace(WEB, forge=ForgeInfo(REPOSITORY)),
        heads=heads,
    )
    await moved(w, "in_progress")
    [build] = await all_sessions(w)
    return w, build


async def test_a_build_whose_branch_is_not_on_the_forge_does_not_move_on():
    w, build = await at_work(Heads(found=None))
    work = await w.service.work_to_push(12, build.session_id, "review")
    assert (work.repository, work.branch) == (REPOSITORY, BRANCH)

    with pytest.raises(RunRefused) as refused:
        await w.service.check_pushed(work, CLONE_HEAD)

    assert f"{REPOSITORY} has no branch {BRANCH}" in str(refused.value)
    assert f"`git push -u origin HEAD:{BRANCH}`" in str(refused.value)
    assert "then move the task again" in str(refused.value)
    # Also when its clone can't be read: the forge lacks the branch anyway.
    with pytest.raises(RunRefused):
        await w.service.check_pushed(work, None)
    assert 12 not in w.tasks.written


async def test_a_build_with_a_commit_the_forge_lacks_does_not_move_on():
    heads = Heads(held=False)
    w, build = await at_work(heads)
    work = await w.service.work_to_push(12, build.session_id, "review")

    with pytest.raises(RunRefused, match=f"does not have {CLONE_HEAD[:12]}"):
        await w.service.check_pushed(work, CLONE_HEAD)
    heads.held = True  # it pushed
    await w.service.check_pushed(work, CLONE_HEAD)

    assert heads.checked == [(REPOSITORY, BRANCH, CLONE_HEAD)] * 2
    assert 12 not in w.tasks.written


async def test_what_can_t_be_read_stops_no_move_and_a_note_says_so_once():
    heads = Heads(fails=ConnectionError("no answer from 10.0.0.1"))
    w, build = await at_work(heads)
    work = await w.service.work_to_push(12, build.session_id, "review")

    await w.service.check_pushed(work, CLONE_HEAD)
    await w.service.check_pushed(work, CLONE_HEAD)

    [note] = w.tasks.written[12]
    assert note.author == "work" and BRANCH in note.body
    assert "the forge could not be read" in note.body
    assert "10.0.0.1" not in note.body
    heads.fails = None
    await w.service.check_pushed(work, None)  # the clone was not read
    assert "checkout could not be read" in w.tasks.written[12][-1].body


async def test_the_right_to_list_is_asked_only_for_a_branch_the_list_lacks():
    heads = Heads()
    w, build = await at_work(heads)
    work = await w.service.work_to_push(12, build.session_id, "review")
    asked = []

    def down():
        asked.append(1)
        raise ConnectionError("no answer from 10.0.0.1")

    await w.service.check_pushed(work, CLONE_HEAD, down)
    assert asked == [] and 12 not in w.tasks.written

    heads.found = None
    await w.service.check_pushed(work, CLONE_HEAD, down)  # not read: decides nothing
    assert asked == [1]
    [note] = w.tasks.written[12]
    assert "the right to list it could not be read" in note.body
    assert "10.0.0.1" not in note.body

    with pytest.raises(RunRefused, match="has no branch"):
        await w.service.check_pushed(work, CLONE_HEAD, lambda: True)


async def test_a_forge_that_does_not_answer_stops_no_move(monkeypatch):
    class Silent(Heads):
        async def head(self, repository, branch):
            await asyncio.Event().wait()

    monkeypatch.setattr(run_service, "ROUND_HEAD_SECONDS", 0.05)
    w, build = await at_work(Silent())
    work = await w.service.work_to_push(12, build.session_id, "review")

    await w.service.check_pushed(work, CLONE_HEAD)

    assert len(w.tasks.written[12]) == 1


async def test_only_a_build_that_moves_on_from_its_column_has_work_to_push():
    w, build = await at_work(Heads())
    ask = w.service.work_to_push

    assert await ask(12, build.session_id, "review") is not None
    assert await ask(12, build.session_id, None) is not None  # an approval
    assert await ask(12, "ses_of_no_run", "review") is None
    assert await ask(12, build.session_id, "done") is None  # no edge of agents
    w.tasks.put_in("review")
    assert await ask(12, build.session_id, "security") is None  # it left already

    w, build = await at_work(Heads(), project=WEB)  # no repository
    assert await w.service.work_to_push(12, build.session_id, "review") is None
