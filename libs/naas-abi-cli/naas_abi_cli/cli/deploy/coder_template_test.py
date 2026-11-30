"""What the Coder workspace templates do with the values Nexus gives them.

* The exec sidecar they ship reads no request body over ``MAX_BODY`` (Fn3).
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[5]
TEMPLATE_DIRS = [
    REPO / ".deploy/docker/coder_prototype/template",
    REPO / ".deploy/docker/coder_prototype/slides_template",
]
IDS = ["code-server", "slides"]
SECRET = "s3cret"


def _sidecar(path: Path, monkeypatch: pytest.MonkeyPatch, root: Path) -> ModuleType:
    monkeypatch.setenv("ABI_SIDECAR_SECRET", SECRET)
    monkeypatch.setenv("ABI_SIDECAR_ROOT", str(root))
    monkeypatch.delenv("ABI_SIDECAR_INSECURE", raising=False)
    spec = importlib.util.spec_from_file_location(f"sidecar_{abs(hash(path))}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(params=TEMPLATE_DIRS, ids=IDS)
def sidecar(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[ModuleType, int]]:
    module = _sidecar(request.param / "abi_sidecar.py", monkeypatch, tmp_path)
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield module, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _post(port: int, length: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.putrequest("POST", "/tools/write_file")
        connection.putheader("Authorization", f"Bearer {SECRET}")
        connection.putheader("Content-Length", length)
        connection.endheaders()
        response = connection.getresponse()
        assert json.loads(response.read())["ok"] is False
        return response.status
    finally:
        connection.close()


def test_the_template_sidecar_refuses_a_body_over_max_body(sidecar) -> None:
    module, port = sidecar
    # Announced, never sent: the sidecar answers without waiting for it.
    assert _post(port, str(module.MAX_BODY + 1)) == 413
    assert _post(port, "-1") == 400


# -- C14: what reaches the startup script is data, never script text --------------


def _startup_script(template_dir: Path) -> str:
    text = (template_dir / "main.tf").read_text(encoding="utf-8")
    start = text.index("startup_script = <<-EOT")
    end = text.index("\n  EOT\n", start)
    return text[start:end]


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
def test_the_startup_script_takes_every_value_base64_encoded(
    template_dir: Path,
) -> None:
    """A display name, a branch, a URL or a secret is never Terraform-interpolated
    into the script as text: only a local's base64, inside single quotes."""
    import re

    script = _startup_script(template_dir)
    interpolations = re.findall(r"(.)\$\{([^}]*)\}(.)", script)
    assert interpolations
    for before, expression, after in interpolations:
        assert re.fullmatch(r"local\.[a-z_]+_b64", expression), expression
        assert (before, after) == ("'", "'"), expression


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
def test_a_hostile_display_name_and_branch_stay_inert(
    template_dir: Path, tmp_path: Path
) -> None:
    """The script's own decoding lines, run with values made to break out."""
    import base64
    import re
    import subprocess

    script = _startup_script(template_dir)
    marker = tmp_path / "pwned"
    hostile = {
        "git_author_name_b64": f'Ann $(touch {marker}) `touch {marker}` "; touch {marker}',
        "branch_b64": f"main;touch {marker}",
        "repo_url_b64": f"http://forge/x.git$(touch {marker})",
    }
    lines = re.findall(
        r'^\s*([A-Z_]+)="\$\(echo \'\$\{local\.([a-z0-9_]+)\}\' \| base64 -d\)"$',
        script,
        re.MULTILINE,
    )
    decoded = dict(lines)
    assert set(hostile) <= set(decoded.values())
    for variable, local in lines:
        if local not in hostile:
            continue
        value = base64.b64encode(hostile[local].encode()).decode()
        shell = f'{variable}="$(echo \'{value}\' | base64 -d)"; printf %s "${variable}"'
        out = subprocess.run(
            ["sh", "-c", shell], capture_output=True, text=True, check=True
        )
        assert out.stdout == hostile[local]
    assert not marker.exists()


# -- C4: the workspace's git asks Nexus for a short-lived token ----------------------


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
def test_the_workspace_clones_through_its_git_credential_helper(
    template_dir: Path,
) -> None:
    script = _startup_script(template_dir)
    assert "git config --global credential.helper" in script
    assert "/api/coding-environments/git-credential" in script
    assert "Authorization: Bearer $ABI_TOKEN" in script
    text = (template_dir / "main.tf").read_text(encoding="utf-8")
    assert "embedded scoped token" not in text
