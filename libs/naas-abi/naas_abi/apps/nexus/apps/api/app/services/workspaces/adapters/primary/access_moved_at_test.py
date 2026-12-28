"""``_access_moved_at`` reads the move's date from SQLite, which hands back text."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.workspaces__primary_adapter__FastAPI import (
    _access_moved_at,
)


class _Result:
    def __init__(self, value: Any) -> None:
        self._row = (value,)

    def first(self) -> tuple[Any]:
        return self._row


class _Db:
    def __init__(self, value: Any) -> None:
        self._value = value

    @asynccontextmanager
    async def begin_nested(self):  # type: ignore[no-untyped-def]
        yield

    async def execute(self, *_args: Any, **_kwargs: Any) -> _Result:
        return _Result(self._value)


@pytest.mark.asyncio
async def test_a_text_date_is_parsed_and_made_aware() -> None:
    at = await _access_moved_at(_Db("2026-12-21 15:57:41.123456"))  # type: ignore[arg-type]
    assert at == datetime(2026, 12, 21, 15, 57, 41, 123456, tzinfo=UTC)


@pytest.mark.asyncio
async def test_a_naive_datetime_is_made_aware() -> None:
    at = await _access_moved_at(_Db(datetime(2026, 12, 21, 1, 2, 3)))  # type: ignore[arg-type]
    assert at == datetime(2026, 12, 21, 1, 2, 3, tzinfo=UTC)
