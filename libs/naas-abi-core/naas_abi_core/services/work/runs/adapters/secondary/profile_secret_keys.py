"""The keys of the secrets given to a project's agents, for the secret scan (`SecretServiceScan`'s `keys`).

A run's agent session gets the secrets of its `agent_session` profile: the key named in each of the profile's secret
slots. So a project's agents were given the secrets of the profiles its runs started: each run's preset names a
profile (by its id, or by an agent provider that the engine's map names, `ProfileNames.profile_of`). Their keys are
read from each profile as it is now, as the caller (in a worker thread, inside the workspace's IAM container): names
only, never a value.

A profile that is not read (gone, or not the caller's to read) stops the scan by its name (`SecretsUnopened`): the
secrets it gave are not known, and nothing lands unchecked.

Not here: the bot token of a forge that mints no repository token (`coding_environment`'s `token_secret`), which a
run's sandbox gets as its git credential.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence

from naas_abi_core.services.work.runs.domain.models import SecretsUnopened
from naas_abi_core.services.work.runs.ports import RunRepository


def unread(profile: str) -> str:
    """How the scan's refusal names the secrets of a profile it could not read."""
    return f"the secrets of agent profile {profile}"


class ProfileSecretKeys:
    def __init__(
        self,
        runs: RunRepository,
        profile_of: Callable[[str], str],
        secrets_of: Callable[[str], Mapping[str, str] | None],
    ) -> None:
        """`profile_of`: the profile a run's provider names. `secrets_of(profile)`: the profile's secret slots (slot to
        key), read as the caller from a worker thread; None when the profile is not read."""
        self._runs = runs
        self._profile_of = profile_of
        self._secrets_of = secrets_of

    async def __call__(self, project_id: int) -> Sequence[str]:
        profiles = sorted(
            {
                self._profile_of(run.preset.provider)
                for run in await self._runs.of_project(project_id)
            }
        )
        keys: list[str] = []
        refused: list[str] = []
        for profile in profiles:
            slots = await asyncio.to_thread(self._secrets_of, profile)
            if slots is None:
                refused.append(unread(profile))
            else:
                keys.extend(key for key in slots.values() if key)
        if refused:
            raise SecretsUnopened(tuple(refused))
        return tuple(dict.fromkeys(keys))
