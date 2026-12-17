import os
import stat
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from naas_abi_cli.cli import bootstrap


@pytest.fixture(autouse=True)
def _own_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Each test has its own list of trusted projects."""
    config = tmp_path / "config-home"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    return config


def test_find_abi_project_root_from_nested_folder(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    nested_path = project_root / "src" / "pkg"
    nested_path.mkdir(parents=True)
    (project_root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["naas-abi-cli"]\n',
        encoding="utf-8",
    )

    resolved_root = bootstrap.find_abi_project_root(nested_path)

    assert resolved_root == project_root


def test_find_abi_project_root_returns_none_for_non_abi_project(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    nested_path = project_root / "src"
    nested_path.mkdir(parents=True)
    (project_root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["requests"]\n',
        encoding="utf-8",
    )

    resolved_root = bootstrap.find_abi_project_root(nested_path)

    assert resolved_root is None


def test_maybe_rerun_in_project_context_skips_when_guard_env_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(bootstrap.REEXEC_ENV_VAR, "true")

    assert bootstrap.maybe_rerun_in_project_context(["config", "validate"]) is False


def test_maybe_rerun_in_project_context_executes_uv_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path / "project"
    nested_path = project_root / "src" / "feature"
    nested_path.mkdir(parents=True)
    (project_root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["naas-abi-core"]\n',
        encoding="utf-8",
    )

    called: dict[str, object] = {}
    info: dict[str, object] = {}

    def _fake_run(*args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        called["arguments"] = args[0]
        called["cwd"] = kwargs["cwd"]
        called["check"] = kwargs["check"]
        called["env"] = kwargs["env"]

    monkeypatch.delenv(bootstrap.REEXEC_ENV_VAR, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    monkeypatch.setattr(bootstrap.sys, "argv", ["abi"])
    bootstrap.trust_project(project_root)
    monkeypatch.setattr(bootstrap, "find_abi_project_root", lambda: project_root)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: nested_path)
    monkeypatch.setattr(bootstrap, "_get_system_cli_version", lambda: "1.0.0")
    monkeypatch.setattr(bootstrap, "_get_project_cli_version", lambda _: "1.1.0")
    monkeypatch.setattr(
        bootstrap,
        "_show_rerun_info",
        lambda root, system, project: info.update(
            {"root": root, "system": system, "project": project}
        ),
    )
    monkeypatch.setattr(bootstrap.subprocess, "run", _fake_run)

    result = bootstrap.maybe_rerun_in_project_context(["module", "list"])

    assert result is True
    assert called["arguments"] == [
        "uv",
        "run",
        "--project",
        str(project_root),
        "--active",
        "abi",
        "module",
        "list",
    ]
    assert called["cwd"] == str(nested_path)
    assert called["check"] is True
    env = called["env"]
    assert isinstance(env, dict)
    assert env[bootstrap.REEXEC_ENV_VAR] == "true"
    assert info == {"root": project_root, "system": "1.0.0", "project": "1.1.0"}


def test_maybe_rerun_in_project_context_falls_back_when_uv_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir(parents=True)
    (project_root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["naas-abi-cli"]\n',
        encoding="utf-8",
    )

    def _missing_uv(*args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        raise FileNotFoundError("uv not found")

    monkeypatch.delenv(bootstrap.REEXEC_ENV_VAR, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    monkeypatch.setattr(bootstrap.sys, "argv", ["abi"])
    bootstrap.trust_project(project_root)
    monkeypatch.setattr(bootstrap, "find_abi_project_root", lambda: project_root)
    monkeypatch.setattr(bootstrap, "_get_system_cli_version", lambda: "1.0.0")
    monkeypatch.setattr(bootstrap, "_get_project_cli_version", lambda _: "1.1.0")
    monkeypatch.setattr(bootstrap, "_show_rerun_info", lambda *_: None)
    monkeypatch.setattr(bootstrap.subprocess, "run", _missing_uv)

    assert bootstrap.maybe_rerun_in_project_context(["config", "validate"]) is False


def test_maybe_rerun_in_project_context_propagates_reexec_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir(parents=True)
    (project_root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["naas-abi-cli"]\n',
        encoding="utf-8",
    )

    def _failing_uv(*args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        raise subprocess.CalledProcessError(returncode=4, cmd=["uv"])

    monkeypatch.delenv(bootstrap.REEXEC_ENV_VAR, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    monkeypatch.setattr(bootstrap.sys, "argv", ["abi"])
    bootstrap.trust_project(project_root)
    monkeypatch.setattr(bootstrap, "find_abi_project_root", lambda: project_root)
    monkeypatch.setattr(bootstrap, "_get_system_cli_version", lambda: "1.0.0")
    monkeypatch.setattr(bootstrap, "_get_project_cli_version", lambda _: "1.1.0")
    monkeypatch.setattr(bootstrap, "_show_rerun_info", lambda *_: None)
    monkeypatch.setattr(bootstrap.subprocess, "run", _failing_uv)

    with pytest.raises(SystemExit, match="4") as error:
        bootstrap.maybe_rerun_in_project_context(["config", "validate"])

    assert error.value.code == 4


def test_the_rerun_notice_goes_to_stderr_not_into_captured_output(capsys) -> None:
    from pathlib import Path

    from naas_abi_cli.cli import bootstrap

    bootstrap._show_rerun_info(Path("/p"), "1.0", "1.0")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Re-running" in captured.err


# ------------------------------------------- #915 (Hn11): trusted projects only


def _project(root: Path, pyproject: str) -> Path:
    root.mkdir(parents=True)
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return root


def _no_pytest_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bootstrap.REEXEC_ENV_VAR, raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    monkeypatch.setattr(bootstrap.sys, "argv", ["abi"])


def test_a_uv_project_with_sources_is_no_abi_project(tmp_path: Path) -> None:
    """Any uv workspace has `[tool.uv.sources]`: it says nothing about abi."""
    root = _project(
        tmp_path / "other",
        '[project]\nname = "other"\ndependencies = ["requests"]\n'
        '[tool.uv.sources]\nrequests = { path = "vendor/requests" }\n',
    )
    assert bootstrap.find_abi_project_root(root) is None


def test_an_untrusted_project_never_runs_its_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A cloned repository that names naas-abi-cli: `abi --help` inside it
    runs no `uv run --project` there (that installs and runs its code)."""
    root = _project(
        tmp_path / "cloned",
        '[project]\nname = "cloned"\ndependencies = ["naas-abi-cli"]\n',
    )
    _no_pytest_guard(monkeypatch)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: root)
    ran: list = []
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: ran.append(a))

    assert bootstrap.maybe_rerun_in_project_context(["--help"]) is False

    assert ran == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"abi trust {root}" in captured.err


