"""The forge follows IAM when a right ends: access and git tokens on the default forge.

``repo_access.py`` gives a person's forge user what IAM lets the person have, at each
clone. This module takes back what IAM no longer lets them have:

* a person with no right to a repository loses the access to it; one who may only read
  is made a reader. It does not matter who gave the access: also one that an administrator
  gave by hand on the forge, directly or through a team;
* a person with no right to any repository loses their git tokens too;
* a git token of ABI (``GIT_TOKEN_PREFIX``) that nothing uses is revoked, once it was
  seen unused for ``grace_seconds``.

Whom it concerns: the forge users that are ABI's (``list_forge_users``). An account that
someone made on the forge, an administrator, and a token without the prefix are never
touched. An account that has no binding to a principal is the principal's whose id is its
name; else it predates the binding, and is the person's whose email
in IAM is the account's; with no such person, nobody has a right through it.

IAM is asked for the person, never for a service account. Everything here only takes
away: what IAM gives is given at the next clone.

**A read error decides nothing.** A read of IAM or of the forge that fails skips what it
was about, and the next pass asks again (``Report.failures``). A ``GitTokenUses`` that
does not answer, or is not ready, stops every decision that depends on it. The right that a
group of the identity provider gives travels in the person's token, which nothing here has:
a person who would have the right through such a group keeps what the forge gives
(``Report.undecided``).

``ForgeAccessHost`` runs it in the engine that serves: after each IAM change (``check``),
and at regular times (``sweep``).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final, Literal, Protocol

from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.services.source_control.names import full_repo_id
from naas_abi_core.services.source_control.repo_access import Access, access_to_all
from naas_abi_core.services.source_control.SourceControlPorts import (
    ACCESS_LEVELS,
    Collaborator,
    ForgeUser,
    ISourceControlAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

NO_RIGHT = "no_right"  # IAM lets the person do nothing with the repository
READ_ONLY = "read_only"  # IAM lets the person read only
SUSPENDED = "suspended"
REMOVED = "removed"
UNUSED = "unused"  # no sandbox and no person uses the token

LOWER: Final = "lower_access"
REMOVE: Final = "remove_access"
REVOKE: Final = "revoke_token"
ChangeKind = Literal["lower_access", "remove_access", "revoke_token"]

# The account that removes and revokes: the one that grants (``repo_access``).
ACTOR = "api"


class GitTokenUses(Protocol):
    """Who else uses ABI's git tokens: a host (Nexus) registers one."""

    def ready(self) -> bool:
        """Whether IAM's rights are whole. False while a migration of them waits:
        nothing at all is decided then. Raises when it cannot say."""
        ...

    def held_git_tokens(self) -> Iterable[str]:
        """The names of the tokens in use. Raises when it cannot say."""
        ...


@dataclass(frozen=True)
class Change:
    """One thing that is taken away, or that a dry run would take away."""

    kind: ChangeKind
    username: str
    person: str  # the principal's id; empty: IAM knows nobody for the account
    reason: str
    repo_id: str = ""
    before: str = ""  # the access that the forge gave
    after: str = ""  # the access that is left
    token_name: str = ""


@dataclass
class Report:
    """What one pass did (or, in a dry run, would do)."""

    dry_run: bool = False
    changes: list[Change] = field(default_factory=list)
    # What could not be read or done: nothing was decided about it.
    failures: list[str] = field(default_factory=list)
    # ``username on repo``: the right may come from a group of the identity provider.
    undecided: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.failures

    def counts(self) -> dict[str, int]:
        found = {REMOVE: 0, LOWER: 0, REVOKE: 0}
        for change in self.changes:
            found[change.kind] += 1
        return found


@dataclass(frozen=True)
class _Rights:
    """What IAM lets the person of a forge user do, on every repository."""

    user: ForgeUser
    person: str
    ended: str  # SUSPENDED or REMOVED, else empty
    access: Mapping[str, Access]  # repository id -> access; without none
    # The most that groups of the identity provider could add.
    possible: Mapping[str, Access]

    def reason(self, access: Access | None) -> str:
        return self.ended or (NO_RIGHT if access is None else READ_ONLY)

    @property
    def none_left(self) -> bool:
        return not self.access and not self.possible


def _rank(access: str | None) -> int:
    return ACCESS_LEVELS.index(access) + 1 if access else 0


class _IamChanged(Exception):
    """IAM says something else than when the change was decided: nothing is taken."""


