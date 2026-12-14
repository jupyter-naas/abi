"""Who may settle a request a coordinator or a Master asks for: its person, whose coordinator or Master asked, and also
the holders of the right to approve requests on the task's project (`work:ApproveRequest`) when a step needs a right
the person doesn't hold; the organisation's holders when the project has none. A request that nobody could approve is
refused when it is asked (`Approvers.nobody`, `NOBODY`). The domains that ask (`coordinators`, `master`) know no IAM: they ask `RequestApprovers`, per
step, and record who settled the request (`by`). Each step then runs as its approver, never as the coordinator.

A step is named as its domain names it: `land`, `move:<column>`, `lift-hold`, `landing:on`, `landing:off` and `master`
(a coordinator's own Master) for a coordinator's request; `api:<METHOD> <path>` and `git:<command>` for a Master's.
`RequestApprovers` is in memory alone here (`InMemoryRequestApprovers`); the work service binds it to IAM."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

NOT_YOURS = "Request {id} is {person}'s to settle: only they settle it."
NEEDS = "Request {id} needs a right {person} doesn't hold ({steps}): one of the project's request approvers settles it."
NOBODY = (
    "It needs a right {person} doesn't hold ({steps}), and no one approves requests on this project or in the "
    "organisation: an admin gives someone that right (`work:ApproveRequest`) first."
)


@runtime_checkable
class RequestApprovers(Protocol):
    """The rights a request's steps need, as the work service grants them. Tests of the rule in `approvers_test.py`."""

    async def may(self, person: str, project_id: int | None, step: str) -> bool:
        """Whether `person` holds the right `step` needs on the project (None: of no project, the organisation)."""
        ...

    async def holders(self, project_id: int | None) -> frozenset[str]:
        """Who may approve requests on the project (`work:ApproveRequest`), by principal id; None: in the organisation.
        `approvers_of` asks for the organisation's when the project has none."""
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
            return NOBODY.format(person=self.person, steps=", ".join(self.needs))
        return None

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
            return NEEDS.format(
                id=request_id, person=self.person, steps=", ".join(self.needs)
            )
        return NOT_YOURS.format(id=request_id, person=self.person)


async def approvers_of(
    port: RequestApprovers, person: str, project_id: int | None, steps: Iterable[str]
) -> Approvers:
    """Who may settle a request of `person`'s with those steps: the port asked once per step, and for the project's
    approvers only when a step needs them; for the organisation's when the project has none."""
    needs: list[str] = []
    for step in steps:
        if not await port.may(person, project_id, step):
            needs.append(step)
    others: frozenset[str] = frozenset()
    if needs:
        others = await port.holders(project_id)
        if not others and project_id is not None:
            others = await port.holders(None)
    return Approvers(person, tuple(needs), others)


class InMemoryRequestApprovers:
    """Rights as given: `rights[person]` the steps a person may do anywhere (a step, or `*` for all), and
    `approvers[project_id]` who may approve requests on a project (None: of the organisation)."""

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

    async def may(self, person: str, project_id: int | None, step: str) -> bool:
        self.asked.append((person, project_id, step))
        held = self.rights.get(person, set())
        return "*" in held or step in held or step.split(":", 1)[0] in held

    async def holders(self, project_id: int | None) -> frozenset[str]:
        return frozenset(self.approvers.get(project_id, set()))
