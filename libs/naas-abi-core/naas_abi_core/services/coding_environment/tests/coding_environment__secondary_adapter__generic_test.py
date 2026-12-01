from abc import ABC, abstractmethod

import pytest

REQUIRED_METHODS = (
    "ensure_user",
    "list_templates",
    "provision",
    "list_environments",
    "list_all_environments",
    "get_logs",
    "start",
    "stop",
    "delete",
    "get_status",
    "get_access",
)


class GenericCodingEnvironmentSecondaryAdapterTest(ABC):
    @pytest.fixture
    @abstractmethod
    def adapter_class(self):
        raise NotImplementedError()

    def test_adapter_has_required_methods(self, adapter_class):
        for method in REQUIRED_METHODS:
            assert callable(getattr(adapter_class, method, None)), (
                f"adapter is missing required method: {method}"
            )


SANDBOX_REQUIRED_METHODS = (
    "open_process",
    "provision_sandbox",
    "find_sandbox",
    "grant_credential",
    "git_token_names",
)


class GenericSandboxAdapterTest(GenericCodingEnvironmentSecondaryAdapterTest):
    """A sandbox adapter: the base port and the sandbox port."""

    def test_adapter_is_a_sandbox_adapter(self, adapter_class):
        from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
            ISandboxAdapter,
        )

        assert issubclass(adapter_class, ISandboxAdapter)
        for method in SANDBOX_REQUIRED_METHODS:
            assert callable(getattr(adapter_class, method, None)), (
                f"sandbox adapter is missing required method: {method}"
            )
