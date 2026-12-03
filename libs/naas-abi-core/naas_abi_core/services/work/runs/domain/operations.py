"""The operations agents are told about in their briefs: one table for runs, the coordinators and the Master.

A brief names an operation as `group.verb`, then its arguments, like a command line with no program:
`task.move review`. An operation that takes a text (a note, a description, a reply) says so: "`task.note` with the
note as its text". The names are placeholders until the agents' tools over MCP exist, which take these names. Each name
a brief uses is in `OPERATIONS` (a test reads every brief), so that the tools can be checked against one list.

Not here: the Master's SQL console, which is not part of the work service (its actions are `work` API calls).
"""

import re

OPERATIONS: dict[str, str] = {
    # A task's agents, on the task their session is linked to.
    "task.show": "Prints the task, its notes and where its agent may move it; with an id, another task of the project.",
    "task.note": "Adds a note, its text given, for whoever works on the task next; `--at <path>:<line>` pins it to code.",
    "task.move": "Moves the task to a column, as its workflow lets the agent.",
    "task.approve": "Approves the task on its column's approving edge: the work service moves it on.",
    "task.family": "Lists the task's parent and subtasks, with their stage, branch and landed work.",
    "task.files": "Downloads the files attached to the task into its sandbox, and prints where each one is.",
    "task.attach": "Attaches files the agent made to the task.",
    "task.summary": "Replaces the task's summary with its text: what was done, how to check it, what's left.",
    "task.describe": "Replaces the task's description with its text (Markdown).",
    "task.new": "Adds a task for work outside this one, its text `=== <title>` then its description.",
    "task.subtask": "Adds a subtask to the task's family, its text `=== <title>` then its description.",
    "task.split": "Splits the task into subtasks, its text the plan: one `=== <title>` section per subtask.",
    "task.land": "Lands the task again, once its landing agent cleared the way.",
    "task.workflow": "Lists the saved workflows; with a name, puts the task on another one before its build starts.",
    # Secrets, by name: an agent never reads a value.
    "secret.list": "Lists the secrets the agent may use: their names, levels and descriptions.",
    "secret.run": "Runs one command with the named secrets in its environment, as $NAME.",
    # A coordinator, on its scope.
    "coordinator.status": "Lists the scope's tasks, their live sessions and what waits on someone, closest to Done first.",
    "coordinator.show": "Prints a task of the scope, archived or not, with its notes and sessions.",
    "coordinator.log": "Prints the coordinator's chat, or a thread's log.",
    "coordinator.chat": "Prints another coordinator's chat.",
    "coordinator.reply": "Answers in the coordinator's chat, or a thread, with its text.",
    "coordinator.send": "Sends a message, its text, to another coordinator, which wakes it.",
    "coordinator.proposals": "Lists the tasks agents filed for the coordinator to settle.",
    "coordinator.file": "Files a proposal as a task of its own in Incoming.",
    "coordinator.fold": "Adds a proposal as a note on a task.",
    "coordinator.subtask": "Makes a proposal a subtask of a task.",
    "coordinator.drop": "Drops a proposal, its reason as its text.",
    "coordinator.session": "Prints the agent session of a task's agent that waits: its open request and latest events.",
    "coordinator.answer": "Answers the open request of a task's agent session: an option, or the text of an answer.",
    "coordinator.tell": "Sends a message, its text, to a task's agent session, marked as the coordinator's.",
    "coordinator.remind": "Reminds a reviewer that stopped on its report.",
    "coordinator.restart": "Starts a task's column agents again after a failed start.",
    "coordinator.resume": "Resumes a task's agent whose session ended.",
    "coordinator.note": "Adds a note, its text, on a task.",
    "coordinator.add-subtask": "Adds a subtask to a task, its text `=== <title>` then its description.",
    "coordinator.move": "Moves a task where its agents may move it.",
    "coordinator.new": "Makes a task at once in a project of the scope, its text `=== <title>` then its description; "
    "a repeat with the same `--key` gets the same task.",
    "coordinator.retry-landing": "Lands a task again after its landing failed: never a held task.",
    "coordinator.reopen-pr": "Reopens the pull request the work service made for a task, closed without being merged.",
    "coordinator.after": "Links a task to come after others (starts after, or lands after with `--lands`).",
    "coordinator.escalate": "Hands a task's waits up the chain, its reason as its text.",
    "coordinator.ask": "Asks the owner for steps a coordinator never takes alone, its reason as its text.",
    "coordinator.thread-open": "Opens a thread, its text `=== <title>` then its opening.",
    "coordinator.threads": "Lists the coordinator's threads, open first.",
    "coordinator.thread": "Prints one thread's log, read-only.",
    "coordinator.master-ask": "Asks the owner for a Master of the coordinator's own, its diagnosis as its text.",
    "coordinator.master-send": "Sends a message, its text, to the coordinator's live Master.",
    "coordinator.master-status": "Shows the coordinator's Master, or its open request for one.",
    "coordinator.follow": "Follows a task of the coordinator's scope in a thread.",
    "coordinator.unfollow": "Stops following a task in a thread.",
    "coordinator.wrap-up": "Ends a thread once its thing is done, a short summary as its text.",
    # The Master.
    "master.tasks": "Lists the tasks on the board, of every project or of one.",
    "master.show": "Prints any task, archived or not, with its notes, sessions, branch and base.",
    "master.api": "Calls a route of the work service's API; a write waits for the owner's approval.",
    "master.git": "Runs git in a task's sandbox or a project's checkout; a write waits for the owner's approval.",
    "master.wait": "Waits again for the owner's answer to a write request.",
    "master.finish": "Ends a coordinator's Master, its outcome as its text.",
    "master.coordinator-list": "Lists every coordinator: on or off, live or asleep, and what its chat holds.",
    "master.coordinator-log": "Prints a coordinator's chat.",
    "master.coordinator-send": "Sends instructions, their text, to a coordinator, which wakes it.",
}

_NAME = re.compile(r"\b(?:task|secret|coordinator|master)\.[a-z][a-z_-]*")


def operation_names(text: str) -> set[str]:
    """Every operation name in a text: `task.move`, `coordinator.master-ask`…"""
    return {name.rstrip("-_") for name in _NAME.findall(text)}
