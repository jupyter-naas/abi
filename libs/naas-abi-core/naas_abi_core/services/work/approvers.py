"""Who may settle a request a coordinator or a Master asks for: its person, whose coordinator or Master asked, and also
the holders of the right to approve requests on the task's project (`work:ApproveRequest`) when a step needs a right
the person doesn't hold; the organisation's holders when the project has none. A request that nobody could approve is
refused when it is asked (`Approvers.nobody`, `NOBODY`). The domains that ask (`coordinators`, `master`) know no IAM: they ask `RequestApprovers`, per
step, and record who settled the request (`by`). Each step then runs as its approver, never as the coordinator.

A step is named as its domain names it: `land`, `move:<column>`, `lift-hold`, `landing:on`, `landing:off` and `master`
(a coordinator's own Master) for a coordinator's request; `api:<METHOD> <path>` and `git:<command>` for a Master's.
A step that moves a task over a gate (`board.domain.workflow.crosses_a_gate`) needs one more
right, named `approve:<column>` (`APPROVE`): a person's own move there needs `work:ApproveStage` as well as
`work:MoveTask`, and so does the step. A move that lands the task in its repository (QA to Done, on Standard) needs
`land` (`LAND`) in its place: the right to merge into that repository is the right to land. So a request needs the same
rights as its person's own action.

Each step is checked again as it runs, for its approver (`lacking`): a right the approver lost since, or never held,
stops the step and the rest. `RequestApprovers` is in memory alone here (`InMemoryRequestApprovers`); the work service
binds it to IAM."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

APPROVE = "approve"  # `approve:<column>`: a move over a gate approves a stage (`work:ApproveStage`)
LAND = "land"  # a step, or a move, that lands the task
# The steps that need the right to land, which is the right to merge into the task's repository.
_LANDS = (LAND, "landing", "git")
# The calls of the work API that land a task, discard its landing, or open its pull request again: each one a POST.
LANDING_ROUTES = ("/land", "/landing/discard", "/pull-request")
NOT_YOURS = "Request {id} is {person}'s to settle: only they settle it."
LACKS = "{who} doesn't hold the right it needs ({right})"
NEEDS = "Request {id} needs a right {person} doesn't hold ({steps}): one of the project's request approvers settles it."
NOBODY = (
    "It needs a right {person} doesn't hold ({steps}), and no one approves requests on this project or in the "
    "organisation: an admin gives someone that right (`work:ApproveRequest`) first."
)


@runtime_checkable
class RequestApprovers(Protocol):
    """The rights a request's steps need, as the work service grants them. Tests of the rule in `approvers_test.py`."""

    async def may(
        self, person: str, project_id: int | None, step: str, task_id: int | None = None
    ) -> bool:
        """Whether `person` holds the right `step` needs on the project (None: of no project, the organisation): on
        the task's own resource when the step names a task (`task_id`), as their own action on it is checked (a Deny
        on that task alone counts), else on the project's tasks (`work:task/-`)."""
        ...

    async def holders(self, project_id: int | None) -> frozenset[str]:
        """Who may approve requests on the project (`work:ApproveRequest`), by principal id; None: in the organisation.
        `approvers_of` asks for the organisation's when the project has none."""
        ...

    async def able(
        self, project_id: int, steps: Iterable[str], task_id: int
    ) -> frozenset[str]:
        """The members of the project, its workspace and the organisation who see the task and hold the right each of
        `steps` needs on it (`may`), by the id that `holders` gives."""
        ...


