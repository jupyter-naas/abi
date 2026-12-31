"""`BranchProtection` on `source_control`, as the platform's `api` account: the person who saved a project or chose a
branch gives no right to protect one, and needs none."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, TypeVar

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import IAMError
from naas_abi_core.services.source_control.names import full_repo_id, split_repo_id
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNotFoundError,
    SourceControlError,
)
from naas_abi_core.services.work.protection.domain.models import (
    BranchNotThere,
    ProtectionFailed,
)

T = TypeVar("T")

ACCOUNT = "api"
MAX_REASON = 300
NOT_HERE = "this forge can't protect a branch."


class SourceControlBranchProtection:
    def __init__(self, source_control: Any) -> None:
        self._source_control = source_control

    async def default_branch(self, repository: str) -> str:
        forge, _ = split_repo_id(repository) or ("", "")

        def read() -> str:
            for repo in self._source_control.list_repos(forge=forge or None):
                if full_repo_id(repo).lower() == repository.lower():
                    return str(repo.default_branch or "")
            return ""

        name = await self._call(read)
        if not name:
            raise ProtectionFailed("the forge names no default branch for it.")
        return name

    async def protect(self, repository: str, branch: str) -> None:
        await self._call(
            lambda: self._source_control.set_branch_protection(
                repo_id=repository, branch=branch, service_only=True
            )
        )

    @staticmethod
    async def _call(step: Callable[[], T]) -> T:
        def run() -> T:
            with as_service_account(ACCOUNT):
                return step()

        try:
            return await asyncio.to_thread(run)
        except NotImplementedError as exc:
            raise ProtectionFailed(NOT_HERE) from exc
        except BranchNotFoundError as exc:
            raise BranchNotThere(_reason(exc)) from exc
        except (SourceControlError, IAMError) as exc:
            raise ProtectionFailed(_reason(exc)) from exc
        except (OSError, TimeoutError) as exc:
            raise ProtectionFailed("the forge does not answer.") from exc


def _reason(exc: Exception) -> str:
    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= MAX_REASON else f"{text[: MAX_REASON - 1]}…"
