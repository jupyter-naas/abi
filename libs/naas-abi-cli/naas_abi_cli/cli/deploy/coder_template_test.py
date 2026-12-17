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
    assert 'git config --global --add "credential.$FORGE_BASE.helper"' in script
    assert "/api/coding-environments/git-credential" in script
    assert "Authorization: Bearer $ABI_TOKEN" in script
    text = (template_dir / "main.tf").read_text(encoding="utf-8")
    assert "embedded scoped token" not in text


def _rendered_script(template_dir: Path, values: dict[str, str]) -> str:
    """The startup script as Terraform renders it (dedented, the locals'
    base64 written in)."""
    import base64
    import re
    import textwrap

    text = (template_dir / "main.tf").read_text(encoding="utf-8")
    start = text.index("startup_script = <<-EOT\n") + len("startup_script = <<-EOT\n")
    end = text.index("\n  EOT\n", start)
    body = textwrap.dedent(text[start:end])
    return re.sub(
        r"\$\{local\.([a-z0-9_]+)\}",
        lambda m: base64.b64encode(values.get(m.group(1), "").encode()).decode(),
        body,
    )


def _helper(template_dir: Path) -> str:
    body = _rendered_script(template_dir, {})
    start = body.index("<<'HELPER'\n") + len("<<'HELPER'\n")
    return body[start : body.index("\nHELPER\n", start)] + "\n"


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
def test_the_credential_helper_answers_the_forge_alone(
    template_dir: Path, tmp_path: Path
) -> None:
    """A clone of another host (a URL of the person's, a submodule) never gets
    the forge token: git asks the helper for the forge's URL only, and the
    helper checks the host git names."""
    import os
    import subprocess

    script = _startup_script(template_dir)
    assert "git config --global credential.helper " not in script
    assert "--unset-all credential.helper" in script
    helper = tmp_path / "helper.sh"
    helper.write_text(_helper(template_dir))
    stub = tmp_path / "bin"
    stub.mkdir()
    calls = tmp_path / "calls"
    (stub / "curl").write_text(
        f'#!/bin/sh\necho "$*" >> {calls}\nprintf "username=u-x\\npassword=tok\\n"\n'
    )
    (stub / "curl").chmod(0o755)
    env = {
        "PATH": f"{stub}:{os.environ['PATH']}",
        "ABI_TOKEN": "abi_pk_x",
        "ABI_API_BASE": "http://abi:9879",
    }

    def ask(host: str) -> str:
        return subprocess.run(
            ["sh", str(helper), "forgejo:3000", "get"],
            input=f"protocol=https\nhost={host}\n\n",
            capture_output=True,
            text=True,
            env=env,
            check=True,
        ).stdout

    assert ask("attacker.example") == ""
    assert ask("forgejo:3000.attacker.example") == ""
    assert not calls.exists()
    assert ask("forgejo:3000") == "username=u-x\npassword=tok\n"
    assert "/api/coding-environments/git-credential" in calls.read_text()


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
@pytest.mark.parametrize(
    "repo_url",
    [
        "http://forgejo:3000/abi/monorepo.git",
        # A workspace of before: Coder kept the clone URL with the token in it.
        "http://u-old:tok-of-before@forgejo:3000/abi/monorepo.git",
    ],
)
def test_the_helper_is_registered_for_the_url_the_workspace_clones(
    template_dir: Path, tmp_path: Path, repo_url: str
) -> None:
    """The rendered lines that register the helper, run with stub git."""
    import os
    import subprocess

    body = _rendered_script(template_dir, {"repo_url_b64": repo_url})
    lines = body.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("REPO_URL="))
    register = next(
        (
            i
            for i, line in enumerate(lines)
            if line.strip().startswith(
                'git config --global --add "credential.$FORGE_BASE.helper" "$HOME'
            )
        ),
        None,
    )
    assert register is not None, "the helper is registered for the forge's URL"
    last = next(i for i in range(register, len(lines)) if lines[i].strip() == "fi")
    block = lines[first : last + 1]
    stub = tmp_path / "bin"
    stub.mkdir()
    calls = tmp_path / "calls"
    (stub / "git").write_text(
        f'#!/bin/sh\nprintf "%s|" "$@" >> {calls}\necho >> {calls}\n'
    )
    (stub / "git").chmod(0o755)
    env = {"PATH": f"{stub}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    subprocess.run(["sh", "-c", "\n".join(block)], env=env, check=True, timeout=10)
    recorded = calls.read_text().splitlines()
    added = [line for line in recorded if line.startswith("config|--global|--add|")]
    # git's cache first (one token for many operations), then the helper.
    assert added == [
        "config|--global|--add|credential.http://forgejo:3000.helper|cache --timeout=3600|",
        (
            "config|--global|--add|credential.http://forgejo:3000.helper|"
            f"{tmp_path}/.abi-git-credential forgejo:3000|"
        ),
    ]
    assert "tok-of-before" not in calls.read_text()


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
def test_a_checkout_of_before_moves_to_the_url_with_no_credential(
    template_dir: Path,
) -> None:
    """A checkout cloned before keeps the token-bearing URL in its origin, and
    git never asks the helper for a URL that carries a credential."""
    script = _startup_script(template_dir)
    assert 'git -C "$HOME/project" remote set-url origin "$REPO_URL"' in script


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
def test_the_persons_own_credential_helpers_stay(template_dir: Path) -> None:
    script = _startup_script(template_dir)
    assert (
        "git config --global --unset-all credential.helper '\\.abi-git-credential'"
        in script
    )


@pytest.mark.parametrize("template_dir", TEMPLATE_DIRS, ids=IDS)
@pytest.mark.parametrize(
    "origin, moved",
    [
        ("http://u-x:tok@forgejo:3000/abi/monorepo.git", True),
        ("http://forgejo:3000/abi/monorepo.git", False),
        ("git@github.com:me/fork.git", False),
        ("ssh://git@github.com/me/fork.git", False),
    ],
)
def test_only_an_origin_with_a_credential_is_moved(
    template_dir: Path, tmp_path: Path, origin: str, moved: bool
) -> None:
    """The rendered lines for a checkout that exists, run with stub git: an
    origin the person set themselves is theirs."""
    import os
    import subprocess

    body = _rendered_script(
        template_dir,
        {"repo_url_b64": "http://u-old:tok-of-before@forgejo:3000/abi/monorepo.git"},
    )
    lines = body.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("REPO_URL="))
    start = next(
        i
        for i, line in enumerate(lines)
        if line.startswith('if [ -n "$REPO_URL" ] && [ -d "$HOME/project/.git" ]')
    )
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("elif"))
    # The clone URL as the script reads and cleans it, then the moving of origin.
    cleaned = next(
        i
        for i in range(first, start)
        if "sed -E" in lines[i] and "REPO_URL" in lines[i]
    )
    block = [lines[first], lines[cleaned], *lines[start:end], "fi"]
    (tmp_path / "project" / ".git").mkdir(parents=True)
    stub = tmp_path / "bin"
    stub.mkdir()
    calls = tmp_path / "calls"
    (stub / "git").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {calls}\n'
        f'case "$*" in *"get-url origin"*) echo "{origin}" ;; esac\n'
    )
    (stub / "git").chmod(0o755)
    env = {"PATH": f"{stub}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    subprocess.run(["sh", "-c", "\n".join(block)], env=env, check=True, timeout=10)
    set_url = [c for c in calls.read_text().splitlines() if "set-url" in c]
    assert bool(set_url) is moved
    assert all(c.endswith("http://forgejo:3000/abi/monorepo.git") for c in set_url)
