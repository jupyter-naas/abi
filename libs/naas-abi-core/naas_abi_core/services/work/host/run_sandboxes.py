"""`RunSandboxes` on the engine's services: the work service looks into the sandbox of a finished run, takes the keys
of a person who left away from it, and saves its work for the admin who takes it over.

**Who.** The session is read as the work service's account. The sandbox is reached as the engine alone, in the
container of the session's start: never on behalf of its person, who may have no right left, and never as the admin,
who has none on a personal sandbox. The checks of the caller come before (`WorkService.take_over`).

**The sandbox is its person's, so nothing in it is trusted.** Each command runs with a clean environment, the image's
own programs, and no git settings of the person: the files are read into a git folder of the script's own, so no hook,
filter, monitor or credential helper of the clone, or of a repository nested in it, runs. Git reads the clone's settings
for its commits and its list of files alone; it then fetches nothing (`ENVIRONMENT`), so a remote that they name starts
no program either.

A push starts with a restart of the sandbox (`CodingEnvironmentService.hold`), which ends every process of its person: a
process that is only stopped can wake by itself. The main process that starts again is ABI's own and reads no file of
the person, and nobody but the engine uses the sandbox until the end. `PREPARE` then reads all that the save takes of the
clone. Only then does the sandbox get a git credential of the admin (`lend_git_credential`), whose value no process
sees, and `SAVE` pushes from a repository of its own: no git command reads the clone's settings while the credential is
there. It is taken away before anything else of the clone is read. A sandbox whose start can run a file of its person (one
made before ABI chose the main process) gets no credential at all (`PushUnsafe`): the commit that the push would make
goes in a file, a git bundle (`save_as_bundle`), with the commits before it but for those that the forge says it has.

**What counts as work**: files of the clone that differ from its last commit or that git does not track, commits of a
branch, of the head of each work tree or of a stash that no remote branch holds, and the same in a repository nested in
the clone. A file that git ignores counts once it was added (`git add -f`). Files that git ignores, tags, files next to
the clone, and what was only staged (its file is gone since, or is another now) do not count. In a sandbox with no
clone, every file of the home counts, but for the agent's own (`AGENTS_OWN`).

A sandbox that is stopped starts for the command, and stops again once nobody uses it: an agent that took it meanwhile
keeps it (`CodingEnvironmentService.borrow`)."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import secrets
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import LIVE_STATES
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    GitTokenStaysError,
    NotAloneError,
    WorkspaceNotFoundError,
    repository_folder,
)
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.work.runs.domain.models import (
    KeysStay,
    Look,
    PushUnsafe,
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
    # A clone's settings can name a program as the way to a remote (`ext::`, an ssh command), and a missing object can
    # make git fetch it: no way is allowed, but the one of the push itself (`SAVE`).
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_ALLOW_PROTOCOL": "none",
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

# What `LOOK` and `PREPARE` begin with.
READ = r"""set -eu
safe() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
head_of() { (cd "$1" && safe rev-parse --quiet --verify 'HEAD^{commit}'); }
paths() { sed -z 's/^[^\t]*\t//' "$1"; }
# The files of the work tree $1 as they are, in the index of a new repository $2; $3 its last commit ("" for none).
index() {
  objects=$(cd "$1" && cd "$(safe rev-parse --git-common-dir)" && pwd)/objects
  (cd "$1" && safe ls-files --stage -z) > "$2.tracked"
  git init --quiet --bare "$2"
  printf '%s\n' "$objects" > "$2/objects/info/alternates"
  git --git-dir="$2" config core.bare false
  (
    export GIT_DIR="$2" GIT_WORK_TREE="$1" GIT_INDEX_FILE="$2/index"
    cd "$1"
    if [ -n "$3" ]; then git read-tree "$3"; fi
    # Git runs `git status` in each submodule of the index, with the settings of that one: they leave the index first.
    # The `add` finds those that are there again, as nested repositories; an empty one is as it was.
    git ls-files --stage -z > "$2.index"
    grep -az '^160000 ' "$2.index" > "$2.modules" || [ $? = 1 ]
    paths "$2.modules" | git update-index -z --force-remove --stdin
    git -c advice.addEmbeddedRepo=false add -A -- .
    xargs -0 -r sh -c 'for m; do
      p=${m#*"$(printf "\t")"}; if [ -d "$p" ] && [ -z "$(ls -A "$p")" ]; then printf "%s\0" "$m"; fi
    done' sh < "$2.modules" > "$2.empty"
    git update-index -z --index-info < "$2.empty"
    # What the clone tracks and git ignores: added with `-f`, and not committed.
    grep -azv '^160000 ' "$2.tracked" > "$2.files" || [ $? = 1 ]
    paths "$2.files" | sort -zu > "$2.theirs"
    git ls-files -z | sort -zu > "$2.ours"
    comm -z -23 "$2.theirs" "$2.ours" | xargs -0 -r sh -c 'for p; do
      if [ -f "$p" ] || [ -L "$p" ]; then printf "%s\0" "$p"; fi
    done' sh > "$2.forced"
    git update-index -z --add --stdin < "$2.forced"
  )
}
"""

# One record for each thing found, `<kind> <count> <path>`, ended by a NUL, as a path can hold any other byte; `end`
# last, so that an answer cut short is never "nothing".
# $1 the clone; $2 a new folder; $3 the commit of the clone that is on the forge already, with its files ("" for none).
LOOK = (
    READ
    + r"""clone=$1 own=$2 saved=$3
found() { printf '%s %s %s\0' "$1" "$2" "$3"; }
[ -e "$clone/.git" ] || { found none 0 .; printf 'end\0'; exit 0; }
mkdir -m 700 "$own"; trap 'rm -rf "$own"' EXIT
n=0
files() {
  n=$((n+1)); at=$own/$n
  head=$(head_of "$1" || true)
  index "$1" "$at" "$head"
  (
    export GIT_DIR="$at" GIT_INDEX_FILE="$at/index"
    if [ -n "$head" ]; then git diff-index --cached --name-only "$head" --; else git ls-files; fi > "$at/changed"
  )
  count=$(wc -l < "$at/changed")
  [ "$count" -eq 0 ] || found files "$count" "$1"
}
commits() {
  # The branches, and the head of each work tree: a tree whose folder is gone still has its head here.
  (cd "$1" && safe worktree list --porcelain) > "$own/heads"
  tips=$(
    head_of "$1" || true
    sed -n 's/^HEAD //p' "$own/heads" | grep -v '^0*$' || true
    cd "$1" && safe for-each-ref --format='%(objectname)' refs/heads
  )
  if [ -n "$tips" ]; then
    count=$(cd "$1" && safe rev-list --count $tips --not --remotes $2)
    [ "$count" -eq 0 ] || found commits "$count" "$1"
  fi
  if (cd "$1" && safe rev-parse --quiet --verify refs/stash > /dev/null); then found stash 1 "$1"; fi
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
  (cd "$inner" && safe rev-parse --git-dir > /dev/null 2>&1) || { found nested 1 "$inner"; continue; }
  files "$inner"
  commits "$inner" ""
done < "$own/nested"
printf 'end\0'
"""
)

# The first step of a save, before the sandbox gets the credential of the push: `ready <last commit> <tree>`.
# $1 the clone, $2 a new folder, which stays for `SAVE`
PREPARE = (
    READ
    + r"""clone=$1 own=$2
real=$(head_of "$clone")
mkdir -m 700 "$own"
index "$clone" "$own/work" "$real"
tree=$(GIT_DIR="$own/work" GIT_INDEX_FILE="$own/work/index" git write-tree)
printf 'ready %s %s\n' "$real" "$tree"
"""
)

# The second one: from a repository of its own, which has the objects of the first, and never the clone's settings.
# $1 the forge's URL, $2 the branch, $3 the token's user, $4 the folder of `PREPARE`, $5 the message, $6 the clone's
# last commit, $7 the tree of its files
SAVE = r"""set -eu
url=$1 branch=$2 user=$3 own=$4 message=$5 real=$6 tree=$7
cd "$own"
git init --quiet --bare "$own/push"
printf '%s\n' "$own/work/objects" > "$own/push/objects/info/alternates"
export GIT_DIR="$own/push"
case $url in *://*) GIT_ALLOW_PROTOCOL=${url%%://*};; *) GIT_ALLOW_PROTOCOL=file;; esac
export GIT_ALLOW_PROTOCOL
remote() { git -c "credential.helper=!f() { test \"\$1\" = get || exit 0; echo username=$user; echo \"password=\$ABI_GIT_TOKEN\"; }; f" "$@"; }
new=
if [ "$tree" = "$(git rev-parse "$real^{tree}")" ]; then new=$real
# A save before this one reached the forge, and its answer was lost: the branch has this very work already.
elif remote fetch --quiet --no-tags "$url" "refs/heads/$branch:refs/tip" 2>/dev/null &&
  [ "$tree" = "$(git rev-parse 'refs/tip^{tree}')" ] && git merge-base --is-ancestor "$real" refs/tip; then new=$(git rev-parse refs/tip)
fi
[ -n "$new" ] || new=$(git commit-tree "$tree" -p "$real" -m "$message")
remote push --quiet "$url" "$new:refs/heads/$branch"
printf 'saved %s\n' "$new"
"""
# Where the clone's last commit left the branches of the forge, as the clone has them: `<branch> <commit>` a line. The
# forge is asked about each. $1 the clone, $2 its last commit; then the branches. The clone's default branch goes too.
BASES = r"""set -eu
cd "$1"; real=$2; shift 2
safe() { git -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
main=$(safe symbolic-ref --quiet refs/remotes/origin/HEAD || true)
for branch in "$@" "${main#refs/remotes/origin/}"; do
  [ -n "$branch" ] || continue
  base=$(safe merge-base "$real" "refs/remotes/origin/$branch" 2>/dev/null) || continue
  printf '%s %s\n' "$branch" "$base"
done
"""
# A git bundle of the commit that a push would make, on its branch, on standard output; exit 4 when the forge has all of
# it. As `SAVE`, from a repository of its own. $1 the folder of `PREPARE`, $2 the branch, $3 the message, $4 the clone's
# last commit, $5 the tree of its files; then the commits that the forge has. The same work gives the same bytes.
BUNDLE = r"""set -eu
own=$1 branch=$2 message=$3 real=$4 tree=$5; shift 5
cd "$own"
git init --quiet --bare "$own/pack"
printf '%s\n' "$own/work/objects" > "$own/pack/objects/info/alternates"
export GIT_DIR="$own/pack"
if [ "$tree" = "$(git rev-parse "$real^{tree}")" ]; then new=$real; else new=$(git commit-tree "$tree" -p "$real" -m "$message"); fi
git update-ref "refs/heads/$branch" "$new"
[ "$(git rev-list --count "$new" --not "$@")" != 0 ] || exit 4
exec git -c pack.threads=1 bundle create --quiet - "refs/heads/$branch" --not "$@"
"""
NOTHING_NEW = 4
CLEAR = r"""rm -rf -- "$1" """

# Whether the sandbox is alone: pid 1 (its runtime), its one main process, and what started this script. Nothing of its
# person is alive after a hold; should something be all the same, no credential comes in. What started the command before
# this one can live a moment longer: it is waited for. A process is this script's own when one of its parents, before
# pid 1, started this script.
ALONE = r"""set -u
parent() { { IFS= read -r line < "/proc/$1/stat"; } 2>/dev/null || return 1; line=${line##*) }; line=${line#* }; up=${line%% *}; }
mine=" " p=$$
while [ "$p" -gt 1 ]; do mine="$mine$p "; parent "$p" || exit 5; p=$up; done
alone() {
  main=
  for d in /proc/[0-9]*; do
    one=${d#/proc/} p=${d#/proc/}
    [ "$one" != 1 ] && parent "$one" || continue
    first=$up
    while [ "$p" -gt 1 ]; do
      case $mine in *" $p "*) continue 2;; esac
      parent "$p" || break
      p=$up
    done
    [ -z "$main" ] && [ "$first" = 1 ] || return 1
    main=$one
  done
}
for try in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do alone && exit 0; sleep "$1"; done
exit 6
"""
# The entries of the home, each ended by a NUL.
ENTRIES = r"""cd "$1" && find . -mindepth 1 -maxdepth 1 -printf '%f\0'"""
PACK = r"""cd "$1" && shift && exec tar --create --gzip --sort=name --file=- -- "$@" """

TOKEN_STAYS = "the git token `{name}` still works at the forge"
NOT_HERE = "this engine runs no sandboxes"
TOO_LARGE = (
    "Its work is over {limit} MB, so it does not fit in the files of the task. The sandbox stays, and nothing is lost: "
    "an operator of the server can copy the files you need."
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
    the work service's own rights; `holds(repository, branch, commit)`: whether that branch has the commit there.
    `forge_user(person, repository)`: the person's forge user, with their access
    (`WorkService._ensure_forge_user`; sync); a refusal is a ValueError that says why."""

    def __init__(
        self,
        sessions: Any,
        environments: Callable[[], Any | None],
        head: Callable[[str, str], Awaitable[str | None]],
        forge_user: Callable[[str, str], None],
        holds: Callable[[str, str, str], Awaitable[bool]],
        ready_seconds: float = READY_SECONDS,
        home: str = HOME,
    ) -> None:
        self._sessions = sessions
        self._environments = environments
        self._head = head
        self._forge_user = forge_user
        self._holds = holds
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

    async def save_as_bundle(
        self,
        session_id: str,
        branch: str,
        bases: Sequence[str],
        taker: Taker,
        message: str,
        when: datetime,
        limit: int,
    ) -> Taken:
        session = await self._session(session_id)
        repository = session.repository
        if not repository:
            raise TakeOverRefused(NO_CLONE)
        async with self._awake(session) as awake:
            if not awake:
                raise TakeOverRefused(NO_SANDBOX)
            own = _new_folder()
            try:
                real, tree = await self._prepare(session, own)
                there = await self._on_the_forge(
                    session, repository, real, dict.fromkeys([branch, *bases])
                )
                date = f"@{int(when.timestamp())} +0000"
                code, data, said, cut = await self._run(
                    session,
                    BUNDLE,
                    own,
                    branch,
                    message,
                    real,
                    tree,
                    *there,
                    env={
                        "GIT_AUTHOR_NAME": taker.name,
                        "GIT_AUTHOR_EMAIL": taker.email,
                        "GIT_AUTHOR_DATE": date,
                        "GIT_COMMITTER_NAME": taker.name,
                        "GIT_COMMITTER_EMAIL": taker.email,
                        "GIT_COMMITTER_DATE": date,
                    },
                    timeout=SAVE_SECONDS,
                    budget=limit,
                )
            finally:
                await self._run_quietly(session, CLEAR, own)
            if cut:
                raise TakeOverRefused(TOO_LARGE.format(limit=limit // (1024 * 1024)))
            if code != NOTHING_NEW and (
                code != 0 or f" refs/heads/{branch}\n\n".encode() not in data
            ):
                log.warning(
                    "work: the clone of %s was not packed (%s): %s",
                    session.id,
                    code,
                    said,
                )
                raise SandboxUnread("its work was not packed")
            rest = await self._look(session, real)
        return Taken(archive=data if code == 0 else None, left=rest.work)

    async def _on_the_forge(
        self, session: Any, repository: str, real: str, branches: Iterable[str]
    ) -> list[str]:
        """The commits before `real` that the forge says it has. The clone only says which to ask for: one that the
        forge does not confirm goes in the bundle."""
        code, out, said, _ = await self._run(
            session, BASES, self._clone(session), real, *branches
        )
        if code != 0:
            log.warning("work: the bases of %s were not read: %s", session.id, said)
            raise SandboxUnread("its work was not read")
        there: dict[str, None] = {}
        for line in dict.fromkeys(out.decode("utf-8", "replace").splitlines()):
            branch, commit = line.split(" ")
            if commit in there:
                continue
            try:
                if await self._holds(repository, branch, commit):
                    there[commit] = None
            except Exception as error:
                raise SandboxUnread("the forge did not answer") from error
        return list(there)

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
        own = _new_folder()
        try:
            await self._call(
                session, lambda service: service.hold(workspace_id=environment)
            )
            real, tree = await self._prepare(session, own)
            code, *_ = await self._run(session, ALONE, "0.5")
            if code != 0:
                raise SandboxUnread("something else runs in it")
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
                    loan.url,
                    branch,
                    loan.username,
                    own,
                    message,
                    real,
                    tree,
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
        except NotAloneError as unsafe:
            raise PushUnsafe(str(unsafe)) from unsafe
        finally:
            await self._run_quietly(session, CLEAR, own)
            await self._release(session)
        words = out.decode("utf-8", "replace").split()
        if code == 0 and len(words) == 2 and words[0] == "saved":
            return words[1], real
        log.warning("work: the save of %s ended with %s: %s", session.id, code, said)
        if "non-fast-forward" in said or "fetch first" in said:
            raise TakeOverRefused(MOVED_ON.format(branch=branch))
        if "rejected" in said or "403" in said or "denied" in said.lower():
            raise TakeOverRefused(NOT_PUSHED.format(branch=branch, why=_reason(said)))
        raise SandboxUnread("the push did not end")

    async def _release(self, session: Any) -> None:
        """The end of the hold, whatever became of the save, and shielded from the end of the call. A sandbox that has
        the credential still stays held (`release`)."""

        async def release() -> None:
            try:
                await self._call(
                    session,
                    lambda service: service.release(
                        workspace_id=session.environment_id
                    ),
                )
            except Exception:
                log.warning(
                    "work: the sandbox of %s stays held", session.id, exc_info=True
                )

        await asyncio.shield(asyncio.ensure_future(release()))

    async def _prepare(self, session: Any, own: str) -> tuple[str, str]:
        """The clone's last commit, and the tree of its files as they are."""
        code, out, said, _ = await self._run(
            session, PREPARE, self._clone(session), own, timeout=SAVE_SECONDS
        )
        words = out.decode("utf-8", "replace").split()
        if code != 0 or len(words) != 3 or words[0] != "ready":
            log.warning(
                "work: the read of %s ended with %s: %s", session.id, code, said
            )
            raise SandboxUnread("its work was not read")
        return words[1], words[2]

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
        records = out.decode("utf-8", "replace").split("\0")
        if code != 0 or cut or records[-2:] != ["end", ""]:
            log.warning(
                "work: the look into %s ended with %s: %s", session.id, code, said
            )
            raise SandboxUnread("the look into it did not end")
        work = []
        for record in records[:-2]:
            try:
                kind, count, path = record.split(" ", 2)
                if kind == "none":
                    return Look(("its work folder",), clone=False)
                one, many = WORDS[kind]
            except (ValueError, KeyError) as error:
                raise SandboxUnread("the look into it has no clear answer") from error
            words = (one if count == "1" else many).format(n=count)
            # In the clone, or (a work tree) at a place of its own.
            inner = "" if path == clone else path.removeprefix(f"{clone}/")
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

        def borrow(service: Any) -> None:
            service.borrow(workspace_id=environment)
            try:
                service.wait_until_ready(
                    workspace_id=environment, timeout_seconds=self._ready
                )
            except BaseException:
                give_back(service)
                raise

        def idle() -> bool:
            """Whether no agent is live in it, as its session says now: when that is not read, it stays up."""
            with as_service_account(WORK_ACCOUNT):
                return self._sessions.get(session.id).state not in LIVE_STATES

        def give_back(service: Any) -> None:
            try:
                service.give_back(workspace_id=environment, idle=idle)
            except Exception:
                log.warning(
                    "work: the sandbox %s was not stopped again",
                    environment,
                    exc_info=True,
                )

        try:
            await self._call(session, borrow)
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
            await self._call(session, give_back)

    def _engine(self, session: Any) -> CallContext:
        return CallContext(
            principal=service_account("engine"),
            container=session.container,
            trace_id=current_call_context().trace_id,
        )

    async def _in_thread(self, call: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(contextvars.copy_context().run, call)

    async def _call(self, session: Any, call: Callable[[Any], Any]) -> Any:
        """`call` on the `coding_environment` service, as the engine alone. No sandbox is WorkspaceNotFoundError, one
        that can't be held NotAloneError, a git token that the forge did not revoke KeysStay, any other failure
        SandboxUnread."""
        service = self._environments()
        if service is None:
            raise SandboxUnread(NOT_HERE)
        engine = self._engine(session)

        def as_engine() -> Any:
            with use_call_context(engine):
                return call(service)

        try:
            return await self._in_thread(as_engine)
        except (WorkspaceNotFoundError, NotAloneError):
            raise
        except Exception as error:
            log.warning(
                "work: the sandbox of %s did not answer", session.id, exc_info=True
            )
            if isinstance(error, GitTokenStaysError):
                raise KeysStay(TOKEN_STAYS.format(name=error.name)) from error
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

    async def _run_quietly(self, session: Any, script: str, *arguments: str) -> None:
        try:
            await self._run(session, script, *arguments)
        except SandboxUnread:
            log.warning("work: after the save of %s, its copy stays", session.id)


def _is_work(name: str) -> bool:
    """A name of the home that is not the agent's own."""
    return name not in AGENTS_OWN


def _new_folder() -> str:
    # In the sandbox, not on the host; the script makes it, for itself alone.
    return f"/tmp/abi-work-{secrets.token_hex(8)}"  # nosec B108


def _reason(said: str) -> str:
    """Why the forge refused a push, in its own words: what it wrote (`remote: …`), and what git says of the branch
    (`! [remote rejected] … (reason)`)."""
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    why = [
        words
        for line in lines
        if line.startswith("remote:") and (words := line[len("remote:") :].strip())
    ]
    for line in lines:
        if "rejected]" in line and line.endswith(")") and "(" in line:
            why.append(line[line.rindex("(") + 1 : -1])
    text = "; ".join(words.rstrip(".") for words in why) or (
        lines[-1] if lines else "no reason"
    )
    clean = "".join(c if c.isprintable() else "?" for c in text).rstrip(".")
    return clean if len(clean) <= 400 else f"{clean[:399]}…"


def _shown(name: str) -> str:
    """A name of a file in a sandbox, for a sentence: on one line, short, with no backquote."""
    clean = "".join(c if c.isprintable() and c != "`" else "?" for c in name)
    return clean if len(clean) <= 80 else f"{clean[:79]}…"
