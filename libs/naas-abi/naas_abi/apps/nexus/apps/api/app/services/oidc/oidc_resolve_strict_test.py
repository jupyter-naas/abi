"""``resolve(secret, strict=True)``: a session that cannot be vouched for now (its
provider away during a due refresh) is not one that ended. The socket checks of
services/websocket use it, so that an outage does not cut every socket (#904, C8)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.oidc.port import SessionRecord
from naas_abi.apps.nexus.apps.api.app.services.oidc.service import (
    OidcSignInService,
    SessionUnverifiable,
    digest,
)
from naas_abi_core.services.identity.IdentityPorts import ProviderUnavailableError

NOW = datetime(2026, 11, 24, 12, 0, 0)


class _Sessions:
    def __init__(self, record: SessionRecord) -> None:
        self.record = record

    async def get_session(self, session_id):
        return self.record if session_id in (self.record.id, digest("secret")) else None

    async def swap_refresh_at(self, session_id, *, expected, value):
        if self.record.refresh_at != expected:
            return False
        self.record = SessionRecord(**{**self.record.__dict__, "refresh_at": value})
        return True

    async def update_session(self, session_id, **values):
        self.record = SessionRecord(
            **{**self.record.__dict__, **{k: v for k, v in values.items() if v is not None}}
        )

    async def revoke_session(self, session_id, now):
        self.record = SessionRecord(**{**self.record.__dict__, "revoked_at": now})

    async def commit(self):
        return None


class _ProviderAway:
    async def refresh(self, provider, *, refresh_token, principal_id):
        raise ProviderUnavailableError("the identity provider is restarting")


class _Active:
    def __init__(self, active: bool = True) -> None:
        self.active = active

    async def is_active(self, principal_id):
        return self.active


def _service(*, revoked: bool = False, due: bool = True, active: bool = True):
    record = SessionRecord(
        id=digest("secret"),
        user_id="u-1",
        principal_id="p-1",
        provider="idp",
        group_ids=(),
        refresh_token_enc="sealed-refresh",
        id_token_enc=None,
        refresh_at=NOW - timedelta(seconds=1) if due else NOW + timedelta(minutes=5),
        expires_at=NOW + timedelta(days=1),
        last_seen_at=NOW,
        revoked_at=NOW - timedelta(minutes=1) if revoked else None,
    )
    sessions = _Sessions(record)
    service = OidcSignInService(
        sessions,  # type: ignore[arg-type]
        _ProviderAway(),  # type: ignore[arg-type]
        _Active(active),  # type: ignore[arg-type]
        redirect_uri="https://nexus.example/cb",
        session_max_age=timedelta(days=7),
        encrypt=lambda value: value,
        decrypt=lambda value: value,
        clock=lambda: NOW,
    )
    return service, sessions


@pytest.mark.asyncio
async def test_a_refresh_the_provider_cannot_answer_is_unverifiable_when_strict() -> None:
    service, sessions = _service()

    with pytest.raises(SessionUnverifiable):
        await service.resolve("secret", strict=True)

    # Nothing ended: the next request tries again.
    assert sessions.record.revoked_at is None
    assert sessions.record.refresh_at == NOW - timedelta(seconds=1)


@pytest.mark.asyncio
async def test_a_request_still_reads_an_unverifiable_session_as_none() -> None:
    service, _ = _service()

    assert await service.resolve("secret") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("revoked", "active"), [(True, True), (False, False)])
async def test_an_ended_session_is_none_even_when_strict(revoked: bool, active: bool) -> None:
    service, _ = _service(revoked=revoked, active=active)

    assert await service.resolve("secret", strict=True) is None
