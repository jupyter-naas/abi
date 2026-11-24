from typing import Any
from urllib.parse import quote

import requests
from naas_abi_core import logger
from naas_abi_core.services.secret.SecretPorts import (
    ISecretAdapter,
    SecretAuthenticationError,
)

NAAS_API_URL = "https://api.naas.ai"


def _secret_url(base: str, key: str) -> str:
    """The URL of secret ``key``: the key is one path segment, every ``/``
    quoted, so a dot segment cannot climb to another endpoint of the API."""
    return f"{base}/secret/{quote(key, safe='')}"


class NaasSecret(ISecretAdapter):
    def __init__(self, naas_api_key: str, naas_api_url: str | None = None):
        self.naas_api_key = naas_api_key

        if naas_api_url is None:
            self.naas_api_url = NAAS_API_URL
        else:
            self.naas_api_url = naas_api_url

    def get(self, key: str, default: Any = None) -> str | Any | None:
        response = requests.get(
            _secret_url(self.naas_api_url, key),
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
        )
        try:
            response.raise_for_status()
            return str(response.json()["secret"]["value"])
        except requests.exceptions.HTTPError as _:
            if response.status_code == 404:
                logger.debug(f"Secret {key} not found")
            elif response.status_code == 401:
                # Names the endpoint, never the credential.
                error_message = (
                    f"Naas secret API at '{self.naas_api_url}' refused the "
                    "configured API key (HTTP 401)"
                )
                logger.error(error_message)
                raise SecretAuthenticationError(error_message)
            else:
                logger.error(f"Error getting secret {key}: {response.status_code}")
            return default

    def set(self, key: str, value: str):
        response = requests.post(
            f"{self.naas_api_url}/secret/",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
            json={"secret": {"name": key, "value": value}},
        )

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as _:
            logger.error(f"Error setting secret {key}: {response.status_code}")
            return

    def remove(self, key: str):
        response = requests.delete(
            _secret_url(self.naas_api_url, key),
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
        )

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as _:
            logger.error(f"Error removing secret {key}: {response.status_code}")
            return

    def list(self) -> dict[str, str | None]:
        response = requests.get(
            f"{self.naas_api_url}/secret/",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
            json={
                "page_size": 1000,
                "page_number": 1,
            },
        )

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as _:
            if response.status_code == 404:
                logger.debug("No secrets found or workspace not accessible")
            else:
                logger.error(f"Error listing secrets: {response.status_code}")
            return {}

        return {
            str(secret["name"]): str(secret["value"])
            for secret in response.json()["secrets"]
        }
