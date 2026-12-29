"""Every operation a brief names is in the one table, the table holds no name that no brief uses, and no brief speaks of
a terminal: its panes, its screens, or the programs that ran agents in them. A brief names a coordinator's or a
Master's operation by its MCP tool's name (`coordinator_show`), a run's agents' as `group.verb` (`task.move`)."""

import dataclasses
import re
from datetime import UTC, datetime

from naas_abi_core.services.work.runs.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.runs.domain import briefs, moves
from naas_abi_core.services.work.runs.domain.agent_tools import (
    TASK_TOOLS,
    TOOLS,
    tool_names,
)
from naas_abi_core.services.work.runs.domain.briefs import (
    Changes,
    FailedLanding,
    Family,
    Member,
    StartedFor,
    TaskBrief,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    CommentInfo,
    FileInfo,
    ForgeInfo,
    InstructionLayer,
    InstructionLevel,
    LinkInfo,
    NoteInfo,
    PullCheck,
    PullRequestRecord,
    PullState,
    SecretInfo,
    Summary,
    Workflow,
)
from naas_abi_core.services.work.runs.domain.moves import Stay
from naas_abi_core.services.work.runs.domain.operations import (
    OPERATIONS,
    operation_names,
)

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
STANDARD, SUBTASKS = seeded()
LAYERS = (
    InstructionLayer(InstructionLevel.ORGANISATION, "", "Python with uv."),
    InstructionLayer(InstructionLevel.WORKSPACE, "Acme", "Never push to main."),
    InstructionLayer(InstructionLevel.PROJECT, "web", "Run `just test`."),
)
NOTES = [
    NoteInfo(
        "review",
        "Findings.",
        T0,
        from_task_id=31,
        comments=(CommentInfo("src/a.py", 3, 4, "x = 1\ny = 2", "Why?"),),
    )
]
FILES = [FileInfo("spec.pdf", 1_000, T0)]
SECRETS = [SecretInfo("TOKEN", "workspace", "The API token", T0)]
TASK = TaskBrief(
    12,
    "Fix the login",
    "Users land on the wrong page.",
    "Acme",
    "web",
    LAYERS,
    FILES,
    SECRETS,
    Summary("Done.", "build", T0),
    workflow_open=True,
)
COMMIT = "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d"
JOB = Family(
    31,
    "Big job",
    "The whole job.",
    (
        Member(32, "Model", "Done", "work/32-model", (), True, COMMIT, COMMIT[::-1]),
        Member(33, "API", "In progress", "work/33-api", (32,)),
    ),
    "main",
)
ON_FAMILY = dataclasses.replace(JOB, base="work/31-big-job", branch="work/31-big-job")
CHECKS = (
    PullCheck("test", CheckState.FAILING, "https://example.com/1"),
    PullCheck("lint", CheckState.PENDING),
)
COORDINATOR_KINDS = ("project", "workspace", "organisation")
# Two product names no brief may hold, spelled in parts so that they never appear whole in the source; and the words of a
# terminal that ran agents in panes: an agent session has none of them.
PRODUCTS = ("shep" + "herd", "her" + "dr")
TERMINAL_WORDS = re.compile(
    r"\b(" + "|".join(PRODUCTS) + r"|panes?|screens?)\b", re.IGNORECASE
)


def _workflows() -> list[Workflow]:
    return [STANDARD, SUBTASKS, dataclasses.replace(STANDARD, subtasks=None)]


def _stays() -> list[Stay]:
    stays = []
    for workflow in _workflows():
        for column in workflow.columns:
            agents: list[str | None] = [agent.id for agent in column.agents] or [None]
            for agent in agents:
                for flags in (
                    {},
                    {"branch": True},
                    {"subtask": True},
                    {"whole_job": True, "branch": True},
                ):
                    stays.append(Stay(workflow, column.id, agent_id=agent, **flags))
    return stays


