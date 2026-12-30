"""`RunSandboxes` on the engine's services: the work service looks into the sandbox of a finished run, takes the keys
of a person who left away from it, and saves its work for the admin who takes it over.

**Who.** The session is read as the work service's account. The sandbox is reached as the engine alone, in the
container of the session's start: never on behalf of its person, who may have no right left, and never as the admin,
who has none on a personal sandbox. The checks of the caller come before (`WorkService.take_over`).

**The sandbox is its person's, so nothing in it is trusted.** Each command runs with a clean environment, the image's
own programs, and no git settings of the person or of the clone: the save reads the clone's objects and files into a
git folder of its own, so no hook, filter, monitor or credential helper of the clone runs. For the one push of a save,
the sandbox holds a git credential of the admin (`lend_git_credential`), whose value no process sees. Every other
process of the sandbox is frozen meanwhile. The credential is taken away before anything else of the clone is read.

**What counts as work**: files of the clone that differ from its last commit or that git does not track, commits of a
branch, of a detached head or of a stash that no remote branch holds, and the same in a repository nested in the clone
and in each other work tree. Files that git ignores, tags, and files next to the clone do not count. In a sandbox with
no clone, every file of the home counts, but for the agent's own (`AGENTS_OWN`).

A sandbox that is stopped starts for the command, and stops again after it."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_ERROR,
    PHASE_RUNNING,
    WorkspaceNotFoundError,
    repository_folder,
)
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.runs.domain.models import (
    Look,
    SandboxUnread,
    Taken,
    TakeOverRefused,
    Taker,
)

log = logging.getLogger(__name__)

HOME = "/sandbox"  # a sandbox's home, where a session's start clones its repository: `/sandbox/<name>`
ENVIRONMENT = {
    "PATH": "/usr/bin:/bin",
    "HOME": "/nonexistent",
    "LC_ALL": "C.UTF-8",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
}
READY_SECONDS = 180.0
COMMAND_SECONDS = 120.0
SAVE_SECONDS = 300.0
ENOUGH = 64 * 1024  # the output kept of a command that answers in lines
REVOKE_TRIES = 3

# What an agent, its tools and the shell keep in the home: settings, chat, logins, caches. Never work, never copied.
AGENTS_OWN = frozenset(
    (
        ".agents",
        ".bash_history",
        ".bash_logout",
        ".bashrc",
        ".bun",
        ".cache",
        ".claude",
        ".claude.json",
        ".claude.json.backup",
        ".codex",
        ".config",
        ".gitconfig",
        ".local",
        ".node_repl_history",
        ".npm",
        ".npmrc",
        ".opencode",
        ".openshell",
        ".pastes",
        ".pki",
        ".profile",
        ".python_history",
        ".ssh",
        ".viminfo",
        ".wget-hsts",
    )
)

# One line for each thing found, `<kind> <count> <path>`; `end` last, so that an answer cut short is never "nothing".
# $1 the clone; $2 a new folder; $3 the commit of the clone that is on the forge already, with its files ("" for none).
LOOK = r"""set -eu
clone=$1 own=$2 saved=$3
[ -e "$clone/.git" ] || { echo "none 0 ."; echo end; exit 0; }
mkdir -m 700 "$own"; trap 'rm -rf "$own"' EXIT
n=0
safe() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
files() {
  # The tree of the files as they are, against the last commit, with none of the clone's settings.
  n=$((n+1)); at=$own/$n
  objects=$(cd "$1" && cd "$(safe rev-parse --git-common-dir)" && pwd)/objects
  git init --quiet --bare "$at"
  printf '%s\n' "$objects" > "$at/objects/info/alternates"
  git --git-dir="$at" config core.bare false
  head=$(cd "$1" && safe rev-parse --quiet --verify 'HEAD^{commit}' || true)
  (
    export GIT_DIR="$at" GIT_WORK_TREE="$1" GIT_INDEX_FILE="$at/index"
    cd "$1"
    if [ -n "$head" ]; then git read-tree "$head"; fi
    git -c advice.addEmbeddedRepo=false add -A -- . 2> /dev/null
    if [ -n "$head" ]; then git diff-index --cached --name-only "$head" --; else git ls-files; fi > "$at/changed"
  )
  count=$(wc -l < "$at/changed")
  [ "$count" -eq 0 ] || echo "files $count $1"
}
commits() {
  tips=$(cd "$1" && { safe rev-parse --quiet --verify 'HEAD^{commit}' || true; safe for-each-ref --format='%(objectname)' refs/heads; })
  if [ -n "$tips" ]; then
    count=$(cd "$1" && safe rev-list --count $tips --not --remotes $2)
    [ "$count" -eq 0 ] || echo "commits $count $1"
  fi
  if (cd "$1" && safe rev-parse --quiet --verify refs/stash > /dev/null); then echo "stash 1 $1"; fi
}
trees() {
  (cd "$1" && safe worktree list --porcelain) | sed -n 's/^worktree //p' > "$own/trees"
  while IFS= read -r tree; do
    [ "$tree" = "$1" ] || [ ! -e "$tree/.git" ] || files "$tree"
  done < "$own/trees"
}
[ -n "$saved" ] || files "$clone"
commits "$clone" "$saved"
trees "$clone"
find "$clone" -mindepth 2 -name .git -not -path "$clone/.git/*" -prune > "$own/nested"
while IFS= read -r inner; do
  inner=${inner%/.git}
  (cd "$inner" && safe rev-parse --git-dir > /dev/null 2>&1) || { echo "nested 1 $inner"; continue; }
  files "$inner"
  commits "$inner" ""
