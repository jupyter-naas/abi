"""The contract of ``IAMSecrets``, on each adapter: in memory, in the secret
service, and in the secret service that cannot be opened (memory, with a
warning)."""

from __future__ import annotations

import pytest
from naas_abi_core.services.iam.adapters.secondary.IAMSecretsMemory import (
    IAMSecretsMemory,
)
from naas_abi_core.services.iam.adapters.secondary.IAMSecretsSecretService import (
    IAMSecretsSecretService,
)
from naas_abi_core.services.iam.IAMPorts import IAMSecrets
from naas_abi_core.services.secret.adaptors.secondary.dotenv_secret_secondaryadaptor import (
    DotenvSecretSecondaryAdaptor,
)
from naas_abi_core.services.secret.Secret import Secret

NAME = "iam/signing-keys/one"


class IAMSecretsContract:
    @pytest.fixture
    def secrets(self) -> IAMSecrets:
        raise NotImplementedError

    def test_a_missing_name_is_none(self, secrets):
        assert secrets.get(NAME) is None

    def test_a_value_is_kept_and_replaced(self, secrets):
        secrets.put(NAME, '{"kid": "a"}')
        assert secrets.get(NAME) == '{"kid": "a"}'
        secrets.put(NAME, "line 1\nline 2\n")
        assert secrets.get(NAME) == "line 1\nline 2\n"

    def test_names_are_apart(self, secrets):
        secrets.put(NAME, "one")
        secrets.put("iam/service-keys/engine", "two")
        secrets.delete(NAME)
        assert secrets.get(NAME) is None
        assert secrets.get("iam/service-keys/engine") == "two"

    def test_a_delete_twice_is_no_error(self, secrets):
        secrets.put(NAME, "one")
        secrets.delete(NAME)
        secrets.delete(NAME)
        assert secrets.get(NAME) is None


class TestInMemory(IAMSecretsContract):
    @pytest.fixture
    def secrets(self):
        return IAMSecretsMemory()


class TestInTheSecretService(IAMSecretsContract):
    @pytest.fixture
    def service(self, tmp_path):
        path = tmp_path / ".env"
        path.touch()
        return Secret([DotenvSecretSecondaryAdaptor(str(path))])

    @pytest.fixture
    def secrets(self, service):
        return IAMSecretsSecretService(service)

    def test_the_service_is_built_on_first_use(self, service):
        built: list[int] = []

        def build() -> Secret:
            built.append(1)
            return service

        secrets = IAMSecretsSecretService(build)
        assert built == []
        secrets.put(NAME, "one")
        assert secrets.get(NAME) == "one"
        assert built == [1]
        assert service.get(NAME) == "one"

    def test_a_name_outside_iam_is_refused(self, secrets):
        with pytest.raises(ValueError):
            secrets.put("OTHER", "x")


class TestWithNoSecretService(IAMSecretsContract):
    @pytest.fixture
    def secrets(self):
        def none() -> Secret:
            raise RuntimeError("no secret service")

        return IAMSecretsSecretService(none)
