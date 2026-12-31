"""The service accounts of the work service's agents: one for each coordinator, each
thread's agent and each Master, acting on behalf of its person.

| Form | Example |
|---|---|
| ``coordinator/<organisation>/<person>/<key>`` | ``coordinator/org-1/usr_01j.../project:3`` |
| ``thread/<organisation>/<person>/<key>`` | ``thread/org-1/usr_01j.../org-1:7`` |
| ``master/<organisation>/<person>`` | ``master/org-1/usr_01j...`` |

``<person>`` is the account's owner: the person it acts for. ``<key>`` names the
coordinator (``project:3``, ``workspace:w1``, ``organisation:o1``) or the thread in
its organisation. Each segment is one token: letters, digits and ``.``, ``_``,
``:``, ``@``, ``+`` and ``-``, 128 characters at most, starting with a letter, a
digit or ``_``; a person holds no ``:``.

Only the work service's account (``work``) creates, suspends, resumes and deletes
an account of these forms, and IAM writes its one managed policy (``agent.<account
id>``) from its form and its **reach** (the containers it acts in). The account's
name, on ``abi:iam:agent_account/<form>/<organisation>/<person>[/<key>]``, is sealed
to ``work`` (``SEALS``): no other principal, the platform admin included, makes or
changes one. The account never holds a key and never connects: it acts only through
a delegation the engine mints in process for its person (``abi:delegated:agent``, the
account as the actor). See ``AGENTS.md``, "Service accounts".
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from naas_abi_core.services.iam.catalog import CatalogRegistry
from naas_abi_core.services.iam.IAMPorts import Policy, Seal
from naas_abi_core.services.iam.names import (
    container_name,
    encode_segment,
    parse_container,
    resource_name,
    within,
)
from naas_abi_core.services.iam.policy import PolicyDocument, Statement

AgentForm = Literal["coordinator", "thread", "master"]
FORMS: tuple[AgentForm, ...] = ("coordinator", "thread", "master")
# The account that alone makes and changes these accounts: ``roles.WORK_ACCOUNT``.
OWNER = "work"
RESOURCE_TYPE = "agent_account"
POLICY_PREFIX = "agent."
# The most containers one account reaches: a thread follows the projects of its tasks.
MAX_REACH = 64

_SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._:@+-]{0,127}")

# What a coordinator or a thread does in its reach (the brief's operations): list and
# read the tasks, add a note, move, create, link, start and stop runs.
WORK_ACTIONS = (
    "work:ListProjects",
    "work:GetProject",
    "work:ListTasks",
    "work:GetTask",
    "work:AddNote",
    "work:MoveTask",
    "work:CreateTask",
    "work:LinkTasks",
    "work:StartRun",
    "work:StopRun",
)
# What it does is in its person's log: `ActivityLogService.record` writes under the person, and asks for both.
LOG_ACTIONS = ("activity_log:Record",)
# The coordinators and the Master of its person, which it reads and talks to.
CHAIN_ACTIONS = ("work:GetCoordinator", "work:TalkToCoordinator")
# Its own agent sessions and its person's run sessions in its reach.
SESSION_ACTIONS = (
    "agent_session:GetSession",
    "agent_session:ReadEvents",
    "agent_session:Prompt",
    "agent_session:Answer",
    "agent_session:Cancel",
    "agent_session:Resume",
    "agent_session:StartSession",
    "agent_session:CloseSession",
)
# The profiles its own session starts with.
PROFILE_ACTIONS = (
    "agent_session:ListProfiles",
    "agent_session:GetProfile",
    "agent_session:UseProfile",
)
# Never, whatever its person holds: an approval, IAM, a secret.
NEVER_ACTIONS = (
    "work:ApproveStage",
    "work:ApproveRequest",
    "work:LandTask",
    "work:TakeOverWork",
    "work:ConfigureCoordinator",
    "agent_session:ApproveAccess",
    "iam:*",
    "secret:*",
)
# The catalogs whose reads a Master never gets: IAM and the secrets.
_NOT_READ = frozenset({"iam", "secret"})


@dataclass(frozen=True)
class AgentAccount:
    """What an account's name says: its form, its organisation, its person and its
    key (None for a Master)."""

    form: AgentForm
    organisation: str
    person: str
    key: str | None = None

    @property
    def name(self) -> str:
        parts = [self.form, self.organisation, self.person]
        if self.key is not None:
            parts.append(self.key)
        return "/".join(parts)

    @property
    def organisation_container(self) -> str:
        """The organisation's container name, where every reach of the account lies."""
        return container_name("nexus", "organization", self.organisation)

    @property
    def resource(self) -> str:
        """The sealed name IAM decides its lifecycle on."""
        return account_resource(self.name)


def _check_segment(value: object, what: str, *, colon: bool = True) -> str:
    if (
        not isinstance(value, str)
        or not _SEGMENT.fullmatch(value)
        or (not colon and ":" in value)
    ):
        raise ValueError(
            f"An agent account's {what} is letters, digits and . _ : @ + - "
            "(128 at most, no : in a person)"
        )
    return value