done < "$own/nested"
echo end
"""

# $1 the clone, $2 the forge's URL, $3 the branch, $4 the token's user, $5 a new folder, $6 the message
SAVE = r"""set -eu
clone=$1 url=$2 branch=$3 user=$4 own=$5 message=$6
cd /
real=$(git -c core.fsmonitor=false -c core.hooksPath=/dev/null --git-dir="$clone/.git" rev-parse --verify 'HEAD^{commit}')
mkdir -m 700 "$own"
trap 'rm -rf "$own"' EXIT
git init --quiet --bare "$own/repo"
printf '%s\n' "$clone/.git/objects" > "$own/repo/objects/info/alternates"
export GIT_DIR="$own/repo" GIT_WORK_TREE="$clone" GIT_INDEX_FILE="$own/index"
git config core.bare false
cd "$clone"
git read-tree "$real"
git -c advice.addEmbeddedRepo=false add -A -- .
tree=$(git write-tree)
cd /
remote() { git -c "credential.helper=!f() { test \"\$1\" = get || exit 0; echo username=$user; echo \"password=\$ABI_GIT_TOKEN\"; }; f" "$@"; }
new=
if [ "$tree" = "$(git rev-parse "$real^{tree}")" ]; then new=$real
# A save before this one reached the forge, and its answer was lost: the branch has this very work already.
elif remote fetch --quiet --no-tags "$url" "refs/heads/$branch:refs/tip" 2>/dev/null &&
  [ "$tree" = "$(git rev-parse 'refs/tip^{tree}')" ] && git merge-base --is-ancestor "$real" refs/tip; then new=$(git rev-parse refs/tip)
