import os
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import click

from .private_dir import private_directory, private_file

REEXEC_ENV_VAR = "LOCAL_UV_RAN"
# A project that depends on the framework. `[tool.uv.sources]` alone is no
# marker: every uv workspace with a local package has it.
ABI_PROJECT_MARKERS = (
    "naas-abi-cli",
    "naas-abi-core",
    "naas-abi-marketplace",
)


def trusted_projects_file() -> Path:
    """The projects whose own `abi` this user lets run: one resolved path per
    line, in the user's config folder (never in a project, which could list
    itself)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "naas-abi" / "trusted-projects"


def _trusted() -> list[str]:
    try:
        text = trusted_projects_file().read_text(encoding="utf-8")
    except OSError:
        return []
    return [line.strip() for line in text.splitlines() if line.strip()]


def _write_trusted(paths: list[str]) -> None:
    path = trusted_projects_file()
    private_directory(path.parent)
    private_file(path)
    path.write_text("".join(f"{entry}\n" for entry in paths), encoding="utf-8")


def is_trusted_project(project_root: Path) -> bool:
    return str(Path(project_root).resolve()) in _trusted()


def trust_project(project_root: Path) -> None:
    """Let `abi` run the project's own `abi` (``uv run --project``) there."""
    resolved = str(Path(project_root).resolve())
    trusted = _trusted()
    if resolved not in trusted:
        _write_trusted([*trusted, resolved])


def untrust_project(project_root: Path) -> bool:
    """Forget the project; True if it was trusted."""
    resolved = str(Path(project_root).resolve())
    trusted = _trusted()
    if resolved not in trusted:
        return False
    _write_trusted([entry for entry in trusted if entry != resolved])
    return True


def _is_abi_project(pyproject_path: Path) -> bool:
    try:
        pyproject_content = pyproject_path.read_text(encoding="utf-8").lower()
    except OSError:
        return False

    return any(marker in pyproject_content for marker in ABI_PROJECT_MARKERS)


def find_abi_project_root(start_path: Path | None = None) -> Path | None:
    current_path = (start_path or Path.cwd()).resolve()

    for candidate in (current_path, *current_path.parents):
        pyproject_path = candidate / "pyproject.toml"
        if pyproject_path.exists() and _is_abi_project(pyproject_path):
            return candidate

    return None


def _get_system_cli_version() -> str:
    try:
        return version("naas-abi-cli")
    except PackageNotFoundError:
        return "unknown"


def _get_project_cli_version(project_root: Path) -> str:
    command = [
        "uv",
        "run",
        "--project",
        str(project_root),
        "--active",
        "python",
        "-c",
        "from importlib.metadata import version; print(version('naas-abi-cli'))",
    ]

    try:
        result = subprocess.run(
            command,
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, REEXEC_ENV_VAR: "true"},
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return "unknown"

    project_version = result.stdout.strip()
    return project_version or "unknown"


def _show_rerun_info(
    project_root: Path, system_version: str, project_version: str
) -> None:
    # On stderr: stdout is the command's own output, which scripts capture
    # (`key=$(abi iam key create ...)`).
    click.secho(
        "[abi] ABI project detected. Re-running in local project environment.",
        fg="yellow",
        bold=True,
        err=True,
    )
    click.secho(
        f"      project: {project_root}",
        fg="bright_yellow",
        err=True,
    )
    click.secho(
        f"      versions: system={system_version} | project={project_version}",
        fg="bright_yellow",
        err=True,
    )


def _runs_in_project_environment(project_root: Path) -> bool:
    """Whether this interpreter is the project's: a venv inside the project,
    or the `.venv` of a uv workspace the project is a package of."""
    prefix = Path(sys.prefix).resolve()
    root = project_root.resolve()
    if prefix.is_relative_to(root):
        return True
    for parent in root.parents:
        if prefix != parent / ".venv":
            continue
        try:
            pyproject = (parent / "pyproject.toml").read_text(encoding="utf-8")
        except OSError:
            return False
        return "[tool.uv.workspace]" in pyproject
    return False


def _show_untrusted_notice(project_root: Path) -> None:
    # On stderr: stdout is the command's own output.
    click.secho(
        f"[abi] {project_root} is an ABI project that you did not trust yet. abi did "
        "not run the project's own abi (`uv run --project` installs and runs the "
        "project's code). This command runs with the installed abi.",
        fg="yellow",
        err=True,
    )
    click.secho(
        f"      If you trust this project: abi trust {project_root}",
        fg="bright_yellow",
        err=True,
    )


def maybe_rerun_in_project_context(argv: list[str]) -> bool:
    if os.getenv(REEXEC_ENV_VAR):
        return False
    if os.getenv("PYTEST_CURRENT_TEST") is not None or os.getenv("PYTEST_VERSION"):
        return False
    if "pytest" in Path(sys.argv[0]).name:
        return False

    project_root = find_abi_project_root()
    if project_root is None:
        return False
    # Already the project's own environment (`uv run abi` there, or in a
    # package of its uv workspace): nothing to re-run.
    if _runs_in_project_environment(project_root):
        return False
    # `abi trust` decides about the project itself.
    if argv[:1] == ["trust"]:
        return False
    # A folder is not consent: a cloned repository can name the framework in
    # its pyproject.toml. Only a project made here or trusted by its user runs.
    if not is_trusted_project(project_root):
        _show_untrusted_notice(project_root)
        return False

    system_version = _get_system_cli_version()
    project_version = _get_project_cli_version(project_root)
    _show_rerun_info(project_root, system_version, project_version)

    invocation_cwd = Path.cwd()

    arguments = [
        "uv",
        "run",
        "--project",
        str(project_root),
        "--active",
        "abi",
        *argv,
    ]

    try:
        subprocess.run(
            arguments,
            cwd=str(invocation_cwd),
            env={**os.environ, REEXEC_ENV_VAR: "true"},
            check=True,
        )
    except FileNotFoundError:
        return False
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from error

    return True