def test_a_trusted_project_runs_its_own_abi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(
        tmp_path / "mine",
        '[project]\nname = "mine"\ndependencies = ["naas-abi-cli"]\n',
    )
    bootstrap.trust_project(root)
    _no_pytest_guard(monkeypatch)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: root / "src")
    (root / "src").mkdir()
    commands: list[list[str]] = []

    def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="1.0\n")

    monkeypatch.setattr(bootstrap.subprocess, "run", run)
    monkeypatch.setattr(bootstrap, "_show_rerun_info", lambda *_: None)

    assert bootstrap.maybe_rerun_in_project_context(["module", "list"]) is True
    assert commands[-1][:4] == ["uv", "run", "--project", str(root)]


def test_trust_is_kept_per_user_and_by_resolved_path(
    tmp_path: Path, _own_config: Path
) -> None:
    root = _project(tmp_path / "mine", '[project]\nname = "mine"\n')
    link = tmp_path / "link"
    link.symlink_to(root)
    assert not bootstrap.is_trusted_project(root)

    bootstrap.trust_project(link)
    bootstrap.trust_project(root)

    assert bootstrap.is_trusted_project(root)
    trusted = bootstrap.trusted_projects_file()
    assert trusted.parent.parent == _own_config
    assert trusted.read_text(encoding="utf-8").splitlines() == [str(root.resolve())]
    assert stat.S_IMODE(os.stat(trusted).st_mode) == 0o600
    assert not bootstrap.is_trusted_project(tmp_path / "mine-other")

    assert bootstrap.untrust_project(root) is True
    assert not bootstrap.is_trusted_project(root)


