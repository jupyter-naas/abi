from naas_abi_core.services.work.coordinators.domain.quiet_models import (
    Candidate,
    QuietColumn,
    QuietTask,
)

READY = QuietColumn("ready", "Ready")


def test_a_candidate_s_step_moves_it_to_its_column():
    assert (
        Candidate(41, "Export", "Ready", "in_progress", True).step == "move:in_progress"
    )
    assert Candidate(52, "Idea", "Incoming", "scoping", False).step == "move:scoping"


def test_a_column_has_no_agents_and_neither_builds_splits_nor_takes_incoming_tasks_unless_said():
    assert (READY.agents, READY.builds, READY.incoming, READY.split) == (
        False,
        False,
        False,
        False,
    )


def test_a_task_is_top_level_free_and_unlinked_unless_said():
    task = QuietTask(41, 3, "Export", "ready", (READY,))

    assert (task.parent_id, task.held, task.starts_after, task.linked) == (
        None,
        None,
        False,
        False,
    )
