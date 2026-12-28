"""The operations agents are told about in their briefs: one table for runs, the coordinators and the Master.

The coordinators' and the Master's operations are MCP tools on ABI's MCP route (`agent_tools.py`): a tool's name is
its operation's with `_` for `.` and `-` (`coordinator.master-ask` is `coordinator_master_ask`), its description the
operation's text here, and a brief names it so, with its arguments by name: `coordinator_show(task)`. A run's agents'
operations (`task.*`) are tools of the same route (`task.move` is `task_move`), and their briefs keep the names
`group.verb`, then their arguments, like a command line with no program: `task.move review`; one that takes a text says
so: "`task.note` with the note as its text". Each of those briefs says once how a name reads as a tool
(`briefs.OPERATIONS_ARE_TOOLS`), so it names only operations that have one. Landing has none: the landing agent leaves
a note, and a person lands the task again. `secret.*` has none for a run's agent yet. Each name a brief
uses is in `OPERATIONS` (a test reads every brief), so that the tools can be checked against one list.

Not here: the Master's SQL console, which is not part of the work service (its actions are `work` API calls).
"""

import re

OPERATIONS: dict[str, str] = {
    # A task's agents, on the task their session is linked to.
    "task.show": "Prints the task, its notes and where its agent may move it; with an `id`, another task of the project.",
    "task.note": "Adds a note, its text given, for whoever works on the task next; `at` (`<path>:<line>`) pins it to code "
    "lines, `task` writes it on a task of the family.",
    "task.move": "Moves the task to a column, as its workflow lets the agent.",
    "task.approve": "Approves the task on its column's approving edge: the work service moves it on.",
    "task.family": "Lists the task's parent and subtasks, with their stage, branch and landed work.",
    "task.files": "Puts the files attached to the task into its sandbox, and says where each one is.",
    "task.attach": "Attaches files the agent made to the task, by their paths in its sandbox.",
    "task.summary": "Replaces the task's summary with its text: what was done, how to check it, what's left.",
    "task.describe": "Replaces the task's description with its text (Markdown).",
    "task.new": "Adds a task for work outside this one, its text `=== <title>` then its description.",
    "task.subtask": "Adds a subtask to the task's family, its text `=== <title>` then its description.",
    "task.split": "Splits the task into subtasks, its text the plan: one `=== <title>` section per subtask.",
    "task.workflow": "Lists the saved workflows; with a name, puts the task on another one before its build starts.",
    # Secrets, by name: an agent never reads a value.
    "secret.list": "Lists the secrets the agent may use: their names, levels and descriptions.",
    "secret.run": "Runs one command with the named secrets in its environment, as $NAME.",
    # A coordinator, on its scope.
    "coordinator.status": "Lists the scope's tasks, their live sessions and what waits on someone, closest to Done first.",
    "coordinator.show": "Prints a task of the scope, archived or not, with its notes and sessions.",
    "coordinator.log": "Prints the coordinator's chat, or a thread's log.",
    "coordinator.chat": "Prints another coordinator's chat.",
    "coordinator.reply": "Answers in the coordinator's chat, or a thread, with the text.",
    "coordinator.send": "Sends a message to another coordinator, which wakes it.",
    "coordinator.proposals": "Lists the tasks agents filed for the coordinator to settle.",
    "coordinator.file": "Files a proposal as a task of its own in Incoming, with the reason.",
    "coordinator.fold": "Adds a proposal as a note on a task, with the reason.",
    "coordinator.subtask": "Makes a proposal a subtask of a task, with the reason.",
    "coordinator.drop": "Drops a proposal, with the reason.",
    "coordinator.session": "Prints the agent session of a task's agent that waits: its open request and latest events.",
    "coordinator.answer": "Answers an open request of a task's agent session, the one it read: an option, or the text of an answer.",
    "coordinator.tell": "Sends a message to a task's agent session, marked as the coordinator's.",
    "coordinator.remind": "Reminds a reviewer that stopped on its report.",
    "coordinator.restart": "Starts a task's column agents again after a failed start.",
    "coordinator.resume": "Resumes a task's agent whose session ended.",
    "coordinator.note": "Adds a note on a task.",
    "coordinator.add-subtask": "Adds a subtask to a task, with its title and description.",
    "coordinator.move": "Moves a task where its agents may move it.",
    "coordinator.new": "Makes a task at once in a project of the scope, with its title and description; "
    "a repeat with the same `key` gets the same task.",
    "coordinator.retry-landing": "Lands a task again after its landing failed: never a held task.",
    "coordinator.reopen-pr": "Reopens the pull request the work service made for a task, closed without being merged.",
    "coordinator.after": "Links a task to come after others (starts after, or lands after with `lands`); `drop` "
    "removes the links.",
    "coordinator.escalate": "Hands a task's waits up the chain, saying why.",
    "coordinator.ask": "Asks the owner for steps a coordinator never takes alone (land, move:<column>, lift-hold, "
    "landing:on, landing:off), with the reason.",
    "coordinator.thread-open": "Opens a thread, with its title and its opening.",
    "coordinator.threads": "Lists the coordinator's threads, open first.",
    "coordinator.thread": "Prints one thread's log, read-only.",
    "coordinator.master-ask": "Asks the owner for a Master of the coordinator's own, with the diagnosis as the reason.",
    "coordinator.master-send": "Sends a message to the coordinator's live Master.",
    "coordinator.master-status": "Shows the coordinator's Master, or its open request for one.",
    "coordinator.follow": "Follows a task of the coordinator's scope in a thread.",
    "coordinator.unfollow": "Stops following a task in a thread.",
    "coordinator.wrap-up": "Ends a thread once its thing is done, with a short summary.",
    # The Master.
    "master.tasks": "Lists the tasks on the board, of every project or of one.",
    "master.show": "Prints any task, archived or not, with its notes, sessions, branch and base.",
    "master.api": "Calls a route of the work service's API; a write waits for the owner's approval.",
    "master.git": "Runs git in a task's sandbox or a project's checkout; a write waits for the owner's approval.",
    "master.wait": "Waits again for the owner's answer to a write request.",
    "master.finish": "Ends a coordinator's Master, with its outcome.",
    "master.coordinator-list": "Lists every coordinator: on or off, live or asleep, and what its chat holds.",
    "master.coordinator-log": "Prints a coordinator's chat.",
    "master.coordinator-send": "Sends instructions to a coordinator, which wakes it.",
}

_NAME = re.compile(r"\b(?:task|secret|coordinator|master)\.[a-z][a-z_-]*")


def operation_names(text: str) -> set[str]:
    """Every operation name in a text: `task.move`, `coordinator.master-ask`…"""
    return {name.rstrip("-_") for name in _NAME.findall(text)}
