"""The ``SealingKeySource`` contract: each adapter's test subclasses
``GenericSealingKeySourceTest`` and gives ``source``, with no key made yet."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginSealerAdapters import (
    KEY_BYTES,
    SealingKeyInMemory,
    SealingKeySecretService,
    SealingKeySource,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.secret.Secret_authorization_test import MemorySecrets


class GenericSealingKeySourceTest:
    @pytest.fixture
    def source(self) -> SealingKeySource:
        raise NotImplementedError

    def test_a_read_makes_no_key(self, source):
        assert source.current(create=False) is None
        assert source.current(create=False) is None

    def test_the_key_is_made_once_and_stays(self, source):
        key = source.current(create=True)
        assert key is not None and len(key) == KEY_BYTES
        assert source.current(create=True) == key
        assert source.current(create=False) == key

    def test_callers_at_the_same_time_get_one_key(self, source):
        with ThreadPoolExecutor(8) as pool:
            keys = set(pool.map(lambda _: source.current(create=True), range(32)))
        assert len(keys) == 1

    def test_the_key_is_in_no_repr(self, source):
        key = source.current(create=True)
        assert key is not None
        assert repr(key) not in repr(vars(source).get("_secrets", "")) + repr(source)


class TestSealingKeyInMemory(GenericSealingKeySourceTest):
    @pytest.fixture
    def source(self) -> SealingKeySource:
        return SealingKeyInMemory()


class TestSealingKeySecretService(GenericSealingKeySourceTest):
    @pytest.fixture
    def documents(self, tmp_path) -> Iterator[DocumentService]:
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        try:
            yield DocumentService._for_engine(adapter).for_namespace("agent_session")
        finally:
            adapter.close()

    @pytest.fixture
    def secrets(self) -> Secret:
        return Secret([MemorySecrets()])

    @pytest.fixture
    def source(self, secrets, documents) -> SealingKeySource:
        return SealingKeySecretService(secrets, documents)

    def test_another_engine_on_the_same_store_has_the_same_key(
        self, source, secrets, documents
    ):
        key = source.current(create=True)
        assert SealingKeySecretService(secrets, documents).current(create=True) == key
