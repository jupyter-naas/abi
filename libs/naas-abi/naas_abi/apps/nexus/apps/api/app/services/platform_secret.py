"""The platform's own provider keys (``OPENAI_API_KEY``, ``OPENROUTER_API_KEY``):
the engine's secret store, read as ``api``, then the deployment's environment.

The secret store does not serve the process environment (the dotenv adapter's
"store is not the environment" decision, #921): a key a deployment sets only as
an environment variable reaches the rendered configuration, not
``Secret.get``. Nexus reads these keys at run time, so it looks in the
environment itself, here, for a name the store would accept. Names of the
process and the platform (``is_reserved_name``) are never read from it.
"""

from __future__ import annotations

import os
from typing import Any

from naas_abi_core.services.secret.SecretPorts import is_reserved_name


def _secret_service() -> Any:
    from naas_abi import ABIModule  # avoid a top-level cycle

    return ABIModule.get_instance().engine.services.secret


def _text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def platform_secret(name: str) -> str | None:
    """The platform's value for ``name``, stripped, or None."""
    from naas_abi_core.engine.call_context import as_service_account

    # The platform's key, after the caller was authorized: read as ourselves,
    # never as the user.
    with as_service_account("api"):
        stored = _text(_secret_service().get(name))
    if stored is not None or is_reserved_name(name):
        return stored
    return _text(os.environ.get(name))
