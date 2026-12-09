from collections.abc import Iterable

from naas_abi_core.services.work.workflows.domain.models import (
    ProfileChoice,
    ProfilesUnavailable,
)


class InMemoryAgentProfiles:
    """The profiles of one workspace held in memory, as one caller reads them. `unavailable`: every read raises
    ProfilesUnavailable (a test of the refusal)."""

    def __init__(self, profiles: Iterable[ProfileChoice] = ()) -> None:
        self.choices = list(profiles)
        self.unavailable = False

    async def profile(self, profile_id: str) -> ProfileChoice | None:
        return next(
            (choice for choice in await self.profiles() if choice.id == profile_id),
            None,
        )

    async def profiles(self) -> list[ProfileChoice]:
        if self.unavailable:
            raise ProfilesUnavailable("The agent profiles cannot be read now.")
        return list(self.choices)