def _pulls() -> list[PullRequestRecord]:
    forges = [
        ForgeInfo("github:acme/web"),
        ForgeInfo("gitlab:acme/web"),
        ForgeInfo("acme/web"),
    ]
    pulls = [
        PullRequestRecord(
            12,
            1,
            41,
            "https://example.com/pull/41",
            PullState.OPEN,
            "work/12-fix",
            "main",
            "c0ffee",
            True,
            CHECKS,
            forge=forge,
        )
        for forge in forges
    ]
    return [
        *pulls,
        PullRequestRecord(12, 1, reason="Landing is off.", failed=False),
        PullRequestRecord(12, 1, reason="The forge refused.", failed=True),
    ]


def run_texts() -> list[str]:
    """Every brief and note of a run's agent, for every stay of the seeded workflows."""
    texts: list[str] = []
    for stay in _stays():
        texts += [
            moves.onward(stay, "If it's good,"),
            moves.send_backs(stay),
            moves.yours(stay),
            moves.splitting(stay),
            moves.landing_again(stay),
            moves.late_subtasks(stay),
            moves.pinning(stay),
            moves.voting(stay),
            briefs.ending_rule(stay),
            briefs.reminder_note(12, stay),
            briefs.scoping_brief(TASK, stay, "Scope it."),
            briefs.build_brief(
                TASK,
                "work/12-fix",
                stay,
                NOTES,
                "Build it.",
                briefs.parent_context(ON_FAMILY, True),
            ),
            briefs.folder_build_brief(
                TASK,
                stay,
                NOTES,
                "",
                briefs.links_context([LinkInfo(41, "starts", False)], []),
            ),
            briefs.review_brief(
                TASK,
                Changes("work/12-fix", "main", remote="origin/main"),
                stay,
                NOTES,
                "",
                briefs.subtask_context(ON_FAMILY, 33),
            ),
            briefs.review_brief(TASK, Changes(), stay, NOTES, ""),
            briefs.final_review_brief(TASK, ON_FAMILY, stay, NOTES, ""),
            briefs.final_review_brief(TASK, JOB, stay, NOTES, ""),
            briefs.qa_brief(
                TASK,
                briefs.qa_family_where(JOB),
                stay,
                NOTES,
                "",
                briefs.subtask_context(JOB, 33),
                briefs.pull_request_text(_pulls()[0]),
            ),
            briefs.join_brief(TASK, stay, NOTES, briefs.join_context(ON_FAMILY, 31)),
            briefs.join_brief(TASK, stay, NOTES, briefs.join_context(JOB, 33)),
        ]
        for landing in (
            FailedLanding("work/12-fix", "main", "Rejected."),
            FailedLanding("work/12-fix", "main", "Rejected.", remote="origin/main"),
            FailedLanding("work/12-fix", None, "Rejected."),
            FailedLanding("work/33-api", "work/31-big-job", "Leftovers.", family_of=31),
            FailedLanding("work/12-fix", "12-fix", "Rejected.", new_branch=True),
            FailedLanding("work/12-fix", "main", "Conflicts.", pull_request=41),
        ):
            texts.append(briefs.landing_brief(TASK, landing, stay, NOTES, ""))
    for pull in _pulls():
        texts.append(briefs.pull_request_text(pull))
    texts += [
        briefs.landing_note(12, "Rejected.", NOTES),
        briefs.back_note(
            12, "In progress", "Review", True, NOTES, "Again.", FILES, SECRETS, "Flow."
        ),
        briefs.resumed_note(
            12, "Review", NOTES, FILES, came_back=True, secrets=SECRETS
        ),
        briefs.resumed_note(
            12, "Review", NOTES, FILES, own_stage=False, secrets=SECRETS
        ),
        briefs.qa_resume_note(
            12, "QA", "Here.", NOTES, FILES, SECRETS, "Flow.", "Pull."
        ),
        briefs.qa_leaving_note(12, "QA", "Done"),
        briefs.workflow_note(12, STANDARD, "Review"),
        briefs.summary_again(None),
        briefs.summary_again(TASK.summary),
        briefs.claimed(TASK.summary),
        briefs.final_again(JOB),
        briefs.final_again(dataclasses.replace(ON_FAMILY, lands_on=None)),
        briefs.columns_of(STANDARD),
        briefs.NEW_TASKS,
        briefs.FROM_COORDINATOR,
        briefs.ATTACH_ASK,
        briefs.SCREENSHOTS,
    ]
    return texts


