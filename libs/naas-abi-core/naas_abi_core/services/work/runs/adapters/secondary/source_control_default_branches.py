"""`DefaultBranches` on the engine's `source_control` service, read as the protection of the landing branches reads it
(`SourceControlBranchProtection`, as the platform's `api` account): a build starts from the branch that is protected.

A start waits for the answer while it holds its task: `wait` seconds at most, well below the time a client waits for the
start (10 seconds over NATS), so that its caller gets the reason."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from naas_abi_core.services.work.protection.adapters.secondary.source_control_branch_protection import (
    SourceControlBranchProtection,
)
from naas_abi_core.services.work.protection.domain.models import (
    NoBranchNamed,
    ProtectionFailed,
)
from naas_abi_core.services.work.runs.domain.models import (
    DefaultBranchUnknown,
    NoDefaultBranch,
)

log = logging.getLogger(__name__)

WAIT_SECONDS = 5.0
NO_ANSWER = "the forge does not answer."
UNREADABLE = "the forge gave no answer that can be read."


class SourceControlDefaultBranches:
    def __init__(self, source_control: Any, wait: float = WAIT_SECONDS) -> None:
        self._forge = SourceControlBranchProtection(source_control)
        self._wait = wait

    async def default_branch(self, repository: str) -> str:
        try:
            return await asyncio.wait_for(
                self._forge.default_branch(repository, there=True), self._wait
            )
        except NoBranchNamed as none:
            raise NoDefaultBranch(str(none)) from none
        except ProtectionFailed as failed:
            raise DefaultBranchUnknown(_sentence(str(failed))) from failed
        except TimeoutError as late:
            raise DefaultBranchUnknown(NO_ANSWER) from late
        except Exception as exc:
            log.exception("the default branch of %s could not be read", repository)
            raise DefaultBranchUnknown(UNREADABLE) from exc


def _sentence(text: str) -> str:
    """What a forge says can end with no full stop: more words follow it."""
    return text if text.endswith((".", "!", "?", "…")) else f"{text}."
