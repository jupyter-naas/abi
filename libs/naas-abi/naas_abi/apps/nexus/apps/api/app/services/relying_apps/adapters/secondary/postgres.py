"""Nexus's accounts by the identity a provider vouches for (the ``users`` table)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import (
    NexusUser,
    RelyingAppUsers,
)
from sqlalchemy import select


class RelyingAppUsersPostgres(RelyingAppUsers):
    """One read of ``users`` by ``(idp_issuer, idp_subject)`` (unique): the row the
    sign-in made or linked for the identity (``services/oidc``). A session of its
    own, never the request's: the token endpoint holds none."""

    def __init__(self, sessions: Callable[[], Any] | None = None) -> None:
        self._sessions = sessions

    async def user_by_identity(self, issuer: str, subject: str) -> NexusUser | None:
        from naas_abi.apps.nexus.apps.api.app.core import database
        from naas_abi.apps.nexus.apps.api.app.models import UserModel

        if not issuer or not subject:
            return None
        sessions = self._sessions or database.AsyncSessionLocal
        async with sessions() as db:
            model = (
                await db.execute(
                    select(UserModel).where(
                        UserModel.idp_issuer == issuer, UserModel.idp_subject == subject
                    )
                )
            ).scalar_one_or_none()
        if model is None or not model.principal_id:
            return None
        return NexusUser(
            id=str(model.id),
            principal_id=str(model.principal_id),
            status=model.status or "active",
            deleted=model.deleted_at is not None,
        )
