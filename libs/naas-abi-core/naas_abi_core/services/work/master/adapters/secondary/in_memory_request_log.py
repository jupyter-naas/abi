from dataclasses import replace

from naas_abi_core.services.work.master.domain.models import (
    MasterRequest,
    RequestChanged,
    RequestState,
)


class InMemoryRequestLog:
    def __init__(self) -> None:
        self._requests: dict[int, MasterRequest] = {}

    async def add(self, request: MasterRequest) -> MasterRequest:
        added = replace(request, id=max(self._requests, default=0) + 1, version=1)
        self._requests[added.id] = added
        return added

    async def get(self, request_id: int) -> MasterRequest | None:
        return self._requests.get(request_id)

    async def save(self, request: MasterRequest) -> MasterRequest:
        if (stored := self._requests.get(request.id)) is None:
            return request  # never added: nothing to save
        if request.version != stored.version:
            raise RequestChanged(
                f"Request {request.id} was saved since it was read: read it again."
            )
        # Which Master asked stays as it was added.
        saved = replace(
            request,
            master=stored.master,
            master_label=stored.master_label,
            master_run=stored.master_run,
            version=stored.version + 1,
        )
        self._requests[request.id] = saved
        return saved

    async def pending(self) -> list[MasterRequest]:
        return [
            r
            for _, r in sorted(self._requests.items())
            if r.state is RequestState.PENDING
        ]

    async def unfinished(self) -> list[MasterRequest]:
        return [
            r
            for _, r in sorted(self._requests.items())
            if r.state is RequestState.APPROVED and r.finished_at is None
        ]

    async def latest(self, limit: int, outputs: bool = True) -> list[MasterRequest]:
        newest = [r for _, r in sorted(self._requests.items(), reverse=True)][:limit]
        return newest if outputs else [_without_output(r) for r in newest]

    async def latest_of(
        self, person: str, limit: int, outputs: bool = True
    ) -> list[MasterRequest]:
        newest = [
            r
            for _, r in sorted(self._requests.items(), reverse=True)
            if r.master.person == person
        ][:limit]
        return newest if outputs else [_without_output(r) for r in newest]


def _without_output(request: MasterRequest) -> MasterRequest:
    if request.outcome is None or not request.outcome.output:
        return request
    return replace(
        request, outcome=replace(request.outcome, output=None, output_omitted=True)
    )