def test_abi_trust_records_the_project_of_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi_cli.cli import _main

    root = _project(
        tmp_path / "mine",
        '[project]\nname = "mine"\ndependencies = ["naas-abi-cli"]\n',
    )
    (root / "src").mkdir()
    monkeypatch.chdir(root / "src")

    result = CliRunner().invoke(_main, ["trust"])
    assert result.exit_code == 0, result.output
    assert bootstrap.is_trusted_project(root)

    result = CliRunner().invoke(_main, ["trust", "--remove"])
    assert result.exit_code == 0, result.output
    assert not bootstrap.is_trusted_project(root)


def test_abi_trust_refuses_a_folder_without_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi_cli.cli import _main

    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(_main, ["trust"])
    assert result.exit_code != 0
    assert "no ABI project" in result.output


def test_the_projects_own_environment_runs_on_without_a_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """`uv run abi` in an untrusted checkout already runs the project's own
    abi: nothing to re-run, nothing to say."""
    root = _project(
        tmp_path / "checkout",
        '[project]\nname = "checkout"\ndependencies = ["naas-abi-core"]\n',
    )
    _no_pytest_guard(monkeypatch)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: root)
    monkeypatch.setattr(bootstrap.sys, "prefix", str(root / ".venv"))
    ran: list = []
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: ran.append(a))

    assert bootstrap.maybe_rerun_in_project_context(["dev", "status"]) is False
    assert ran == []
    assert capsys.readouterr().err == ""


def test_abi_trust_itself_runs_without_the_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    root = _project(
        tmp_path / "cloned",
        '[project]\nname = "cloned"\ndependencies = ["naas-abi-cli"]\n',
    )
    _no_pytest_guard(monkeypatch)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: root)
    ran: list = []
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: ran.append(a))

    assert bootstrap.maybe_rerun_in_project_context(["trust"]) is False
    assert ran == []
    assert capsys.readouterr().err == ""


def test_a_package_of_the_workspace_runs_on_in_the_workspace_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """`uv run abi` in `libs/<package>/` of a uv workspace: the running
    environment is the workspace's (`<root>/.venv`), above the package."""
    workspace = _project(
        tmp_path / "repo",
        '[project]\nname = "repo"\n[tool.uv.workspace]\nmembers = ["libs/*"]\n',
    )
    package = _project(
        workspace / "libs" / "core",
        '[project]\nname = "naas-abi-core"\ndependencies = []\n',
    )
    _no_pytest_guard(monkeypatch)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: package)
    monkeypatch.setattr(bootstrap.sys, "prefix", str(workspace / ".venv"))
    ran: list = []
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: ran.append(a))

    assert bootstrap.maybe_rerun_in_project_context(["dev", "status"]) is False
    assert ran == []
    assert capsys.readouterr().err == ""


def test_an_environment_above_a_project_that_is_no_workspace_is_not_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A `~/.venv` above a cloned repository is not that repository's."""
    root = _project(
        tmp_path / "cloned",
        '[project]\nname = "cloned"\ndependencies = ["naas-abi-cli"]\n',
    )
    _no_pytest_guard(monkeypatch)
    monkeypatch.setattr(bootstrap.Path, "cwd", lambda: root)
    monkeypatch.setattr(bootstrap.sys, "prefix", str(tmp_path / ".venv"))
    ran: list = []
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: ran.append(a))

    assert bootstrap.maybe_rerun_in_project_context(["--help"]) is False
    assert ran == []
    assert f"abi trust {root}" in capsys.readouterr().err
