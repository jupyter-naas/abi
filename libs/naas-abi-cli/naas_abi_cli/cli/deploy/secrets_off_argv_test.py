"""Secrets stay off the command line of the stacks' scripts (#915, Hn4).

A process's arguments are public on its host: `ps` shows them to every user,
and a container's processes are processes of the host. Fuseki's health check,
its compaction sidecar and the backup scripts hand the admin password to curl
through its config on stdin (`-K -`), never `-u admin:<password>`.

Each script runs here with a stand-in curl that records its arguments and its
stdin.
"""

from __future__ import annotations

import base64
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from naas_abi_cli.cli.deploy.local import setup_local_deploy

REPO = Path(__file__).resolve().parents[5]
TEMPLATES = Path(__file__).resolve().parent / "templates"
PASSWORD = "pw-of-the-test-0123456789"

FAKE_CURL = """#!/bin/sh
n=$(ls "$CURL_LOG" | wc -l)
printf '%s\\n' "$@" > "$CURL_LOG/$n.args"
cat > "$CURL_LOG/$n.stdin"
case "$*" in
  *'/$/tasks/'*) echo '{"finished": "2026-11-30", "success": true}' ;;
  *POST*) echo '{"taskId": "7"}' ;;
esac
"""


@pytest.fixture
def curl(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "curl-log"
    log.mkdir()
    fake = bin_dir / "curl"
    fake.write_text(FAKE_CURL, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return {"bin": bin_dir, "log": log}


def _env(curl: dict[str, Path], **values: str) -> dict[str, str]:
    return {
        **os.environ,
        "PATH": f"{curl['bin']}{os.pathsep}{os.environ['PATH']}",
        "CURL_LOG": str(curl["log"]),
        **values,
    }


def _calls(curl: dict[str, Path]) -> list[tuple[list[str], str]]:
    calls = []
    for args in sorted(curl["log"].glob("*.args"), key=lambda p: int(p.stem)):
        stdin = args.with_suffix(".stdin")
        calls.append(
            (
                args.read_text(encoding="utf-8").splitlines(),
                stdin.read_text(encoding="utf-8") if stdin.exists() else "",
            )
        )
    return calls


def _assert_password_on_stdin_only(calls: list[tuple[list[str], str]]) -> None:
    assert calls
    expected = base64.b64encode(f"admin:{PASSWORD}".encode()).decode()
    for args, stdin in calls:
        assert not any(PASSWORD in arg for arg in args), args
        assert not any(expected in arg for arg in args), args
        assert ["-K", "-"] == args[args.index("-K") : args.index("-K") + 2], args
        header = re.search(r'header = "Authorization: Basic ([^"]+)"', stdin)
        assert header is not None, stdin
        assert base64.b64decode(header.group(1)).decode() == f"admin:{PASSWORD}"


# ----------------------------------------------------------- the stacks


@pytest.fixture(scope="module")
def stacks(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    tmp = tmp_path_factory.mktemp("stacks")
    project = tmp / "demo"
    project.mkdir()
    setup_local_deploy(str(project), base_domain="localhost", nats=True)
    from naas_abi_cli.cli.deploy.supply_chain_test import _dokploy

    dokploy = _dokploy(tmp, "dokploy-demo")
    return {
        "local": yaml.safe_load((project / "docker-compose.yml").read_text()),
        "dokploy": yaml.safe_load((dokploy / "docker-compose.dokploy.yml").read_text()),
        "root": yaml.safe_load((REPO / "docker-compose.yml").read_text()),
    }


def _shell(command: list[str] | str) -> str:
    """A compose command or health check as the container's shell runs it."""
    if isinstance(command, list):
        if command[0] == "CMD-SHELL" or command[:1] == ["-c"]:
            command = command[1]
    assert isinstance(command, str), command
    # Compose turns `$$` into `$` before the shell runs it.
    return command.replace("$$", "$")


@pytest.mark.parametrize("stack", ["local", "dokploy", "root"])
def test_the_fuseki_health_check_keeps_its_password_off_the_command_line(
    stacks: dict, stack: str, curl: dict[str, Path]
) -> None:
    check = _shell(stacks[stack]["services"]["fuseki"]["healthcheck"]["test"])
    result = subprocess.run(
        ["sh", "-c", check],
        env=_env(curl, ADMIN_PASSWORD=PASSWORD),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    _assert_password_on_stdin_only(_calls(curl))


@pytest.mark.parametrize("stack", ["local", "dokploy"])
def test_the_fuseki_compaction_keeps_its_password_off_the_command_line(
    stacks: dict, stack: str, curl: dict[str, Path], tmp_path: Path
) -> None:
    command = stacks[stack]["services"]["fuseki-compact"]["command"]
    if isinstance(command, str):  # `-c '<script>'`
        command = ["-c", command.split(" ", 1)[1].strip()[1:-1]]
    script = _shell(command)
    # One round of the loop: the stand-in sleep stops it the second time.
    sleep = curl["bin"] / "sleep"
    sleep.write_text(
        '#!/bin/sh\n[ -f "$CURL_LOG/../slept" ] && kill "$PPID"\n'
        ': > "$CURL_LOG/../slept"\n',
        encoding="utf-8",
    )
    sleep.chmod(sleep.stat().st_mode | stat.S_IEXEC)
    subprocess.run(
        ["sh", "-c", script],
        env=_env(curl, ADMIN_PASSWORD=PASSWORD, COMPACT_INTERVAL_SECONDS="0"),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=20,
        check=False,
    )
    _assert_password_on_stdin_only(_calls(curl))


@pytest.mark.parametrize(
    "script",
    [
        REPO / "scripts/fuseki_backup.sh",
        TEMPLATES / "local/docker/fuseki/backup.sh",
    ],
)
def test_the_fuseki_backup_keeps_its_password_off_the_command_line(
    script: Path, curl: dict[str, Path]
) -> None:
    result = subprocess.run(
        ["bash", str(script), "--compact"],
        env=_env(curl, FUSEKI_ADMIN_PASSWORD=PASSWORD),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = _calls(curl)
    # Backup and compaction, each triggered and polled.
    assert len(calls) == 4
    _assert_password_on_stdin_only(calls)


# ------------------------------------------------- the coding bootstrap

BOOTSTRAP = TEMPLATES / "coding/docker/bootstrap-coding.sh"
CODING_SECRETS = {
    "CODER_ADMIN_PASSWORD": "coder-password-of-the-test",
    "FORGEJO_ADMIN_PASSWORD": "forgejo-password-of-the-test",
    "FORGEJO_RUNNER_REGISTRATION_TOKEN": "0123456789abcdef0123456789abcdef01234567",
}
SESSION = "coder-session-of-the-test"
CODER_KEY = "coderkey-of-the-test"
FORGEJO_TOKEN = "fedcba9876543210fedcba9876543210fedcba98"
RANDOM_PASSWORD = "Random-0f-the-test"

# Records each call's arguments and stdin; answers as Coder, Forgejo and the
# Docker CLI would. FAIL_CREATE: Forgejo's admin exists; FAIL_PATCH: Forgejo
# does not answer the API call that sets its password.
CODING_STUB = """#!/bin/sh
n=$(ls "$CALL_LOG" | wc -l)
printf '%s\\n' "$(basename "$0")" "$@" > "$CALL_LOG/$n.args"
# stdin, then the curl config file `-K <file>` names (it is gone after).
config=""; previous=""
for argument in "$@"; do
  [ "$previous" = "-K" ] && [ "$argument" != "-" ] && config="$argument"
  previous="$argument"
done
{ cat; [ -n "$config" ] && cat "$config"; } > "$CALL_LOG/$n.stdin"
case "$(basename "$0") $*" in
  "docker inspect"*) echo '[{"Config":{"Labels":{"com.docker.compose.project":"acme"}}}]' ;;
  "docker ps"*) echo c0ffee ;;
  *"admin user create"*)
    if [ -n "$FAIL_CREATE" ]; then echo "user already exists [name: abi-admin]"; exit 1; fi
    echo "generated random password is '__RANDOM__'"
    echo "New user 'abi-admin' has been successfully created!" ;;
  *"generate-access-token"*) echo "__FORGEJO_TOKEN__" ;;
  *"/users/login"*) echo '{"session_token": "__SESSION__"}' ;;
  *"/keys/tokens"*) echo '{"key": "__CODER_KEY__"}' ;;
  *"/tokens?limit"*)
    [ -n "$TOKEN_SCOPES" ] && printf '[{"token_last_eight":"%s","scopes":["%s"]}]' "$TOKEN_LAST8" "$TOKEN_SCOPES" ;;
  *PATCH*) [ -n "$FAIL_PATCH" ] && exit 22 ;;
esac
exit 0
"""

Calls = list[tuple[list[str], str]]


def _bootstrap(tmp_path: Path, run: str, **env: str) -> Calls:
    """Run bootstrap-coding.sh once against the stand-ins: its calls."""
    bin_dir = tmp_path / "bin"
    if not bin_dir.exists():
        bin_dir.mkdir()
        stub = (
            CODING_STUB.replace("__RANDOM__", RANDOM_PASSWORD)
            .replace("__FORGEJO_TOKEN__", FORGEJO_TOKEN)
            .replace("__SESSION__", SESSION)
            .replace("__CODER_KEY__", CODER_KEY)
        )
        for name in ("docker", "curl"):
            (bin_dir / name).write_text(stub, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
    log = tmp_path / f"calls-{run}"
    log.mkdir()
    result = subprocess.run(
        ["sh", str(BOOTSTRAP)],
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "CALL_LOG": str(log),
            "HOSTNAME": "coding-init",
            "CODING_SECRETS_FILE": str(tmp_path / "coding.env"),
            "CODER_ADMIN_EMAIL": "ops@acme.dev",
            "FORGEJO_ADMIN_USERNAME": "abi-admin",
            "FORGEJO_ADMIN_EMAIL": "ops@acme.dev",
            **CODING_SECRETS,
            **env,
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls: Calls = []
    for recorded in sorted(log.glob("*.args"), key=lambda path: int(path.stem)):
        calls.append(
            (
                recorded.read_text(encoding="utf-8").splitlines(),
                recorded.with_suffix(".stdin").read_text(encoding="utf-8"),
            )
        )
    return calls


def _password_set(calls: Calls) -> list[str]:
    """The stdin of each API call that sets the Forgejo admin's password."""
    return [
        stdin
        for args, stdin in calls
        if "PATCH" in args and args[-1].endswith("/api/v1/admin/users/abi-admin")
    ]


def test_the_coding_bootstrap_keeps_every_secret_off_the_command_line(
    tmp_path: Path,
) -> None:
    calls = _bootstrap(tmp_path, "first")

    secrets = [
        *CODING_SECRETS.values(),
        SESSION,
        CODER_KEY,
        FORGEJO_TOKEN,
        RANDOM_PASSWORD,
    ]
    for args, _ in calls:
        for secret in secrets:
            assert not any(secret in arg for arg in args), (secret, args)
    stdins = "\n".join(stdin for _, stdin in calls)
    # Each secret went somewhere: on stdin, as curl config or a body.
    assert CODING_SECRETS["CODER_ADMIN_PASSWORD"] in stdins
    assert CODING_SECRETS["FORGEJO_ADMIN_PASSWORD"] in stdins
    assert CODING_SECRETS["FORGEJO_RUNNER_REGISTRATION_TOKEN"] in stdins
    assert f"Coder-Session-Token: {SESSION}" in stdins
    assert f"Authorization: token {FORGEJO_TOKEN}" in stdins
    tokens = (tmp_path / "coding.env").read_text(encoding="utf-8")
    assert f"CODER_ADMIN_TOKEN={CODER_KEY}" in tokens
    assert f"FORGEJO_ADMIN_TOKEN={FORGEJO_TOKEN}" in tokens


def test_the_coder_token_renewal_keeps_every_secret_off_the_command_line(
    tmp_path: Path,
) -> None:
    """`coding-token-renew`: the loop reads the stored token's end, logs in and
    mints a new one, with no token, session or password in an argument. An
    invalid interval ends the loop after one renewal."""
    stored = "storedkey1-of-the-test"
    (tmp_path / "coding.env").write_text(
        f"CODER_ADMIN_TOKEN={stored}\n", encoding="utf-8"
    )
    calls = _bootstrap(
        tmp_path, "renew", CODING_RENEW_LOOP="1", CODING_RENEW_INTERVAL="never"
    )

    secrets = [CODING_SECRETS["CODER_ADMIN_PASSWORD"], SESSION, CODER_KEY, stored]
    for args, _ in calls:
        for secret in secrets:
            assert not any(secret in arg for arg in args), (secret, args)
    stdins = "\n".join(stdin for _, stdin in calls)
    assert f"Coder-Session-Token: {stored}" in stdins  # the end of the stored token
    assert f"Coder-Session-Token: {SESSION}" in stdins  # the mint
    assert CODING_SECRETS["CODER_ADMIN_PASSWORD"] in stdins  # the login
    # The renewal alone: no Docker, no Forgejo.
    assert not [args for args, _ in calls if args[0] == "docker"]
    tokens = (tmp_path / "coding.env").read_text(encoding="utf-8")
    assert f"CODER_ADMIN_TOKEN={CODER_KEY}" in tokens


OPERATOR_TOKEN = "0123456789abcdef0123456789abcdefaabbccdd"


@pytest.mark.parametrize("listed, replaced", [("", False), ("write:repository", False), ("all", True)])
def test_an_admin_token_the_script_did_not_mint_stays(
    tmp_path: Path, listed: str, replaced: bool
) -> None:
    """A FORGEJO_ADMIN_TOKEN with no scopes line beside it is replaced only
    when Forgejo lists it with scope ``all`` (an older bootstrap's): an
    operator's own token stays, and so does one Forgejo does not describe."""
    (tmp_path / "coding.env").write_text(
        f"FORGEJO_ADMIN_TOKEN={OPERATOR_TOKEN}\n", encoding="utf-8"
    )
    calls = _bootstrap(
        tmp_path, "operator", TOKEN_SCOPES=listed, TOKEN_LAST8=OPERATOR_TOKEN[-8:]
    )
    for args, _ in calls:
        assert not any(OPERATOR_TOKEN in arg for arg in args), args
        assert not any(CODING_SECRETS["FORGEJO_ADMIN_PASSWORD"] in arg for arg in args), args
    tokens = (tmp_path / "coding.env").read_text(encoding="utf-8")
    assert (f"FORGEJO_ADMIN_TOKEN={FORGEJO_TOKEN}" in tokens) is replaced
    assert (f"FORGEJO_ADMIN_TOKEN={OPERATOR_TOKEN}" in tokens) is not replaced


def test_the_forgejo_admin_gets_its_password_once(tmp_path: Path) -> None:
    """The admin, made with a random password, gets FORGEJO_ADMIN_PASSWORD
    through the API as the admin token; a later start leaves it as it is."""
    (body,) = _password_set(_bootstrap(tmp_path, "first"))
    assert f"Authorization: token {FORGEJO_TOKEN}" in body
    assert CODING_SECRETS["FORGEJO_ADMIN_PASSWORD"] in body
    assert "FORGEJO_ADMIN_PASSWORD_SET=1" in (tmp_path / "coding.env").read_text()

    assert _password_set(_bootstrap(tmp_path, "second", FAIL_CREATE="1")) == []


def test_an_existing_forgejo_admin_gets_the_password_of_the_stack(
    tmp_path: Path,
) -> None:
    """A stack whose admin exists (made by an older bootstrap, or a run that
    stopped before the password) sets FORGEJO_ADMIN_PASSWORD all the same."""
    (body,) = _password_set(_bootstrap(tmp_path, "first", FAIL_CREATE="1"))
    assert CODING_SECRETS["FORGEJO_ADMIN_PASSWORD"] in body
    assert "FORGEJO_ADMIN_PASSWORD_SET=1" in (tmp_path / "coding.env").read_text()


def test_a_password_forgejo_did_not_take_is_set_at_the_next_start(
    tmp_path: Path,
) -> None:
    _bootstrap(tmp_path, "first", FAIL_PATCH="1")
    assert "FORGEJO_ADMIN_PASSWORD_SET" not in (tmp_path / "coding.env").read_text()

    (body,) = _password_set(_bootstrap(tmp_path, "second", FAIL_CREATE="1"))
    assert CODING_SECRETS["FORGEJO_ADMIN_PASSWORD"] in body
    assert "FORGEJO_ADMIN_PASSWORD_SET=1" in (tmp_path / "coding.env").read_text()


def test_a_strict_bootstrap_fails_while_the_forgejo_password_is_not_set(
    tmp_path: Path,
) -> None:
    """Dokploy runs it strict: the deploy fails visibly, a redeploy retries."""
    try:
        _bootstrap(tmp_path, "first", FAIL_PATCH="1", CODING_INIT_STRICT="1")
    except AssertionError as error:
        assert "FORGEJO_ADMIN_PASSWORD" in str(error)
    else:
        raise AssertionError("a strict run without the admin password succeeded")


def test_the_coding_bootstrap_pushes_the_template_with_the_token_by_name() -> None:
    script = BOOTSTRAP.read_text(encoding="utf-8")
    assert '-e CODER_SESSION_TOKEN="$CODER_TOK"' not in script
    assert re.search(
        r'CODER_SESSION_TOKEN="\$CODER_TOK" docker exec -e CODER_SESSION_TOKEN ', script
    )