def coordinator_account_name(organisation: str, person: str, key: str) -> str:
    """The account of the coordinator ``key`` of ``person`` in ``organisation``."""
    return _account("coordinator", organisation, person, key).name


def thread_account_name(organisation: str, person: str, key: str) -> str:
    """The account of the thread ``key`` of ``person`` in ``organisation``."""
    return _account("thread", organisation, person, key).name


def master_account_name(organisation: str, person: str) -> str:
    """The account of ``person``'s Master in ``organisation``."""
    return _account("master", organisation, person, None).name


def _account(
    form: AgentForm, organisation: str, person: str, key: str | None
) -> AgentAccount:
    _check_segment(organisation, "organisation")
    _check_segment(person, "person", colon=False)
    if form == "master":
        if key is not None:
            raise ValueError("A Master's account has no key")
    else:
        _check_segment(key, "key")
    return AgentAccount(form, organisation, person, key)


def parse_account(name: str | None) -> AgentAccount | None:
    """The account a name is of one of these forms, else None."""
    if not isinstance(name, str):
        return None
    parts = name.split("/")
    form = parts[0]
    if form not in FORMS:
        return None
    size = 3 if form == "master" else 4
    if len(parts) != size:
        return None
    try:
        return _account(
            form,  # type: ignore[arg-type]
            parts[1],
            parts[2],
            parts[3] if size == 4 else None,
        )
    except ValueError:
        return None


def is_agent_account(name: str | None) -> bool:
    """Whether ``name`` has the form of an agent's account."""
    return parse_account(name) is not None


def looks_like_agent_account(name: str | None) -> bool:
    """Whether ``name`` starts like an agent's account (a valid one or not): no other
    path makes an account of these forms."""
    return isinstance(name, str) and name.split("/", 1)[0] in FORMS and "/" in name


def principal_name(principal: Any, iam: Any) -> str | None:
    """A call principal's name: its own, else the name of IAM's record of it (a principal named by its id only, as an
    engine token names it). None when neither gives one: a remote IAM gives no record, and a delegation for an agent's
    account always carries its name (``abi_name``)."""
    name = principal.name
    resolve = getattr(iam, "resolve_principal", None)
    if name is None and resolve is not None:
        record = resolve(principal)
        name = record.name if record is not None else None
    return name


def account_resource(name: str) -> str:
    """``abi:iam:agent_account/<form>/<organisation>/<person>[/<key>]``."""
    return resource_name("iam", RESOURCE_TYPE, name.split("/"), kind="path")


def policy_id(account_id: str) -> str:
    """The id of an account's managed policy."""
    return f"{POLICY_PREFIX}{account_id}"


def is_agent_policy(policy_id_: str) -> bool:
    return policy_id_.startswith(POLICY_PREFIX)


SEALS: tuple[Seal, ...] = (Seal(f"abi:iam:{RESOURCE_TYPE}/*", OWNER),)


def check_reach(account: AgentAccount, reach: Sequence[str]) -> tuple[str, ...]:
    """The containers an account acts in, checked against its name: one to
    ``MAX_REACH`` container names, each its organisation or within it. A Master's is
    its organisation alone; a thread's are projects. Raises ValueError (a
    string: TypeError)."""
    if isinstance(reach, str):
        raise TypeError("reach is a list of container names")
    names = tuple(dict.fromkeys(reach))
    if not names or len(names) > MAX_REACH:
        raise ValueError(f"An agent account reaches 1 to {MAX_REACH} containers")
    top = account.organisation_container
    for name in names:
        try:
            steps = parse_container(name)
        except ValueError as exc:
            raise ValueError(f"reach: {exc}") from None
        if not within(name, top):
            raise ValueError(
                f"reach: {name} is not in the organisation of {account.name}"
            )
        last = (steps[-1].service, steps[-1].type) if steps else None
        if account.form == "master" and name != top:
            raise ValueError("A Master's account reaches its organisation only")
        if account.form == "thread" and last != ("work", "project"):
            raise ValueError("A thread's account reaches projects only")
    return names


def _mine(reach: Iterable[str], rest: str) -> tuple[str, ...]:
    """``rest`` in each container of ``reach`` and in anything below it."""
    found: list[str] = []
    for name in reach:
        found.extend((f"{name}/{rest}", f"{name}/*/{rest}"))
    return tuple(found)


def _reads(registry: CatalogRegistry) -> tuple[str, ...]:
    """Every ``list`` and ``read`` action of the registered catalogs, but IAM's and
    the secrets'."""
    actions: list[str] = []
    for catalog in registry.all():
        if catalog.service in _NOT_READ:
            continue
        actions.extend(
            catalog.qualified(action.name)
            for action in catalog.actions
            if action.level in ("list", "read")
        )
    return tuple(sorted(set(actions)))


