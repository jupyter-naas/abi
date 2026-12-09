"""The ``LoginUsageReader`` contract: each adapter's test subclasses
``GenericLoginUsageReaderTest`` and gives an ``ok_reader`` (the vendor says
HTTP 200) and a ``rejected_reader`` (HTTP 401)."""

from __future__ import annotations

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    LoginUsageReaderStaticAdapter,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    LoginUsageReader,
    UsageStatus,
)
from naas_abi_core.services.agent_session.tests.agent_session__login_sealer__generic_test import (
    fake_token,
)


class GenericLoginUsageReaderTest:
    """The contract: an ``ok`` reader gives a reading, a ``rejected`` one none."""

    @pytest.fixture
    def ok_reader(self) -> LoginUsageReader:
        raise NotImplementedError

    @pytest.fixture
    def rejected_reader(self) -> LoginUsageReader:
        raise NotImplementedError

    def test_ok_gives_a_reading_with_windows(self, ok_reader):
        result = ok_reader.read(CLAUDE_CODE_TOKEN, fake_token())
        assert result.status == UsageStatus.OK
        assert result.reading is not None and result.reading.read_at.tzinfo is not None
        assert result.reading.window("five_hour") is not None

    def test_rejected_gives_no_reading(self, rejected_reader):
        result = rejected_reader.read(CLAUDE_CODE_TOKEN, fake_token())
        assert result.status == UsageStatus.REJECTED and result.reading is None


class TestStaticReader(GenericLoginUsageReaderTest):
    @pytest.fixture
    def ok_reader(self):
        return LoginUsageReaderStaticAdapter()

    @pytest.fixture
    def rejected_reader(self):
        return LoginUsageReaderStaticAdapter(UsageStatus.REJECTED)
