"""The Work tools of a run's agent on ABI's MCP route (``task_show``,
``task_move``...): what each one does with the work service and the session's
sandbox. The route (``..._MCP.py``) registers them and runs each call here, in a
worker thread, in the call context of the session's owner narrowed by the
session key.

Every tool calls ``WorkService.agent_task`` with the id and the container of the
key's session, never a value the agent gives: the task is the one linked to that
session, and the work service checks the owner's rights on it. These tools also
use the session's sandbox, through the ``agent_session`` service:

* ``task_files`` puts each file of the task into the sandbox, once its sha256 is
  checked here;
* ``task_attach`` reads each path from the sandbox, then uploads the files, which
  the work service attaches all at once or not at all;
* ``task_move`` and ``task_approve`` give the work service the session's clone: a
  build that moves on is refused while the forge lacks the commit it is on;
* ``task_note`` with ``at`` reads the lines it pins from the session's clone, and
  the commit the clone is on: lines not committed yet are not in that commit, so
  the tool's text asks for a commit first.

An answer is the operation's JSON, and a short text that says what happened. The
text of a tool that reads holds the JSON too, for a client that reads only text.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import re
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from typing import IO, Any
from urllib.parse import unquote, urlparse

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    FileReadError,
    FileTooBigError,
    FileWriteError,
    InvalidContentError,
    Session,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import repository_folder
from naas_abi_core.services.work.board.domain.comments import MAX_LINES, clean_path, parse_anchor
from naas_abi_core.services.work.board.domain.files import (
    DEFAULT_CONTENT_TYPE,
    MAX_CHUNK,
    MAX_FILE_SIZE,
    MAX_TASK_SIZE,
)
from naas_abi_core.services.work.board.domain.models import InvalidTask
from naas_abi_core.services.work.board.domain.plan import parse_new_task, parse_subtask
from naas_abi_core.services.work.runs.domain.agent_tools import TASK_TOOLS
from naas_abi_core.services.work.WorkPorts import (
    AgentClone,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
)

# Where a session's start clones its repository: ``/sandbox/<name>``.
CLONES = "/sandbox"
# The largest file a pinned note quotes lines of, and the largest ``packed-refs``.
MAX_CODE_BYTES = 5 * 1024 * 1024
MAX_REF_BYTES = 1024
# A file on its way to the sandbox stays in memory up to this size.
SPOOL_BYTES = 1024 * 1024
# The type of a file that ``mimetypes`` reads as a compressed one (``r.csv.gz`` is
# ``text/csv`` with the encoding ``gzip``): the bytes attached are the archive's.
_COMPRESSED = {"gzip": "application/gzip"}
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_BRANCH_REF = re.compile(r"refs/heads/[^\s\x00-\x1f\x7f]{1,240}")

NOT_SERVED_HERE = (
    "The Work tools answer on the engine that serves the work service: this one does not."
)
NO_CLONE = (
    "This session has no clone of a repository to pin a note to: write the note without `at`, "
    "with the place in its text."
)
NO_COMMIT = "The commit of your checkout can't be read: write the note without `at`."


@dataclass(frozen=True)
class Answer:
    """A tool's answer: the operation's JSON, and what happened in a few words."""

    data: dict[str, Any]
    said: str
    reads: bool = False

    @property
    def text(self) -> str:
        if not self.reads:
            return self.said
        return f"{self.said}\n\n{json.dumps(self.data, ensure_ascii=False)}"


@dataclass(frozen=True)
class Tools:
    """The tools of one call: the key's ``session``, the ``agent_session``
    service (``sessions``) and the work service (``work``)."""

    session: Session
    sessions: Any
    work: Any

    def call(self, name: str, given: dict[str, Any]) -> Answer:
        """The tool ``name`` with the arguments ``given``. Raises the errors of
        the two services; a wrong argument is ``WorkInvalid``."""
        tool = TASK_TOOLS[name]
        try:
            arguments = tool.arguments(given)
        except ValueError as exc:
            raise WorkInvalid(str(exc)) from None
        try:
            answer: Answer = getattr(self, f"_{tool.verb}")(**arguments)
        except InvalidTask as exc:  # a text or a place that does not parse
            raise WorkInvalid(str(exc)) from None
        return answer

    def _op(self, op: str, clone: AgentClone | None = None, /, **args: Any) -> dict[str, Any]:
        agent_task = getattr(self.work, "agent_task", None)
        if not callable(agent_task):  # a client of the work service: no such call there
            raise WorkUnavailable(NOT_SERVED_HERE)
        given = {"clone": clone} if clone is not None else {}
        done: dict[str, Any] = agent_task(
            self.session.id, self.session.container, op, args, **given
        )
        return done

    # -- the task --------------------------------------------------------------------------

    def _show(self, id: int | None = None) -> Answer:
        done = self._op("show", **({} if id is None else {"id": id}))
        where = done.get("label") or done["stage"]
        said = f"#{done['id']} {done['title']!r} is in {where}."
        if moves := done.get("moves"):
            said += f" You may move it to: {', '.join(moves)}."
        return Answer(done, said, reads=True)

    def _family(self) -> Answer:
        done = self._op("family")
        said = f"#{done['parent']['id']} has {_count(done['subtasks'], 'subtask')}."
        return Answer(done, said, reads=True)

    def _describe(self, text: str) -> Answer:
        done = self._op("describe", description=text)
        return Answer(done, f"The description of #{done['id']} is replaced.")

    def _summary(self, text: str) -> Answer:
        done = self._op("summary", text=text)
        return Answer(done, f"The summary of #{done['id']} is replaced.")

    def _note(self, text: str, task: int | None = None, at: str | None = None) -> Answer:
        if at is not None:
            if task is not None:
                raise WorkInvalid("`at` pins a note on your own task: give no `task` with it.")
            comment = self._pinned(at)
            done = self._op("note_at", comment={**comment, "body": text})
            return Answer(done, f"Note added to #{done['id']}, pinned to {at.strip()}.")
        if task is not None:
            done = self._op("note_to", task=task, body=text)
        else:
            done = self._op("note", body=text)
        return Answer(done, f"Note added to #{done['id']}.")

    def _move(self, stage: str) -> Answer:
        return _taken(self._leave("move", stage=stage))

    def _approve(self) -> Answer:
        return _taken(self._leave("approve"))

    def _leave(self, op: str, **args: Any) -> dict[str, Any]:
        """The operation with the session's clone: read only for a build."""
        repository = self.session.repository
        if not repository:
            return self._op(op, **args)
        clone = f"{CLONES}/{repository_folder(repository)}"
        return self._op(op, AgentClone(repository, partial(self._commit, clone)), **args)

    def _workflow(self, name: str | int | None = None) -> Answer:
        if name is None:
            done = self._op("workflow")
            fixed = f" It is fixed: {done['fixed']}" if done.get("fixed") else ""
            said = f"#{done['id']} follows the {done['workflow']['name']} workflow.{fixed}"
            return Answer(done, said, reads=True)
        done = self._op("workflow", name=str(name))
        follows = "follows now" if done["changed"] else "follows already"
        return Answer(done, f"#{done['id']} {follows} the {done['workflow']['name']} workflow.")

    # -- new tasks -------------------------------------------------------------------------

    def _new(self, text: str) -> Answer:
        title, description = parse_new_task(text)
        done = self._op("create_task", title=title, description=description)
        if made := done.get("task"):
            said = f"#{made['id']} {made['title']!r} waits in {made['label']}."
        else:
            proposal = done.get("proposal") or {}
            said = f"The project's coordinator has it as proposal {proposal.get('id')}."
            if proposal.get("why"):
                said = f"It was not filed: {proposal['why']}"
        return Answer(done, said)

    def _subtask(self, text: str, after: list[int] | None = None) -> Answer:
        title, description, named = parse_subtask(text)
        siblings = sorted({*named, *(after or ())})
        done = self._op("add_subtask", title=title, description=description, after=siblings)
        said = (
            f"#{done['subtask']['id']} {done['subtask']['title']!r} is a new subtask of "
            f"#{done['id']}."
        )
        if waiting := done.get("waiting"):
            said += f" It waits for {', '.join(f'#{i}' for i in waiting)} to land."
        if done.get("back"):
            said += f" #{done['id']} is in {done['label']} and waits for it to land."
        if done.get("stopped"):
            said += " Your work on it ends here."
        return Answer(done, said)

    def _split(self, plan: str) -> Answer:
        done = self._op("split", plan=plan)
        said = f"#{done['id']} has {_count(done['subtasks'], 'subtask')}"
        if kept := done.get("kept"):
            numbers = ", ".join(f"#{t['id']}" for t in kept)
            said += f"; kept as they are: {numbers}"
        return Answer(done, f"{said}.")

    # -- the sandbox: files, and the lines of a pinned note --------------------------------

    def _files(self) -> Answer:
        done = self._op("files")
        files = [self._to_sandbox(file) for file in done["files"]]
        given = [f for f in files if "path" in f]
        if files and not given:
            errors = "; ".join(f"{f['name']}: {f['error']}" for f in files)
            raise WorkInvalid(f"No file of #{done['id']} is in your sandbox. {errors}")
        lines = [
            f"- {f['name']}: {f['path']}" if "path" in f else f"- {f['name']}: {f['error']}"
            for f in files
        ]
        said = f"#{done['id']} has no file."
        if files:
            said = "\n".join([f"The files of #{done['id']}, in your sandbox:", *lines])
        return Answer({"id": done["id"], "files": files}, said)

    def _to_sandbox(self, file: dict[str, Any]) -> dict[str, Any]:
        """One file of the task with its ``path`` in the session's sandbox, or
        with the ``error`` that kept it out: the agent still learns where the
        others are."""
        try:
            return {**file, "path": self._written(file)}
        except (FileTooBigError, FileWriteError, WorkInvalid, WorkNotFound) as exc:
            return {**file, "error": str(exc)}

    def _written(self, file: dict[str, Any]) -> str:
        """Writes one file of the task into the session's sandbox: its path."""
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES) as data:
            digest = hashlib.sha256()
            offset = 0
            while offset < file["size"]:
                part = self._op("file", id=file["id"], offset=offset)
                chunk = base64.b64decode(part["data"])
                if not chunk:
                    break
                digest.update(chunk)
                data.write(chunk)
                offset += len(chunk)
            if offset != file["size"] or digest.hexdigest() != file["sha256"]:
                raise WorkInvalid("It came damaged: run `task_files` again.")
            # No content type: an image keeps its name (a pasted one gets a new one).
            link = self.sessions.add_file(
                self.session.id,
                name=file["name"],
                content_type=None,
                data=_chunks(data),
                size=offset,
            )
        return unquote(urlparse(link["uri"]).path)

    def _attach(self, paths: list[str]) -> Answer:
        with ExitStack() as opened:
            files = []
            room = MAX_TASK_SIZE
            for path in paths:
                file = opened.enter_context(self._read(path, min(MAX_FILE_SIZE, room)))
                room -= file.size
                files.append(file)
            declared = [
                {
                    "name": file.name,
                    "content_type": _content_type(file.name),
                    "size": file.size,
                    "sha256": file.sha256,
                }
                for file in files
            ]
            upload = self._op("upload_start", files=declared)["upload"]
            for index, file in enumerate(files):
                offset = 0
                for chunk in file.chunks(MAX_CHUNK):
                    data = base64.b64encode(chunk).decode()
                    self._op("upload_chunk", upload=upload, file=index, offset=offset, data=data)
                    offset += len(chunk)
            done = self._op("upload_finish", upload=upload)
        names = [
            f"{f['name']} (replaces your earlier one)" if f.get("replaced") else f["name"]
            for f in done["files"]
        ]
        return Answer(done, f"Attached to #{done['id']}: {', '.join(names)}.")

    def _read(self, path: str, max_bytes: int) -> Any:
        """The file at ``path`` in the sandbox. A refusal names the path: with
        several of them, the agent must know which one."""
        try:
            return self.sessions.read_file(self.session.id, path, max_bytes=max_bytes)
        except (InvalidContentError, FileReadError, FileTooBigError) as exc:
            raise WorkInvalid(f"{path[:200]!r}: {exc}. Nothing was attached.") from None

    def _pinned(self, at: str) -> dict[str, Any]:
        """The comment of a note pinned at ``<path>:<line>[-<end>]``, with no
        body: the lines as they are in the session's clone, and its commit."""
        path, line, end = parse_anchor(at)
        path = clean_path(path)
        if end - line + 1 > MAX_LINES:
            raise WorkInvalid(f"{path}: a note is pinned to at most {MAX_LINES} lines.")
        if not self.session.repository:
            raise WorkInvalid(NO_CLONE)
        clone = f"{CLONES}/{repository_folder(self.session.repository)}"
        try:
            text = self._text(f"{clone}/{path}", MAX_CODE_BYTES)
        except (InvalidContentError, FileReadError, FileTooBigError) as exc:
            raise WorkInvalid(f"{path}: {exc}") from None
        lines = text.replace("\r\n", "\n").split("\n")
        if lines[-1] == "":  # the line break that ends the last line
            lines.pop()
        if end > len(lines):
            raise WorkInvalid(f"{path} has {len(lines)} lines: there is no line {end}.")
        return {
            "path": path,
            "side": "new",
            "line": line,
            "end_line": end,
            "commit": self._commit(clone),
            "text": "\n".join(lines[line - 1 : end]),
        }

    def _commit(self, clone: str) -> str:
        """The commit the clone is on, read from its ``.git`` as git keeps it:
        ``HEAD`` holds it, or names a branch, which has a file of its own or a
        line in ``packed-refs``."""
        read = partial(self._text_or_none, max_bytes=MAX_REF_BYTES)
        head = (read(f"{clone}/.git/HEAD") or "").strip()
        ref = head.removeprefix("ref: ").strip()
        if head.startswith("ref: ") and _BRANCH_REF.fullmatch(ref):
            head = (read(f"{clone}/.git/{ref}") or "").strip()
            if not head:
                packed = self._text_or_none(f"{clone}/.git/packed-refs", MAX_CODE_BYTES) or ""
                head = next(
                    (
                        commit
                        for commit, _, name in (row.partition(" ") for row in packed.split("\n"))
                        if name.strip() == ref
                    ),
                    "",
                )
        if not _COMMIT.fullmatch(head):
            raise WorkInvalid(NO_COMMIT)
        return head

    def _text(self, path: str, max_bytes: int) -> str:
        with self.sessions.read_file(self.session.id, path, max_bytes=max_bytes) as file:
            data: bytes = file.read()
        return data.decode("utf-8", "replace")

    def _text_or_none(self, path: str, max_bytes: int) -> str | None:
        """None for a file that is not there; a read that fails is raised."""
        try:
            return self._text(path, max_bytes)
        except InvalidContentError:
            return None


