from naas_abi_core.services.work.waits.domain.models import Facts


class InMemoryWaitFacts:
    """The facts it was last given."""

    def __init__(self, facts: Facts = Facts()) -> None:
        self.now = facts

    def set(self, facts: Facts) -> None:
        self.now = facts

    async def facts(self) -> Facts:
        return self.now