def policy(
    account: AgentAccount,
    account_id: str,
    reach: Sequence[str],
    registry: CatalogRegistry | None = None,
) -> Policy:
    """The managed policy of an account: what it does for its person, in its reach
    alone. The person's own rights decide each call too (the account is not first
    party).

    * A coordinator or a thread: the work actions of the brief on the projects and
      tasks of its reach; its person's coordinators there (read, talk); its person's
      agent sessions there (its own, and its person's run sessions: read, prompt,
      answer, cancel, resume, start, close) and the profiles a session starts with.
    * A Master: every ``list`` and ``read`` action of the registered catalogs but
      IAM's and the secrets', in its organisation (what its person reads, as of the
      last write of the policy); its own Master and its person's agent sessions
      there. A Master writes nothing itself: its writes are requests, which run as
      their approver.
    * Each records what it does in its person's activity log, and in no other.
    * Always a Deny of every approval (``ApproveStage``, ``ApproveRequest``,
      ``LandTask``, ``ApproveAccess``), of a coordinator's switch
      (``ConfigureCoordinator``), of IAM and of the secrets."""
    reach = check_reach(account, reach)
    person = encode_segment(account.person)
    sessions = _mine(reach, f"agent_session:session/{person}/*")
    statements: list[Statement] = []
    if account.form == "master":
        reads = _reads(registry) if registry is not None else ()
        if reads:
            statements.append(
                Statement(
                    effect="Allow",
                    actions=reads,
                    resources=(*reach, *(f"{name}/*" for name in reach)),
                    sid=_READS_SID,
                )
            )
        statements.append(
            Statement(
                effect="Allow",
                actions=CHAIN_ACTIONS,
                resources=tuple(f"{name}/work:master/{person}" for name in reach),
                sid="OwnMaster",
            )
        )
    else:
        statements.extend(
            (
                Statement(
                    effect="Allow",
                    actions=WORK_ACTIONS,
                    resources=(*reach, *(f"{name}/*" for name in reach)),
                    sid="PersonTasks",
                ),
                Statement(
                    effect="Allow",
                    actions=CHAIN_ACTIONS,
                    resources=(
                        *(f"{name}/work:coordinator/{person}/*" for name in reach),
                        *(f"{name}/*/work:coordinator/{person}/*" for name in reach),
                        f"{account.organisation_container}/work:master/{person}",
                    ),
                    sid="PersonChain",
                ),
            )
        )
    statements.extend(
        (
            Statement(
                effect="Allow",
                actions=SESSION_ACTIONS,
                resources=sessions,
                sid="PersonSessions",
            ),
            Statement(
                effect="Allow",
                actions=PROFILE_ACTIONS,
                resources=_mine(reach, "agent_session:profile/*"),
                sid=_PROFILES_SID,
            ),
            Statement(
                effect="Allow",
                actions=LOG_ACTIONS,
                resources=(f"abi:activity_log:actor/{person}",),
                sid="PersonLog",
            ),
            Statement(
                effect="Deny",
                actions=NEVER_ACTIONS,
                resources=("*",),
                sid="NeverApprovalsIamOrSecrets",
            ),
        )
    )
    return Policy(
        id=policy_id(account_id),
        name=f"Agent {account.name}",
        description=(
            f"What {account.name} does for its person, in "
            + ", ".join(reach)
            + ": its person's own rights decide too."
        ),
        document=PolicyDocument(statements=tuple(statements)),
        managed=True,
    )


_READS_SID = "ReadsWhatItsPersonReads"
_PROFILES_SID = "SessionProfiles"
_PROFILES = "/agent_session:profile/*"


def rewritten(account: AgentAccount, account_id: str, stored: Policy) -> Policy:
    """The managed policy of an account as this version writes it, on the reach that
    ``stored`` has: what the start of IAM gives the accounts that exist. A Master's
    reads stay as they were last written: they come from the registered catalogs,
    which are not all known at the start. ValueError when ``stored`` says no reach."""
    by_sid = {s.sid: s for s in stored.document.statements}
    profiles = by_sid.get(_PROFILES_SID)
    named = [
        resource.removesuffix(_PROFILES)
        for resource in (profiles.resources if profiles is not None else ())
        if resource.endswith(_PROFILES)
    ]
    # Each container of the reach is there twice: itself, and all that is below it.
    reach = [name for name in named if not name.endswith("/*")]
    new = policy(account, account_id, reach)
    reads = by_sid.get(_READS_SID)
    if account.form != "master" or reads is None:
        return new
    return replace(
        new, document=PolicyDocument(statements=(reads, *new.document.statements))
    )


__all__ = [
    "FORMS",
    "MAX_REACH",
    "SEALS",
    "AgentAccount",
    "account_resource",
    "check_reach",
    "coordinator_account_name",
    "is_agent_account",
    "is_agent_policy",
    "looks_like_agent_account",
    "master_account_name",
    "parse_account",
    "policy",
    "policy_id",
    "rewritten",
    "thread_account_name",
]