fi
[ -n "$new" ] || new=$(git commit-tree "$tree" -p "$real" -m "$message")
remote push --quiet "$url" "$new:refs/heads/$branch"
printf 'saved %s %s\n' "$new" "$real"
"""

# Freezes each other process of the sandbox (pid 1 is its runtime), until two passes in a row find none that runs. The
# processes that started this script stay: they give its end to the gateway. No process can make itself one of them.
FREEZE = r"""set -u
mine=" 1 " up=$$
while [ "$up" -gt 1 ]; do
  mine="$mine$up "
  IFS= read -r line < "/proc/$up/stat" || exit 5
  rest=${line##*) }; rest=${rest#* }; up=${rest%% *}
done
calm=0 pass=0
while [ $calm -lt 2 ]; do
  pass=$((pass+1)); [ $pass -le 200 ] || exit 4
  moved=0
  for d in /proc/[0-9]*; do
    p=${d#/proc/}
    case $mine in *" $p "*) continue;; esac
    IFS= read -r line < "$d/stat" 2>/dev/null || continue
    rest=${line##*) }; state=${rest%% *}
    case $state in T|t|Z|X) continue;; esac
    if kill -STOP "$p" 2>/dev/null; then moved=1; elif [ -d "$d" ]; then exit 5; fi
  done
  if [ $moved = 0 ]; then calm=$((calm+1)); else calm=0; fi
done
"""
THAW = r"""for d in /proc/[0-9]*; do
  p=${d#/proc/}; [ "$p" = 1 ] || [ "$p" = $$ ] || kill -CONT "$p" 2>/dev/null
done; exit 0"""
# The entries of the home, each ended by a NUL.
ENTRIES = r"""cd "$1" && find . -mindepth 1 -maxdepth 1 -printf '%f\0'"""
PACK = r"""cd "$1" && shift && exec tar --create --gzip --file=- -- "$@" """

NOT_HERE = "this engine runs no sandboxes"
TOO_LARGE = (
    "Its work folder is over {limit} MB, so it does not fit in the files of the task. The sandbox stays: ask for the "
    "files you need."
)
NO_WORK = "Its sandbox has no work folder to save: there is nothing to take over."
NO_SANDBOX = "Its sandbox is gone: there is nothing to take over."
NO_CLONE = "Its sandbox has no clone of the repository any more, so its work can't go on a branch. The sandbox stays."
MOVED_ON = (
    "`{branch}` has commits on the forge that this sandbox does not have, so its work was not put there: nothing of "
    "the branch is replaced. The sandbox stays."
)
NOT_PUSHED = (
    "The forge refused the push of its work to `{branch}`: {why}. The sandbox stays."
)
NO_EMAIL = "A commit in your name needs your email, and your account has none. The sandbox stays, and nothing was taken over."
NO_GIT = "You can't push to {repository}: {why} The sandbox stays, and nothing was taken over."

WORDS = {
    "files": ("{n} file not committed", "{n} files not committed"),
    "commits": ("{n} commit not pushed", "{n} commits not pushed"),
    "stash": ("stashed changes", "stashed changes"),
    "nested": ("a repository that can't be read", "a repository that can't be read"),
}


class EngineRunSandboxes:
    """`sessions`: the `agent_session` service (sync). `environments()`: the `coding_environment` service, in process;
    None where this engine runs no sandboxes. `head(repository, branch)`: the branch's head at the forge, read with
    the work service's own rights. `forge_user(person, repository)`: the person's forge user, with their access
    (`WorkService._ensure_forge_user`; sync); a refusal is a ValueError that says why."""

    def __init__(
        self,
        sessions: Any,
        environments: Callable[[], Any | None],
        head: Callable[[str, str], Awaitable[str | None]],
        forge_user: Callable[[str, str], None],
        ready_seconds: float = READY_SECONDS,
        home: str = HOME,
    ) -> None:
        self._sessions = sessions
        self._environments = environments
        self._head = head
        self._forge_user = forge_user
        self._ready = ready_seconds
        self._home = home

    async def owner(self, session_id: str) -> str:
        return str((await self._session(session_id)).owner)

    async def exists(self, session_id: str) -> bool:
        session = await self._session(session_id)
        environment = session.environment_id
        if not environment:
            return False
        try:
            await self._call(
                session, lambda service: service.get_status(workspace_id=environment)
            )
        except WorkspaceNotFoundError:
            return False
        return True

    async def look(self, session_id: str) -> Look:
        session = await self._session(session_id)
        async with self._awake(session) as awake:
            if not awake:
                return Look()
            if session.repository:
                return await self._look(session, "")
            work = [name for name in await self._home_of(session) if _is_work(name)]
            return Look(("its work folder",) if work else (), clone=False)

    async def strip(self, session_id: str) -> None:
        session = await self._session(session_id)
        if not session.environment_id:
            return
        environment = session.environment_id

        def strip(service: Any) -> bool:
            for grant in service.credential_grants(workspace_id=environment):
                service.revoke_credential(
                    workspace_id=environment, provider=grant.provider
                )
            service.revoke_git_credential(workspace_id=environment)
            return not (
                service.credential_grants(workspace_id=environment)
                or service.git_credential_held(workspace_id=environment)
            )

        try:
            clean = await self._call(session, strip)
        except WorkspaceNotFoundError:
            return  # no sandbox, no keys
        if not clean:
            raise SandboxUnread("it still holds a credential")

    async def save_on_branch(
        self, session_id: str, branch: str, taker: Taker, message: str
    ) -> Taken:
        session = await self._session(session_id)
        repository = session.repository
        if not repository:
            raise TakeOverRefused(NO_CLONE)
        async with self._awake(session) as awake:
            if not awake:
                raise TakeOverRefused(NO_SANDBOX)
            if not (await self._look(session, "")).clone:
                raise TakeOverRefused(NO_CLONE)
            pushed, real = await self._push(session, repository, branch, taker, message)
            try:
                head = await self._head(repository, branch)
            except Exception as error:
                raise SandboxUnread("the forge did not answer") from error
            if head != pushed:
                raise SandboxUnread("the forge does not have the commit")
            rest = await self._look(session, real)
        return Taken(commit=pushed, left=rest.work)

    async def save_as_archive(self, session_id: str, limit: int) -> Taken:
        session = await self._session(session_id)
        async with self._awake(session) as awake:
            if not awake:
                raise TakeOverRefused(NO_SANDBOX)
            names = await self._home_of(session)
            work = [name for name in names if not name.startswith(".")]
            left = tuple(
                f"`{_shown(name)}`"
                for name in names
                if name.startswith(".") and _is_work(name)
            )
            if not work:
                raise TakeOverRefused(NO_WORK)
            code, data, said, cut = await self._run(
                session,
                PACK,
                self._home,
                *(f"./{name}" for name in work),
                timeout=SAVE_SECONDS,
                budget=limit,
            )
            if cut:
                raise TakeOverRefused(TOO_LARGE.format(limit=limit // (1024 * 1024)))
            if code != 0:
                log.warning(
                    "work: the folder of %s was not packed: %s", session.id, said
                )
                raise SandboxUnread("its work folder was not packed")
        return Taken(archive=data, left=left)

    # The push of a save

    async def _push(
        self, session: Any, repository: str, branch: str, taker: Taker, message: str
    ) -> tuple[str, str]:
        """The commit pushed, and the clone's own last commit."""
        if not taker.email:
            raise TakeOverRefused(NO_EMAIL)
        environment = session.environment_id
        lender = CallContext(
            principal=service_account("engine"),
            on_behalf_of=user(taker.person),
            container=session.container,
            trace_id=current_call_context().trace_id,
        )
        try:
            await self._in_thread(lambda: self._forge_user(taker.person, repository))
        except ValueError as refused:
            raise TakeOverRefused(
                NO_GIT.format(repository=repository, why=refused)
            ) from refused
        try:
            code, *_ = await self._run(session, FREEZE)
            if code != 0:
                raise SandboxUnread("its processes did not stop")
            try:
                loan = await self._call(
                    session,
                    lambda service: service.lend_git_credential(
                        workspace_id=environment, repository=repository, lender=lender
                    ),
                )
                code, out, said, _ = await self._run(
                    session,
                    SAVE,
                    self._clone(session),
                    loan.url,
                    branch,
                    loan.username,
                    _new_folder(),
                    message,
                    env={
                        "GIT_AUTHOR_NAME": taker.name,
                        "GIT_AUTHOR_EMAIL": taker.email,
                        "GIT_COMMITTER_NAME": taker.name,
                        "GIT_COMMITTER_EMAIL": taker.email,
                    },
                    timeout=SAVE_SECONDS,
                )
            finally:
                await self._take_back(session)
        finally:
            await self._run_quietly(session, THAW)
        words = out.decode("utf-8", "replace").split()
        if code == 0 and len(words) == 3 and words[0] == "saved":
            return words[1], words[2]
        log.warning("work: the save of %s ended with %s: %s", session.id, code, said)
        if "non-fast-forward" in said or "fetch first" in said:
            raise TakeOverRefused(MOVED_ON.format(branch=branch))
        if "rejected" in said or "403" in said or "denied" in said.lower():
            why = said.strip().splitlines()[-1][:200].rstrip(".")
            raise TakeOverRefused(NOT_PUSHED.format(branch=branch, why=why))
        raise SandboxUnread("the push did not end")

    async def _take_back(self, session: Any) -> None:
        """The admin's credential leaves the sandbox, whatever became of the push: asked a few times, and shielded from
        the end of the call. One that stays makes the save fail; the next check of the people takes it away."""

        async def take_back() -> None:
            for left in reversed(range(REVOKE_TRIES)):
                try:
                    await self._call(
                        session,
                        lambda service: service.revoke_git_credential(
                            workspace_id=session.environment_id
                        ),
                    )
                    return
                except Exception as error:
                    if not left:
                        raise SandboxUnread(
                            "the credential of the push was not taken away"
                        ) from error
                    await asyncio.sleep(1.0)

        await asyncio.shield(asyncio.ensure_future(take_back()))

    # The sandbox

    async def _home_of(self, session: Any) -> list[str]:
        """The names of the files and folders of the home."""
        code, listed, _, cut = await self._run(session, ENTRIES, self._home)
        if code != 0 or cut:
            raise SandboxUnread("its work folder was not listed")
        names = (
            name.decode("utf-8", "surrogateescape") for name in listed.split(b"\0")
        )
        return sorted(filter(None, names))

    async def _look(self, session: Any, saved: str) -> Look:
        clone = self._clone(session)
        code, out, said, cut = await self._run(
            session, LOOK, clone, _new_folder(), saved
        )
        lines = out.decode("utf-8", "replace").splitlines()
        if code != 0 or cut or not lines or lines[-1] != "end":
            log.warning(
                "work: the look into %s ended with %s: %s", session.id, code, said
            )
            raise SandboxUnread("the look into it did not end")
        work = []
        for line in lines[:-1]:
            kind, count, path = line.split(" ", 2)
            if kind == "none":
                return Look(("its work folder",), clone=False)
            one, many = WORDS[kind]
            words = (one if count == "1" else many).format(n=count)
            inner = path.removeprefix(clone).lstrip("/")
            work.append(f"{words} in `{_shown(inner)}`" if inner else words)
        return Look(tuple(work))

    def _clone(self, session: Any) -> str:
        return f"{self._home}/{repository_folder(session.repository)}"

    async def _session(self, session_id: str) -> Any:
        def get() -> Any:
            with as_service_account(WORK_ACCOUNT):
                return self._sessions.get(session_id)

        try:
            session = await self._in_thread(get)
        except Exception as error:
            raise SandboxUnread("its agent session was not read") from error
        if session.machine_id:
            # Its files are on the person's own machine: ABI neither reads nor removes them.
            raise SandboxUnread("it runs on a machine of its person")
        return session

    @asynccontextmanager
    async def _awake(self, session: Any) -> AsyncIterator[bool]:
        """The sandbox runs in this block: whether there is one. One that was stopped is stopped again after."""
        environment = session.environment_id
        if not environment:
            yield False
            return

        def wake(service: Any) -> bool:
            status = service.get_status(workspace_id=environment)
            if status.phase == PHASE_RUNNING and status.agent_ready:
                return False
            if status.phase == PHASE_ERROR:
                service.stop(workspace_id=environment)
            woken = status.phase != PHASE_RUNNING
            if woken:
                service.start(workspace_id=environment)
            service.wait_until_ready(
                workspace_id=environment, timeout_seconds=self._ready
            )
            return woken

        try:
            woken = await self._call(session, wake)
        except WorkspaceNotFoundError:
            yield False
            return
        except SandboxUnread:
            raise
        except Exception as error:
            raise SandboxUnread("it did not start") from error
        try:
            yield True
        finally:
            if woken:
                try:
                    await self._call(
                        session, lambda service: service.stop(workspace_id=environment)
                    )
                except Exception:
                    log.warning(
                        "work: the sandbox %s was not stopped again",
                        environment,
                        exc_info=True,
                    )

    def _engine(self, session: Any) -> CallContext:
        return CallContext(
            principal=service_account("engine"),
            container=session.container,
            trace_id=current_call_context().trace_id,
        )

    async def _in_thread(self, call: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(contextvars.copy_context().run, call)

    async def _call(self, session: Any, call: Callable[[Any], Any]) -> Any:
        """`call` on the `coding_environment` service, as the engine alone. No sandbox is WorkspaceNotFoundError, any
        other failure SandboxUnread."""
        service = self._environments()
        if service is None:
            raise SandboxUnread(NOT_HERE)
        engine = self._engine(session)

        def as_engine() -> Any:
            with use_call_context(engine):
                return call(service)

        try:
            return await self._in_thread(as_engine)
        except WorkspaceNotFoundError:
            raise
        except Exception as error:
            log.warning(
                "work: the sandbox of %s did not answer", session.id, exc_info=True
            )
            raise SandboxUnread(str(error) or type(error).__name__) from error

    async def _run(
        self,
        session: Any,
        script: str,
        *arguments: str,
        env: Mapping[str, str] | None = None,
        timeout: float = COMMAND_SECONDS,
        budget: int = ENOUGH,
    ) -> tuple[int, bytes, str, bool]:
        """The script's exit code, what it wrote (`budget` bytes at most), what it said, and whether more came."""
        service = self._environments()
        if service is None:
            raise SandboxUnread(NOT_HERE)
        argv: Sequence[str] = ["/bin/sh", "-c", script, "abi-work", *arguments]
        out, err = bytearray(), bytearray()
        cut = False
        code: int | None = None
        try:
            async with asyncio.timeout(timeout):
                with use_call_context(self._engine(session)):
                    process = await service.open_process(
                        workspace_id=session.environment_id,
                        argv=argv,
                        env={**ENVIRONMENT, **(env or {})},
                        workdir="/",
                    )
                async with process:
                    await process.close_stdin()
                    while (item := await process.read()) is not None:
                        if item.stream == "stdout":
                            out += item.data[: max(0, budget - len(out) + 1)]
                            if len(out) > budget:
                                cut = True
                                break
                        elif item.stream == "stderr":
                            err += item.data[: max(0, ENOUGH - len(err))]
                        elif item.stream == "exit":
                            code = item.exit_code
        except Exception as error:
            raise SandboxUnread("a command in it did not end") from error
        if code is None and not cut:
            raise SandboxUnread("a command in it was cut short")
        return (
            code if code is not None else -1,
            bytes(out[:budget]),
            err.decode("utf-8", "replace"),
            cut,
        )

    async def _run_quietly(self, session: Any, script: str) -> None:
        try:
            await self._run(session, script)
        except SandboxUnread:
            log.warning("work: the processes of %s stay frozen", session.id)


def _is_work(name: str) -> bool:
    """A name of the home that is not the agent's own."""
    return name not in AGENTS_OWN


def _new_folder() -> str:
    # In the sandbox, not on the host; the script makes it, for itself alone.
    return f"/tmp/abi-work-{secrets.token_hex(8)}"  # nosec B108


def _shown(name: str) -> str:
    """A name of a file in a sandbox, for a sentence: on one line, short, with no backquote."""
    clean = "".join(c if c.isprintable() and c != "`" else "?" for c in name)
    return clean if len(clean) <= 80 else f"{clean[:79]}…"