@dataclass(frozen=True)
class Approvers:
    """Who may settle one request: `person`, and `others` (the project's request approvers) when the person lacks a
    right one of its steps (`needs`) needs."""

    person: str
    needs: tuple[str, ...] = ()
    others: frozenset[str] = field(default_factory=frozenset)

    @property
    def nobody(self) -> str | None:
        """Why nobody could approve it, None when someone could: a step needs a right its person doesn't hold, and
        there is no request approver to settle it."""
        if self.needs and not self.others:
            return NOBODY.format(person=self.person, steps=self._named)
        return None

    @property
    def _named(self) -> str:
        return ", ".join(right_named(step) for step in self.needs)

    def may_approve(self, by: str) -> bool:
        """Its person approves what they may do themselves; a step they may not do takes one of the others, as each
        step runs as its approver."""
        if not self.needs:
            return by == self.person
        return by in self.others

    def may_decline(self, by: str) -> bool:
        """Its person declines any of their own requests; the others decline one they could approve."""
        return by == self.person or (bool(self.needs) and by in self.others)

    def refusal(self, request_id: int, by: str, approve: bool) -> str | None:
        """Why `by` may not settle it that way, None when they may."""
        if self.may_approve(by) if approve else self.may_decline(by):
            return None
        if self.needs and by == self.person:
            return NEEDS.format(id=request_id, person=self.person, steps=self._named)
        return NOT_YOURS.format(id=request_id, person=self.person)


async def approvers_of(
    port: RequestApprovers,
    person: str,
    project_id: int | None,
    steps: Iterable[str],
    task_id: int | None = None,
) -> Approvers:
    """Who may settle a request of `person`'s with those steps (on the task `task_id`, when it names one): the port
    asked once per step, and for the project's approvers only when a step needs them; for the organisation's when the
    project has none."""
    needs: list[str] = []
    for step in steps:
        if not await port.may(person, project_id, step, task_id):
            needs.append(step)
    others: frozenset[str] = frozenset()
    if needs:
        others = await port.holders(project_id)
        if not others and project_id is not None:
            others = await port.holders(None)
    return Approvers(person, tuple(needs), others)


async def lacking(
    port: RequestApprovers,
    person: str,
    project_id: int | None,
    rights: Iterable[str],
    task_id: int | None = None,
) -> str | None:
    """The first of `rights` that `person` doesn't hold on the project (on the task `task_id`, when it names one) now,
    None when they hold each: what a step checks as it runs, for its approver."""
    for right in rights:
        if not await port.may(person, project_id, right, task_id):
            return right
    return None


def right_named(step: str) -> str:
    """The right `step` needs, in the words of a refusal: a step that lands needs the right to merge, or an
    administrator's approval when there is no repository to merge into."""
    route = step.partition("?")[0].rstrip("/")
    if step.split(":", 1)[0] in _LANDS or (
        route.startswith("api:POST ") and route.endswith(LANDING_ROUTES)
    ):
        return (
            f"{step}: the right to merge into the task's repository, source_control:Merge, or work:ApproveStage "
            "when its project names no repository"
        )
    return step


def approve_right(column: str) -> str:
    """The right a move over a gate into `column` needs too."""
    return f"{APPROVE}:{column}"


class InMemoryRequestApprovers:
    """Rights as given: `rights[person]` the steps a person may do anywhere (a step, or `*` for all),
    `approvers[project_id]` who may approve requests on a project (None: of the organisation), and `denied` the
    (person, task, step) refused on one task alone."""

    def __init__(
        self,
        rights: dict[str, set[str]] | None = None,
        approvers: dict[int | None, set[str]] | None = None,
    ) -> None:
        self.rights = {person: set(steps) for person, steps in (rights or {}).items()}
        self.approvers = {
            project: set(people) for project, people in (approvers or {}).items()
        }
        self.asked: list[tuple[str, int | None, str]] = []
        self.denied: set[tuple[str, int, str]] = set()
        self.blind: set[tuple[str, int]] = set()  # (person, task) they don't see

    async def may(
        self, person: str, project_id: int | None, step: str, task_id: int | None = None
    ) -> bool:
        self.asked.append((person, project_id, step))
        if task_id is not None and (person, task_id, step) in self.denied:
            return False
        held = self.rights.get(person, set())
        return "*" in held or step in held or step.split(":", 1)[0] in held

    async def holders(self, project_id: int | None) -> frozenset[str]:
        return frozenset(self.approvers.get(project_id, set()))

    async def able(
        self, project_id: int, steps: Iterable[str], task_id: int
    ) -> frozenset[str]:
        rights = tuple(steps)
        return frozenset(
            [
                person
                for person in self.rights
                if (person, task_id) not in self.blind
                and await lacking(self, person, project_id, rights, task_id) is None
            ]
        )
