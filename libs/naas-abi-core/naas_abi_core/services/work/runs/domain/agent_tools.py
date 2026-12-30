"""The agents' work tools over MCP: one tool for each operation of the table (`operations.OPERATIONS`) that agents call
on ABI's MCP route, with its name, its text and the JSON schema of its arguments.

A tool's name is its operation's with `_` for `.` and `-` (`coordinator.master-ask` is `coordinator_master_ask`):
letters, digits and `_`, at most 64 characters, as the model APIs take them. Its text is its operation's. Its arguments
are what the domain's `handle` reads (`CoordinatorOps.handle`, `Master.handle`), with the same names: a tool gives them
as they come, and adds `fixed` (the Master's `coordinator_*` tools name their `action`). The domain checks every value
again and says what is wrong.

Each tool is in a **group**, the word a profile's `tools` names to give its agent the group (`coordinator`, `master`).
A session gets a group's tools only while the work service finds it the session of a live coordinator, thread or
Master; else each call answers that it is not one.

The group `task` (`TASK_TOOLS`) is a run's agent's: the operations on the task linked to its session. No profile names
it: every session in a `work:project` has it. The route runs its calls itself (`WorkService.agent_task`, and the
session's sandbox for `task_files` and `task_attach`), so these tools are not in `TOOLS`, which the host calls.
Landing a task has no tool, and `secret.*` has none yet: no brief of a run names them.

Domain code: no ABI service is imported here."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from naas_abi_core.services.work.runs.domain.operations import OPERATIONS

# The groups a profile names, each the first part of its tools' operations.
COORDINATOR = "coordinator"
MASTER = "master"
GROUPS = (COORDINATOR, MASTER)
# The group of the tools of a run's agent (`TASK_TOOLS`): no profile names it.
RUN_TASK = "task"
# What MCP and the model APIs take as a tool's name.
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
# A tool's name in a text (a brief): its group, `_`, then its verb.
_NAME_IN_TEXT = re.compile(r"\b(?:coordinator|master)_[a-z][a-z_]*[a-z]\b")


def tool_name(operation: str) -> str:
    """`coordinator.master-ask` -> `coordinator_master_ask`."""
    return operation.replace(".", "_").replace("-", "_")


@dataclass(frozen=True)
class AgentTool:
    """One tool: `name` over MCP, the `operation` of the table it calls, its `group`, the `verb` the domain's `handle`
    takes, its `description`, the JSON schema of its arguments (`parameters`), what the tool adds to them (`fixed`),
    and whether it only reads (`reads`: not recorded as an action)."""

    name: str
    operation: str
    group: str
    verb: str
    description: str
    parameters: Mapping[str, Any]
    fixed: Mapping[str, Any] = field(default_factory=dict)
    reads: bool = False

    def arguments(self, given: Mapping[str, Any]) -> dict[str, Any]:
        """The domain's arguments of a call: what the call gives, checked against `parameters`, then what the tool
        fixes. Raises `ValueError`, saying which argument is wrong."""
        _check(self.parameters, dict(given), "the arguments")
        return {**given, **self.fixed}


# The longest text an argument holds, unless its schema has a `maxLength`.
MAX_TEXT = 32_000
_TYPES: dict[str, Any] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def _check(schema: Mapping[str, Any], value: Any, where: str) -> None:
    """The part of JSON Schema the tables use: `type`, `enum`, `minimum`, `maximum`, `items`, `minItems`, `maxItems`,
    `properties`, `required` and `additionalProperties: false`; a text holds at most `maxLength` characters, or
    `MAX_TEXT` with none."""
    kinds = schema.get("type")
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else list(kinds)
        if not any(_TYPES[kind](value) for kind in kinds):
            raise ValueError(f"{where}: {' or '.join(kinds)}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{where}: one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, str) and len(value) > (
        most := schema.get("maxLength", MAX_TEXT)
    ):
        raise ValueError(f"{where}: at most {most} characters")
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"{where}: at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"{where}: at most {schema['maximum']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            raise ValueError(f"{where}: at least {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ValueError(f"{where}: at most {schema['maxItems']}")
        if "items" in schema:
            for item in value:
                _check(schema["items"], item, f"{where} (each)")
    if isinstance(value, dict) and "properties" in schema:
        properties = schema["properties"]
        missing = [name for name in schema.get("required", ()) if name not in value]
        if missing:
            raise ValueError(f"Missing: {', '.join(missing)}.")
        if schema.get("additionalProperties") is False:
            unknown = sorted(name for name in value if name not in properties)
            if unknown:
                raise ValueError(f"Unknown arguments: {', '.join(map(str, unknown))}.")
        for name, item in value.items():
            if name in properties:
                _check(properties[name], item, name)


# -- argument schemas --------------------------------------------------------------------------------------------------


def _number(description: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": 1, "description": description}


def _text(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _numbers(description: str, most: int) -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "integer", "minimum": 1},
        "maxItems": most,
        "description": description,
    }


def _name_or_id(description: str) -> dict[str, Any]:
    return {"type": ["string", "integer"], "description": description}


def _flag(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


def _schema(
    required: tuple[str, ...] = (), **properties: dict[str, Any]
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return schema


TASK = _number("The task's number, as the board shows it (#44 is 44).")
AGENT = _text(
    "Which of the task's agents: its id, its label or its session. Needed when more than one may be meant."
)
BEFORE = _number("The id of an entry: the page ends before it (an older page).")
LIMIT = {
    "type": "integer",
    "minimum": 1,
    "maximum": 200,
    "description": "How many entries, 1 to 200 (default 50).",
}
PROPOSAL = _number("The proposal's number.")
REASON = _text("Your reason: it goes in the notes and your chat.")
COORDINATOR_NAME = _text(
    "A coordinator: a workspace, a project, workspace/project, or `organisation`."
)
AFTER = _numbers("Tasks it comes after: its build starts once they landed.", 10)

# The coordinators' arguments, by verb: (required, properties).
_COORDINATOR: dict[str, tuple[tuple[str, ...], dict[str, dict[str, Any]]]] = {
    "status": (
        (),
        {
            "coordinator": _text(
                "The organisation coordinator only: one coordinator, to read its scope as it sees it."
            )
        },
    ),
    "show": (("task",), {"task": TASK}),
    "log": ((), {"before": BEFORE, "limit": LIMIT}),
    "chat": (
        ("coordinator",),
        {"coordinator": COORDINATOR_NAME, "before": BEFORE, "limit": LIMIT},
    ),
    "reply": (
        ("text",),
        {
            "text": _text("Your answer, as your person reads it in your chat."),
            "task": _number("The task it is about."),
        },
    ),
    "send": (
        ("project", "text"),
        {
            "project": _text(
                "The coordinator to write to: one of your projects, or (the organisation coordinator) "
                "a workspace or workspace/project."
            ),
            "text": _text("The message."),
        },
    ),
    "proposals": ((), {}),
    "file": (("proposal", "reason"), {"proposal": PROPOSAL, "reason": REASON}),
    "fold": (
        ("proposal", "task", "reason"),
        {
            "proposal": PROPOSAL,
            "task": _number("The task the proposal goes on, as a note."),
            "reason": REASON,
        },
    ),
    "subtask": (
        ("proposal", "parent", "reason"),
        {
            "proposal": PROPOSAL,
            "parent": _number("The task it becomes a subtask of."),
            "reason": REASON,
        },
    ),
    "drop": (("proposal", "reason"), {"proposal": PROPOSAL, "reason": REASON}),
    "session": (
        ("task",),
        {
            "task": TASK,
            "agent": AGENT,
            "events": {
                "type": "integer",
                "minimum": 1,
                "maximum": 200,
                "description": "How many of its latest events, 1 to 200 (default 20).",
            },
        },
    ),
    "answer": (
        ("task", "request", "answer"),
        {
            "task": TASK,
            "request": _text(
                "The open request you answer, as coordinator_session shows it: an answer never goes to another one."
            ),
            "answer": _text(
                "An option its request offers (its id or label), or the text of an answer."
            ),
            "agent": AGENT,
        },
    ),
    "tell": (
        ("task", "text"),
        {"task": TASK, "text": _text("The message, marked as yours."), "agent": AGENT},
    ),
    "remind": (("task",), {"task": TASK, "agent": AGENT}),
    "restart": (("task",), {"task": TASK, "agent": AGENT}),
    "resume": (("task",), {"task": TASK, "agent": AGENT}),
    "note": (("task", "text"), {"task": TASK, "text": _text("The note.")}),
    "add-subtask": (
        ("task", "title"),
        {
            "task": TASK,
            "title": _text("The subtask's title."),
            "description": _text("Its description (Markdown)."),
            "after": AFTER,
        },
    ),
    "move": (
        ("task", "column"),
        {"task": TASK, "column": _text("The column: its id or its label.")},
    ),
    "new": (
        ("title",),
        {
            "title": _text("The task's title."),
            "description": _text("Its description (Markdown)."),
            "project": _name_or_id(
                "Its project: a workspace's coordinator names one of its projects, the organisation coordinator "
                "workspace/project; a project's coordinator names none."
            ),
            "column": _text(
                "Incoming or a column left of the first that builds: its id or label."
            ),
            "after": AFTER,
            "lands": _flag("With after: it builds at once and lands only after them."),
            "key": _text(
                "An idempotency key: a repeat with the same key gets the same task."
            ),
        },
    ),
    "retry-landing": (("task",), {"task": TASK}),
    "reopen-pr": (("task",), {"task": TASK}),
    "after": (
        ("task", "others"),
        {
            "task": TASK,
            "others": _numbers(
                "The tasks it comes after (or, with drop, the links to remove).", 10
            ),
            "lands": _flag("It builds at once and lands only after them."),
            "drop": _flag("Remove these links instead."),
        },
    ),
    "escalate": (
        ("task", "why"),
        {"task": TASK, "why": _text("What you saw and what you'd do.")},
    ),
    "ask": (
        ("task", "steps", "reason"),
        {
            "task": TASK,
            "steps": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 3,
                "description": "1 to 3 steps, run in this order once approved: land, move:<column>, lift-hold, "
                "landing:on or landing:off.",
            },
            "reason": _text("Your diagnosis, and what each step will do."),
        },
    ),
    "master-ask": (
        ("reason",),
        {
            "reason": _text(
                "Your diagnosis, which the Master starts from, and what you need it for."
            ),
            "task": _number("The task it is about, if any."),
        },
    ),
    "master-send": (("text",), {"text": _text("The message to your Master.")}),
    "master-status": ((), {}),
    "thread-open": (
        ("title", "text"),
        {
            "title": _text("The thread's title."),
            "text": _text("Its opening: what you found and what you'd do."),
            "projects": {
                "type": "array",
                "items": {"type": ["string", "integer"]},
                "maxItems": 50,
                "description": "Its projects, by name or id.",
            },
            "tasks": _numbers("The tasks it follows.", 50),
        },
    ),
    "threads": ((), {}),
    "thread": (
        ("thread",),
        {"thread": _number("The thread's number."), "before": BEFORE, "limit": LIMIT},
    ),
    "follow": (("task",), {"task": TASK}),
    "unfollow": (("task",), {"task": TASK}),
    "wrap-up": (
        ("summary",),
        {"summary": _text("A short summary: what was done, what is left.")},
    ),
}
_COORDINATOR_READS = frozenset(
    {
        "status",
        "show",
        "log",
        "chat",
        "proposals",
        "session",
        "master-status",
        "threads",
        "thread",
    }
)

# The Master's arguments, by its operation's verb: (domain verb, fixed, required, properties).
_MASTER: dict[
    str, tuple[str, dict[str, Any], tuple[str, ...], dict[str, dict[str, Any]]]
] = {
    "tasks": (
        "tasks",
        {},
        (),
        {"project": _name_or_id("One project only: its id or name.")},
    ),
    "show": ("show", {}, ("id",), {"id": TASK}),
    "api": (
        "api",
        {},
        ("method", "path"),
        {
            "method": {
                "type": "string",
                "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
            },
            "path": _text(
                "A route of the work service's API, like /api/work/tasks/44."
            ),
            "body": {"description": "A write's JSON body."},
            "why": _text("A write's reason, which your person reads before answering."),
        },
    ),
    "git": (
        "git",
        {},
        ("argv",),
        {
            "argv": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": 'git\'s arguments, without git: like ["log", "-5"].',
            },
            "task": _number("Where it runs: the task's sandbox."),
            "project": _name_or_id(
                "Where it runs: the project's checkout (its id or name)."
            ),
            "why": _text("A write's reason, which your person reads before answering."),
        },
    ),
    "wait": ("wait", {}, ("id",), {"id": _number("The request's id.")}),
    "finish": (
        "finish",
        {},
        ("outcome",),
        {"outcome": _text("What you found, what changed, and what is left.")},
    ),
    "coordinator-list": ("coordinator", {"action": "list"}, (), {}),
    "coordinator-log": (
        "coordinator",
        {"action": "log"},
        ("target",),
        {"target": COORDINATOR_NAME, "before": BEFORE, "limit": LIMIT},
    ),
    "coordinator-send": (
        "coordinator",
        {"action": "send"},
        ("target", "text"),
        {"target": COORDINATOR_NAME, "text": _text("Your instructions.")},
    ),
}
_MASTER_READS = frozenset(
    {"tasks", "show", "wait", "coordinator-list", "coordinator-log"}
)


def _tools() -> dict[str, AgentTool]:
    tools: dict[str, AgentTool] = {}
    for verb, (required, properties) in _COORDINATOR.items():
        operation = f"{COORDINATOR}.{verb}"
        tools[tool_name(operation)] = AgentTool(
            tool_name(operation),
            operation,
            COORDINATOR,
            verb,
            OPERATIONS[operation],
            _schema(required, **properties),
            reads=verb in _COORDINATOR_READS,
        )
    for verb, (domain_verb, fixed, required, properties) in _MASTER.items():
        operation = f"{MASTER}.{verb}"
        tools[tool_name(operation)] = AgentTool(
            tool_name(operation),
            operation,
            MASTER,
            domain_verb,
            OPERATIONS[operation],
            _schema(required, **properties),
            fixed,
            reads=verb in _MASTER_READS,
        )
    return tools


TOOLS: dict[str, AgentTool] = _tools()


# The longest text a task tool takes: a plan's. The board has its own limit for each text, and says it.
MAX_TASK_TEXT = 200_000
# The most files of one `task_attach`.
MAX_ATTACHED = 20


def _long_text(description: str) -> dict[str, Any]:
    return {**_text(description), "maxLength": MAX_TASK_TEXT}


# The arguments of a run's agent, by verb: (required, properties).
_TASK: dict[str, tuple[tuple[str, ...], dict[str, dict[str, Any]]]] = {
    "show": (
        (),
        {
            "id": _number(
                "Another task of this project, by its number (#44 is 44). None: your own task."
            )
        },
    ),
    "note": (
        ("text",),
        {
            "text": _long_text("The note (Markdown)."),
            "task": _number(
                "The number of a task of your task's family (its parent or a sibling), to write the note there. "
                "None: your own task."
            ),
            "at": _text(
                "Pins the note to code lines of your checkout, as they are now: `<path>:<line>` or "
                "`<path>:<line>-<end>`, the path from the repository's root. The note names the commit your "
                "checkout is on, so commit these lines first. On your own task only."
            ),
        },
    ),
    "move": (
        ("stage",),
        {
            "stage": _text(
                "The column to move the task to, by its id, like `review`: `task_show` lists the moves."
            )
        },
    ),
    "approve": ((), {}),
    "describe": (
        ("text",),
        {"text": _long_text("The whole new description (Markdown).")},
    ),
    "summary": (
        ("text",),
        {"text": _long_text("The whole new summary (Markdown).")},
    ),
    "family": ((), {}),
    "files": ((), {}),
    "attach": (
        ("paths",),
        {
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": MAX_ATTACHED,
                "description": "The files, each by its absolute path in your sandbox.",
            }
        },
    ),
    "new": (
        ("text",),
        {
            "text": _long_text(
                "`=== <title>` on the first line, then the description (Markdown)."
            )
        },
    ),
    "subtask": (
        ("text",),
        {
            "text": _long_text(
                "`=== <title>` on the first line, then the description (Markdown)."
            ),
            "after": _numbers(
                "The numbers of the siblings it comes after: it starts once they landed.",
                10,
            ),
        },
    ),
    "split": (
        ("plan",),
        {
            "plan": _long_text(
                "One section per subtask: `=== <title>`, then `after: 1, 3` (the positions in the plan of the "
                "subtasks it comes after) if any, then its description (Markdown)."
            )
        },
    ),
    "workflow": (
        (),
        {
            "name": _name_or_id(
                "The workflow to put the task on, by its name or number. None: list them."
            )
        },
    ),
}
_TASK_READS = frozenset({"show", "family", "files"})


def _task_tools() -> dict[str, AgentTool]:
    tools: dict[str, AgentTool] = {}
    for verb, (required, properties) in _TASK.items():
        operation = f"{RUN_TASK}.{verb}"
        tools[tool_name(operation)] = AgentTool(
            tool_name(operation),
            operation,
            RUN_TASK,
            verb,
            OPERATIONS[operation],
            _schema(required, **properties),
            reads=verb in _TASK_READS,
        )
    return tools


TASK_TOOLS: dict[str, AgentTool] = _task_tools()


def group_tools(group: str) -> list[AgentTool]:
    """The tools of a group, in the table's order."""
    return [tool for tool in TOOLS.values() if tool.group == group]


def tool_names(text: str) -> set[str]:
    """Every coordinator or Master tool name in a text: `coordinator_status`, `master_coordinator_send`..."""
    return set(_NAME_IN_TEXT.findall(text))
