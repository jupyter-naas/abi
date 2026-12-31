"""The contract of ``ISecretAdapter``: each adapter's own test file binds it.

``adapter``: an adapter on an empty backend. ``again``: makes another adapter
on the same backend, as a new process has.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from naas_abi_core.services.secret.SecretPorts import ISecretAdapter

LITERALS = (
    "plain",
    "with a space",
    "a=b#c",
    'it\'s "quoted"',
    "back\\slash",
    "é ✓",
    "line 1\nline 2",
)


class SecretAdapterContract:
    @pytest.fixture
    def adapter(self) -> ISecretAdapter:
        raise NotImplementedError

    @pytest.fixture
    def again(self) -> Callable[[], ISecretAdapter]:
        raise NotImplementedError

    def test_a_missing_key_gives_the_default(self, adapter):
        assert adapter.get("CONTRACT_NOPE") is None
        assert adapter.get("CONTRACT_NOPE", "fallback") == "fallback"

    def test_a_value_is_kept_and_replaced(self, adapter, again):
        adapter.set("CONTRACT_KEY", "one")
        assert adapter.get("CONTRACT_KEY", "fallback") == "one"
        adapter.set("CONTRACT_KEY", "two")
        assert adapter.get("CONTRACT_KEY") == "two"
        assert again().get("CONTRACT_KEY") == "two"

    @pytest.mark.parametrize("value", LITERALS)
    def test_a_value_comes_back_as_it_was_given(self, adapter, again, value):
        adapter.set("CONTRACT_KEY", value)
        assert adapter.get("CONTRACT_KEY") == value
        assert again().get("CONTRACT_KEY") == value
        assert again().list()["CONTRACT_KEY"] == value

    def test_the_list_has_each_key_with_its_value(self, adapter, again):
        assert adapter.list() == {}
        adapter.set("CONTRACT_A", "1")
        adapter.set("CONTRACT_B", "2")
        expected = {"CONTRACT_A": "1", "CONTRACT_B": "2"}
        assert adapter.list() == expected
        assert again().list() == expected

    def test_a_removed_key_is_gone(self, adapter, again):
        adapter.set("CONTRACT_A", "1")
        adapter.set("CONTRACT_B", "2")
        adapter.remove("CONTRACT_A")
        assert adapter.get("CONTRACT_A") is None
        assert adapter.list() == {"CONTRACT_B": "2"}
        assert again().list() == {"CONTRACT_B": "2"}

    def test_the_removal_of_a_missing_key_is_no_error(self, adapter):
        adapter.set("CONTRACT_A", "1")
        adapter.remove("CONTRACT_NOPE")
        assert adapter.list() == {"CONTRACT_A": "1"}