def _chunks(data: IO[bytes]) -> Iterator[bytes]:
    data.seek(0)
    while chunk := data.read(MAX_CHUNK):
        yield chunk


def _content_type(name: str) -> str:
    """The type of a file by its name, of the bytes it holds."""
    guessed, encoding = mimetypes.guess_type(name)
    if encoding:
        return _COMPRESSED.get(encoding, DEFAULT_CONTENT_TYPE)
    return guessed or DEFAULT_CONTENT_TYPE


def _count(items: list[Any], what: str) -> str:
    return f"{len(items)} {what}{'s' if len(items) != 1 else ''}"


def _taken(done: dict[str, Any]) -> Answer:
    """What a move or an approval did: the task moved, a vote counted, an
    approval recorded on a held task, or nothing. A hold that keeps the task where
    it is gives its reason."""
    task, here = f"#{done['id']}", done["label"]
    vote = done.get("vote")
    if done["moved"]:
        said = (
            f"{task} is in {here} now. Your work on it in the last column is done: end your turn."
        )
    elif vote:
        waiting = [*vote.get("waiting", ()), *vote.get("blocked", ())]
        said = f"Your vote counts. {task} stays in {here}"
        said += f" until {', '.join(waiting)} voted too." if waiting else "."
    elif done.get("approval"):
        said = f"Your approval of {task} is recorded. It stays in {here}."
    else:
        said = f"{task} stays in {here}."
    if not done["moved"] and done.get("held"):
        said += f" It is held: {done['held']}"
    return Answer(done, said)
