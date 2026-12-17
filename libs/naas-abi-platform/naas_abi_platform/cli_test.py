from __future__ import annotations

import httpx
import pytest
from click.testing import CliRunner

from naas_abi_platform import cli


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/api/platform/storage/ls":
        return httpx.Response(200, json={"items": ["a.txt", "dir/b.bin"]})
    if path == "/api/platform/storage/download":
        return httpx.Response(200, content=b"remote-bytes")
    if path == "/api/platform/storage/upload":
        # echo back what the server would return; body was streamed here
        assert request.content == b"local-bytes"
        return httpx.Response(200, json={"ok": True, "path": request.url.params.get("path")})
    return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> CliRunner:
    monkeypatch.setenv("ABI_API_BASE", "http://abi:9879")
    monkeypatch.setenv("ABI_TOKEN", "tok")
    monkeypatch.setattr(cli, "_TEST_TRANSPORT", httpx.MockTransport(_handler))
    return CliRunner()


def test_ls(runner: CliRunner) -> None:
    res = runner.invoke(cli.main, ["storage", "ls"])
    assert res.exit_code == 0, res.output
    assert "a.txt" in res.output
    assert "dir/b.bin" in res.output


def test_cp_download(runner: CliRunner, tmp_path) -> None:
    dst = tmp_path / "out.bin"
    res = runner.invoke(cli.main, ["storage", "cp", "remote:x.bin", str(dst)])
    assert res.exit_code == 0, res.output
    assert dst.read_bytes() == b"remote-bytes"


def test_cp_upload(runner: CliRunner, tmp_path) -> None:
    src = tmp_path / "in.bin"
    src.write_bytes(b"local-bytes")
    res = runner.invoke(cli.main, ["storage", "cp", str(src), "remote:up/in.bin"])
    assert res.exit_code == 0, res.output
    assert "uploaded" in res.output


def test_cp_requires_exactly_one_remote(runner: CliRunner) -> None:
    res = runner.invoke(cli.main, ["storage", "cp", "a.txt", "b.txt"])
    assert res.exit_code != 0
    assert "remote:" in res.output


def test_root_flag_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["root"] = request.url.params.get("root")
        return httpx.Response(200, json={"items": ["users/u1/x"]})

    monkeypatch.setenv("ABI_API_BASE", "http://abi:9879")
    monkeypatch.setenv("ABI_TOKEN", "tok")
    monkeypatch.setattr(cli, "_TEST_TRANSPORT", httpx.MockTransport(handler))

    # with --root the flag is forwarded
    res = CliRunner().invoke(cli.main, ["storage", "ls", "--root"])
    assert res.exit_code == 0, res.output
    assert seen["root"] == "true"

    # without it, the param is absent (default per-user scope)
    seen.clear()
    res = CliRunner().invoke(cli.main, ["storage", "ls"])
    assert res.exit_code == 0, res.output
    assert seen.get("root") is None


def test_missing_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ABI_API_BASE", raising=False)
    monkeypatch.delenv("ABI_TOKEN", raising=False)
    res = CliRunner().invoke(cli.main, ["storage", "ls"])
    assert res.exit_code != 0
    assert "ABI_API_BASE" in res.output


def test_the_readme_says_root_is_for_platform_admins_only() -> None:
    """The server refuses ``root`` to everyone but a platform admin
    (``nexus:ReadRootStorage`` / ``nexus:WriteRootStorage``, tested in the Nexus
    platform routes): the README must not tell a reader it is open."""
    from pathlib import Path

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "ungated" not in readme
    assert "ReadRootStorage" in readme and "WriteRootStorage" in readme
    assert "403" in readme
