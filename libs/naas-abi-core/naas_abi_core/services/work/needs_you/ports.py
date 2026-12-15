"""The ports of the "Needs you" items: the notification service, the items kept open, and the places they come from."""

from typing import Protocol, runtime_checkable

from naas_abi_core.services.work.approvers import Approvers
from naas_abi_core.services.work.coordinators.domain.request_models import (
    CoordinatorRequest,
)
from naas_abi_core.services.work.master.domain.models import MasterRequest
from naas_abi_core.services.work.needs_you.domain.models import Item, ItemPlace


@runtime_checkable
class Notifications(Protocol):
    """The inbox of people: one `needs_you` item per recipient and key, closed by its key. Never raises: a failure is
    False (the adapter logs it with the key alone), and a sync tries it again."""

    async def notify(self, item: Item) -> bool:
        """Opens the item for each recipient, or updates its text while it is open. A closed key stays closed."""
        ...

    async def close(self, key: str) -> bool:
        """Closes the items with that key, for every recipient. Closing again does nothing."""
        ...


@runtime_checkable
class NeedsYouStore(Protocol):
    """The items the work service opened and has not closed yet, of one organisation: what a restart closes when what
    they were about ended meanwhile. Tests in `adapters/contracts/needs_you_store_contract.py`."""

    async def all(self) -> list[Item]: ...

    async def save(self, item: Item) -> None:
        """Keeps the item, under its `ref`, whole."""
        ...

    async def remove(self, ref: str) -> None:
        """Forgets the item; one gone already is fine."""
        ...

    async def next_number(self) -> int:
        """The next number of the organisation's items: a key made from it is never used again."""
        ...


@runtime_checkable
class ItemPlaces(Protocol):
    """Where an item comes from, in the organisation."""

    async def project(self, project_id: int) -> ItemPlace | None: ...

    async def workspace(self, workspace_id: str) -> ItemPlace | None: ...

    async def first_workspace(self) -> str | None:
        """A workspace of the organisation, for the link of an item that names none."""
        ...


@runtime_checkable
class CoordinatorRequestSource(Protocol):
    """The coordinators' requests of the organisation (`coordinators.domain.requests.Requests`)."""

    async def open(self) -> list[CoordinatorRequest]: ...

    async def approvers(self, request: CoordinatorRequest) -> Approvers: ...

    async def project_of(self, request: CoordinatorRequest) -> int | None: ...


@runtime_checkable
class MasterRequestSource(Protocol):
    """The Masters' write requests of the organisation (`master.domain.master.Master`)."""

    async def pending(self) -> list[MasterRequest]: ...

    async def approvers(self, request: MasterRequest) -> Approvers: ...

    async def project_of(self, request: MasterRequest) -> int | None: ...
