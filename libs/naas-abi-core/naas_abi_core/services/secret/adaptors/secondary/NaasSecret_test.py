import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from naas_abi_core.services.secret.tests.secret__secondary_adapter__generic_test import (
    SecretAdapterContract,
)


@pytest.fixture
def naas_secret():
    import os

    from dotenv import load_dotenv
    from naas_abi_core.services.secret.adaptors.secondary.NaasSecret import NaasSecret

    load_dotenv()

    naas_api_key = os.getenv("NAAS_API_KEY")
    if naas_api_key is None:
        pytest.skip("NAAS_API_KEY is not set")

    return NaasSecret(naas_api_key, os.getenv("NAAS_API_URL"))


def test_naas_secret(naas_secret):
    naas_secret.set("test", "test")
    assert naas_secret.get("test") == "test"
    assert "test" in naas_secret.list()
    naas_secret.remove("test")
    assert naas_secret.get("test") is None


def test_naas_secret_keeps_its_api_key_out_of_errors_and_logs(monkeypatch):
    import requests
    from naas_abi_core import logger
    from naas_abi_core.services.secret.adaptors.secondary.NaasSecret import NaasSecret
    from naas_abi_core.services.secret.SecretPorts import SecretAuthenticationError

    api_key = "naas-api-key-under-test"

    def refused(*args, **kwargs):
        response = requests.Response()
        response.status_code = 401
        response.url = args[0] if args else ""
        return response

    monkeypatch.setattr(requests, "get", refused)
    logged: list[str] = []
    sink = logger.add(lambda message: logged.append(str(message)), level="DEBUG")
    try:
        with pytest.raises(SecretAuthenticationError) as raised:
            NaasSecret(api_key, "https://secrets.example").get("mod/token")
    finally:
        logger.remove(sink)

    assert api_key not in str(raised.value)
    assert "https://secrets.example" in str(raised.value)
    assert logged and not any(api_key in line for line in logged)


class _Api(BaseHTTPRequestHandler):
    """The four routes of the secret API that the adapter calls, in memory."""

    values: dict[str, str]

    def log_message(self, format, *args):
        pass

    def _answer(self, status, body=None):
        content = json.dumps(body or {}).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _name(self):
        assert self.headers["Authorization"] == "Bearer test-key"
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        return self.path.removeprefix("/secret/"), body

    def do_GET(self):
        name, _ = self._name()
        if not name:
            secrets = [{"name": k, "value": v} for k, v in self.values.items()]
            self._answer(200, {"secrets": secrets})
        elif name in self.values:
            self._answer(200, {"secret": {"value": self.values[name]}})
        else:
            self._answer(404)

    def do_POST(self):
        _, body = self._name()
        secret = json.loads(body)["secret"]
        self.values[secret["name"]] = secret["value"]
        self._answer(200)

    def do_DELETE(self):
        name, _ = self._name()
        self._answer(404 if self.values.pop(name, None) is None else 200)


class TestNaasSecret(SecretAdapterContract):
    """On a local server with the API's routes: no call leaves the computer."""

    @pytest.fixture
    def again(self):
        from naas_abi_core.services.secret.adaptors.secondary.NaasSecret import (
            NaasSecret,
        )

        server = HTTPServer(("127.0.0.1", 0), type("Api", (_Api,), {"values": {}}))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield lambda: NaasSecret("test-key", f"http://127.0.0.1:{server.server_port}")
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    @pytest.fixture
    def adapter(self, again):
        return again()