def every_text() -> list[str]:
    """Every brief and note: a run's agent's, every coordinator kind's and the Master's."""
    texts = run_texts()
    started = StartedFor(
        "acme / web",
        "the acme/web coordinator",
        "acme/web",
        7,
        "Look at 44.",
        4_000,
        15,
    )
    texts += [
        briefs.master_brief(4, "web", "acme", LAYERS),
        briefs.master_brief(4, "web", "acme", LAYERS, started),
    ]
    for threads in (False, True):
        texts += [
            briefs.coordinator_brief(
                "acme",
                "web",
                ["web"],
                "Be brief.",
                threads=threads,
                master_idle_minutes=15,
            ),
            briefs.coordinator_brief(
                "acme", None, ["web", "api"], organisation_on=True, threads=threads
            ),
            briefs.organisation_coordinator_brief(
                ["acme"], [("acme", "web")], {("acme", None)}, threads=threads
            ),
        ]
    for kind in COORDINATOR_KINDS:
        texts.append(
            briefs.thread_brief(
                "the coordinator of acme",
                kind,
                "Fix the CI",
                "It fails.",
                "Ada",
                [("acme", "web")],
                [44],
            )
        )
    return texts


def _named(text: str) -> set[str]:
    """The operations a text names: by their tool's name, or as `group.verb`."""
    return operation_names(text) | {
        TOOLS[name].operation for name in tool_names(text) if name in TOOLS
    }


def test_every_operation_a_brief_names_is_in_the_table():
    unknown = {name for text in every_text() for name in operation_names(text)} - set(
        OPERATIONS
    )
    unknown_tools = {name for text in every_text() for name in tool_names(text)} - set(
        TOOLS
    )

    assert unknown == set() and unknown_tools == set()


def test_a_runs_brief_names_only_operations_its_agent_has_a_tool_for():
    """Its brief says that each one is a tool (`OPERATIONS_ARE_TOOLS`): one with none is a call that fails."""
    with_tool = {tool.operation for tool in TASK_TOOLS.values()}
    named = {name for text in run_texts() for name in operation_names(text)}

    assert named - with_tool == set()


def test_every_operation_in_the_table_is_named_by_a_brief():
    used = {name for text in every_text() for name in _named(text)}

    assert set(OPERATIONS) - used == set()


def test_briefs_name_the_coordinators_and_the_masters_operations_by_their_tools():
    dotted = {
        name
        for text in every_text()
        for name in operation_names(text)
        if name.split(".")[0] in ("coordinator", "master")
    }

    assert dotted == set()


def test_no_brief_speaks_of_a_terminal_its_panes_or_its_screens():
    found = {
        match.lower() for text in every_text() for match in TERMINAL_WORDS.findall(text)
    }

    assert found == set()


def test_briefs_name_operations_and_no_command_line_program():
    for text in every_text():
        assert "<<'EOF'" not in text and "on stdin" not in text


def test_operation_names_finds_dotted_names_and_ignores_prose():
    text = "Run `task.move review`, then `coordinator.master-ask --task 4`. The task. Done: `secret.run TOKEN -- sh`."

    assert operation_names(text) == {
        "task.move",
        "coordinator.master-ask",
        "secret.run",
    }
    assert operation_names(".work/attachments/12/ and the task.") == set()


def test_every_name_in_the_table_is_a_group_then_a_verb():
    for name, does in OPERATIONS.items():
        assert operation_names(name) == {name}, name
        assert does.endswith(".") and does[:1].isupper(), name