class ForgeAccess:
    """Compares the default forge with IAM, and takes away what IAM does not give.

    One pass at a time (a lock). The state in memory only saves work: after a restart
    the first sweep reads everything again.
    """

    def __init__(
        self,
        source_control: SourceControlService,
        iam: Any,
        *,
        grace_seconds: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._service = source_control
        self._iam = iam
        self._grace = grace_seconds
        self._clock = clock
        self._uses: dict[str, GitTokenUses] = {}
        self._lock = threading.Lock()
        # What the last pass left on the forge: username -> repository -> access.
        self._settled: dict[str, dict[str, str]] = {}
        # The users without any right whose tokens are revoked.
        self._ended: set[str] = set()
        # Unused tokens: name -> when a sweep first saw it unused.
        self._unused_since: dict[str, float] = {}
        # Removals that raised: (username, repository) -> what was to be done. The
        # forge may have made one all the same: the next pass sees it, and records it.
        self._unsure: dict[tuple[str, str], Change] = {}
        self.stopped = threading.Event()

    @property
    def adapter(self) -> ISourceControlAdapter:
        return self._service.adapter

    def add_uses(self, name: str, uses: GitTokenUses) -> None:
        """Register who else uses git tokens; the same name replaces it."""
        self._uses[name] = uses

    # -- passes ----------------------------------------------------------------------

    def check(self) -> Report:
        """After an IAM change: only what IAM gives less of than the last pass left."""
        with self._lock:
            return self._pass(Report(), full=False, tokens=False)

    def sweep(self, *, tokens: bool = True, dry_run: bool = False) -> Report:
        """Every forge user on every repository, and with ``tokens`` every git token of
        ABI. ``dry_run`` changes nothing, and names each unused token at once, without
        the grace time."""
        with self._lock:
            return self._pass(Report(dry_run=dry_run), full=True, tokens=tokens)

    def _pass(self, report: Report, *, full: bool, tokens: bool) -> Report:
        try:
            if not all(uses.ready() for uses in self._uses.values()):
                report.failures.append("the rights in IAM are not ready")
                return report
            # Fresh, and an error when IAM's store does not answer.
            self._iam.authorization_revision()
            groups = self._mapped_groups()
            users = self.adapter.list_forge_users()
            repos = self._repositories()
        except NotImplementedError:
            raise
        except Exception as exc:  # noqa: BLE001 - nothing is decided
            report.failures.append(f"nothing was read ({type(exc).__name__})")
            return report
        rights = self._rights_of(users, repos, groups, report)
        lowered = {
            repo
            for repo in repos
            if full or any(self._reduced(r, repo) for r in rights)
        }
        if not report.dry_run:
            for person in rights:
                self._raise(person)
        self._end_access(rights, [r for r in repos if r in lowered], groups, report)
        self._end_tokens(rights, groups, report, every=tokens)
        if not report.dry_run:
            known = {user.username for user in users}
            self._settled = {n: a for n, a in self._settled.items() if n in known}
            self._ended &= known
            self._unsure = {
                (name, repo): change
                for (name, repo), change in self._unsure.items()
                if change.username in known and repo in repos
            }
        return report

    def _repositories(self) -> list[str]:
        return [full_repo_id(repo) for repo in self.adapter.list_repos()]

    # -- what IAM says -----------------------------------------------------------------

    def _rights_of(
        self,
        users: list[ForgeUser],
        repos: list[str],
        groups: frozenset[str],
        report: Report,
    ) -> list[_Rights]:
        found = []
        for user in users:
            try:
                found.append(self._rights(user, repos, groups))
            except Exception as exc:  # noqa: BLE001 - this person stays as is
                report.failures.append(
                    f"the rights of {user.username} were not read ({type(exc).__name__})"
                )
        return found

    def _mapped_groups(self) -> frozenset[str]:
        with as_service_account("engine"):
            return frozenset(
                mapping.group_id
                for mapping in self._iam.store.list_idp_group_mappings()
            )

    def _rights(
        self, user: ForgeUser, repos: list[str], groups: frozenset[str]
    ) -> _Rights:
        records = self._records(user)
        active = [r for r in records if r.status == "active"]
        person = (active or records or [None])[0]
        name = self._iam.user_name(person) if person is not None else user.external_id
        if not active:
            ended = ""
            if records:
                suspended = any(r.status == "suspended" for r in records)
                ended = SUSPENDED if suspended else REMOVED
            return _Rights(user, name, ended, {}, {})
        access: dict[str, Access] = {}
        possible: dict[str, Access] = {}
        for record in active:
            self._merge(access, self._access(record, repos, frozenset()))
            if groups and record.kind == "user":
                self._merge(possible, self._access(record, repos, groups))
        more = {
            repo: value
            for repo, value in possible.items()
            if _rank(value) > _rank(access.get(repo))
        }
        return _Rights(user, name, "", access, more)

    def _records(self, user: ForgeUser) -> list[Any]:
        """The principals whose forge user it is: the one it is bound to. For an account
        without a binding the one with its name as id (a bound account with that name
        looks the same on the forge), and only then each user of IAM with its email: the
        email can be what a module said."""
        bound = user.external_id or user.username
        for kind in ("user", "service_account"):
            record = self._iam.resolve_principal(
                Principal(
                    id=bound,
                    kind=kind,  # type: ignore[arg-type]
                    name=bound if kind == "service_account" else None,
                )
            )
            if record is not None:
                return [record]
        if user.external_id:
            return []
        email = user.email.strip().lower()
        if not email:
            return []
        found: list[Any] = []
        after: str | None = None
        while True:
            page = self._iam.store.list_principals(
                "user", limit=500, after=after, text=email
            )
            found += [r for r in page.items if (r.email or "").strip().lower() == email]
            after = page.next_after
            if not after:
                return found

    def _access(
        self, record: Any, repos: list[str], groups: frozenset[str]
    ) -> dict[str, Access]:
        principal = Principal(
            id=self._iam.user_name(record),
            kind=record.kind,
            name=record.name if record.kind == "service_account" else None,
            groups=groups,
        )
        with use_call_context(CallContext(principal=principal)):
            return access_to_all(self._iam, repos)

    @staticmethod
    def _merge(into: dict[str, Access], more: Mapping[str, Access]) -> None:
        for repo, access in more.items():
            if _rank(access) > _rank(into.get(repo)):
                into[repo] = access

    # -- access --------------------------------------------------------------------------

    def _end_access(
        self,
        rights: list[_Rights],
        repos: list[str],
        groups: frozenset[str],
        report: Report,
    ) -> None:
        by_name = {r.user.username.lower(): r for r in rights}
        for repo in repos:
            if self.stopped.is_set():
                return
            try:
                collaborators = self.adapter.list_collaborators(repo_id=repo)
            except Exception as exc:  # noqa: BLE001 - this repository stays as is
                report.failures.append(
                    f"the collaborators of {repo} were not read ({type(exc).__name__})"
                )
                continue
            held = {c.username.lower(): c for c in collaborators}
            for name, person in by_name.items():
                collaborator = held.get(name)
                self._confirm(person, repo, collaborator, report)
                if collaborator is None:
                    self._settle(person, repo, None, report)
                    continue
                self._reduce(person, repo, collaborator, groups, report)

    def _reduced(self, rights: _Rights, repo: str) -> bool:
        """Whether IAM gives less on ``repo`` than the last pass left there. A user or a
        pass that is not known yet: it may."""
        settled = self._settled.get(rights.user.username)
        if settled is None or (rights.user.username.lower(), repo) in self._unsure:
            return True
        return _rank(settled.get(repo)) > _rank(rights.access.get(repo))

    def _raise(self, rights: _Rights) -> None:
        """What IAM gives now, a clone can put on the forge at any time."""
        settled = self._settled.get(rights.user.username)
        if settled is not None:
            for repo, access in rights.access.items():
                settled[repo] = max(settled.get(repo, access), access, key=_rank)

    def _settle(
        self, rights: _Rights, repo: str, access: str | None, report: Report
    ) -> None:
        """The forge gives ``access`` now, or what IAM gives after the next clone:
        the higher of the two is kept."""
        if report.dry_run:
            return
        most = max(access, rights.access.get(repo), key=_rank)
        settled = self._settled.setdefault(rights.user.username, {})
        if most:
            settled[repo] = most
        else:
            settled.pop(repo, None)

    def _reduce(
        self,
        rights: _Rights,
        repo: str,
        held: Collaborator,
        groups: frozenset[str],
        report: Report,
    ) -> None:
        access = rights.access.get(repo)
        if _rank(held.permission) <= _rank(access):
            self._settle(rights, repo, held.permission, report)
            return
        if _rank(rights.possible.get(repo)) > _rank(access):
            report.undecided.append(f"{rights.user.username} on {repo}")
            self._settle(rights, repo, held.permission, report)
            return
        change = Change(
            kind=REMOVE if access is None else LOWER,
            username=held.username,
            person=rights.person,
            reason=rights.reason(access),
            repo_id=repo,
            before=held.permission,
            after=access or "",
        )

        def still() -> bool:
            now = self._rights(rights.user, [repo], groups)
            return now.access.get(repo) == access and not now.possible

        if not self._do(
            change,
            report,
            still,
            lambda: self._apply(rights, held, change, groups, report),
        ):
            self._settle(rights, repo, held.permission, report)
            return
        self._settle(rights, repo, access, report)

    def _apply(
        self,
        rights: _Rights,
        held: Collaborator,
        change: Change,
        groups: frozenset[str],
        report: Report,
    ) -> bool:
        """Make ``change``. A team that gives the access can open other repositories
        too. First the person becomes a collaborator of those that IAM gives them, or
        may give them, so that no clone of theirs stops. A right that IAM only may give
        keeps what the person can do on the code now, never more. The others end with
        this one, each recorded."""
        ends: list[Change] = []
        others = self._opened_too(held, change.repo_id) if held.teams else []
        if held.teams:
            # As IAM says now: to read an organization can take long, and the right to
            # this repository can be back.
            asked = [change.repo_id, *(other.repo_id for other, _code in others)]
            rights = self._rights(rights.user, asked, groups)
            if (
                rights.access.get(change.repo_id) != (change.after or None)
                or change.repo_id in rights.possible
            ):
                raise _IamChanged
        for other, code in others:
            repo, access = other.repo_id, rights.access.get(other.repo_id)
            after = max(
                min(access, other.before, key=_rank),
                min(rights.possible.get(repo), code, key=_rank),
                key=_rank,
            )
            if after:
                self._service.keep_access(
                    repo_id=repo, username=held.username, permission=after
                )
            if _rank(after) < _rank(other.before):
                ends.append(
                    replace(
                        other,
                        kind=LOWER if after else REMOVE,
                        person=rights.person,
                        reason=rights.reason(access),
                        after=after or "",
                    )
                )
        ends.append(change)
        name = held.username.lower()
        self._unsure.update({(name, end.repo_id): end for end in ends})
        for end in ends:
            self._service.reduce_access(
                repo_id=end.repo_id,
                username=end.username,
                permission=end.after or None,
                person=end.person,
                reason=end.reason,
                leave_teams=bool(held.teams),
            )
            del self._unsure[(name, end.repo_id)]
            if end is not change:
                self._made(end, report)
        return True

    def _opened_too(self, held: Collaborator, repo_id: str) -> list[tuple[Change, str]]:
        """The other repositories that the teams of ``held`` open, with the access that
        the user has there now, and what they may do on the code: also those of a team that the user leaves because of
        another one of them. A team is of one organization: the same owner."""
        owner = repo_id.rpartition("/")[0].lower()
        opened: list[tuple[str, Collaborator]] = []
        for repo in self._repositories():
            if repo != repo_id and repo.rpartition("/")[0].lower() == owner:
                for other in self.adapter.list_collaborators(repo_id=repo):
                    if other.username.lower() == held.username.lower() and other.teams:
                        opened.append((repo, other))
        return [
            (
                Change(LOWER, held.username, "", "", repo, before=other.permission),
                other.code,
            )
            for repo, other in opened
        ]

    def _confirm(
        self, rights: _Rights, repo: str, held: Collaborator | None, report: Report
    ) -> None:
        """Record a removal that raised, when the forge shows that it was made."""
        if report.dry_run:
            return
        change = self._unsure.get((rights.user.username.lower(), repo))
        if change is None:
            return
        now = _rank(held.permission if held is not None else None)
        if now <= _rank(change.after or None):
            try:
                with as_service_account(ACTOR):
                    self._service.record_reduced_access(
                        repo_id=repo,
                        username=change.username,
                        permission=change.after or None,
                        person=change.person,
                        reason=change.reason,
                    )
            except Exception as exc:  # noqa: BLE001 - the next pass tries again
                report.failures.append(
                    f"the end of the access to {repo} was not recorded "
                    f"({type(exc).__name__})"
                )
                return
            self._made(change, report)
        del self._unsure[(rights.user.username.lower(), repo)]

    # -- tokens --------------------------------------------------------------------------

    def _end_tokens(
        self,
        rights: list[_Rights],
        groups: frozenset[str],
        report: Report,
        *,
        every: bool,
    ) -> None:
        in_use: set[str] | None = None
        if every:
            try:
                if not self._uses:
                    raise LookupError("nobody said which tokens are in use")
                in_use = {
                    name
                    for uses in self._uses.values()
                    for name in uses.held_git_tokens()
                }
            except Exception as exc:  # noqa: BLE001 - no token is called unused
                report.failures.append(
                    f"the tokens in use were not read ({type(exc).__name__})"
                )
            if not report.dry_run:
                self._ended.clear()
        seen: set[str] = set()
        whole = in_use is not None
        for person in rights:
            if self.stopped.is_set():
                return
            username = person.user.username
            if not person.none_left:
                self._ended.discard(username)
            ended = person.none_left and (report.dry_run or username not in self._ended)
            if not ended and in_use is None:
                continue
            try:
                names = self.adapter.list_git_tokens(
                    user_id=username, external_id=person.user.external_id or None
                )
            except Exception as exc:  # noqa: BLE001 - this person's tokens stay
                whole = False
                report.failures.append(
                    f"the tokens of {username} were not read ({type(exc).__name__})"
                )
                continue
            done = True
            for name in names:
                if ended:
                    reason = person.reason(None)
                elif in_use is not None and name not in in_use:
                    seen.add(name)
                    if not self._unused_long_enough(name, report):
                        continue
                    reason = UNUSED
                else:
                    continue
                done &= self._revoke(person, name, reason, groups, report)
            if ended and done and not report.dry_run:
                self._ended.add(username)
        if whole and not report.dry_run:
            # A token that is in use now, or gone, starts again if it is unused later.
            self._unused_since = {
                name: at for name, at in self._unused_since.items() if name in seen
            }

    def _unused_long_enough(self, name: str, report: Report) -> bool:
        """A sandbox that starts holds its token a moment before anything says so: a
        token is revoked only when it was unused ``grace_seconds`` ago already."""
        if report.dry_run:
            return True
        now = self._clock()
        return now - self._unused_since.setdefault(name, now) >= self._grace

    def _revoke(
        self,
        rights: _Rights,
        name: str,
        reason: str,
        groups: frozenset[str],
        report: Report,
    ) -> bool:
        lost = {
            c.repo_id
            for c in report.changes
            if c.kind == REMOVE and c.username.lower() == rights.user.username.lower()
        }
        change = Change(
            kind=REVOKE,
            username=rights.user.username,
            person=rights.person,
            reason=reason,
            repo_id=lost.pop() if reason != UNUSED and len(lost) == 1 else "",
            token_name=name,
        )

        def still() -> bool:
            if reason == UNUSED:
                return True
            return self._rights(rights.user, self._repositories(), groups).none_left

        return self._do(
            change,
            report,
            still,
            lambda: self._service.end_git_token(
                user=rights.user,
                person=rights.person,
                name=name,
                reason=reason,
                repo_id=change.repo_id,
            ),
        )

    # -- doing it ------------------------------------------------------------------------

    def _do(
        self,
        change: Change,
        report: Report,
        still: Callable[[], bool],
        act: Callable[[], bool],
    ) -> bool:
        """Make ``change``, unless IAM says something else now than when the pass asked
        it (``still``): the person may have the right again. True when it is done, or
        the token was gone already."""
        if report.dry_run:
            report.changes.append(change)
            return True
        what = f"{change.username} on {change.repo_id or 'the forge'}"
        if self.stopped.is_set():
            return False
        try:
            self._iam.authorization_revision()
            if not still():
                report.failures.append(f"IAM changed before {what} was decided")
                return False
            with as_service_account(ACTOR):
                made = act()
        except _IamChanged:
            report.failures.append(f"IAM changed before {what} was decided")
            return False
        except Exception as exc:  # noqa: BLE001 - the next pass tries again
            report.failures.append(
                f"{change.kind} of {what} failed ({type(exc).__name__})"
            )
            return False
        if made:
            self._made(change, report)
        return True

    @staticmethod
    def _made(change: Change, report: Report) -> None:
        report.changes.append(change)
        detail = change.token_name or f"{change.before} -> {change.after or 'none'}"
        logger.info(
            f"Forge access: {change.kind} of {change.username} on "
            f"{change.repo_id or 'the forge'} for {change.person or 'nobody'}: "
            f"{detail} ({change.reason})"
        )
