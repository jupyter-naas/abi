"""`abi trust`: let `abi` run a project's own `abi` (bootstrap.py)."""

from pathlib import Path

import click

from .bootstrap import find_abi_project_root, trust_project, untrust_project


@click.command("trust")
@click.argument(
    "path",
    required=False,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option("--remove", is_flag=True, help="Stop trusting the project.")
def trust(path: Path | None, remove: bool) -> None:
    """Run this project's own abi in it (installs and runs the project's code).

    Inside an ABI project, `abi` runs the project's own CLI through `uv run
    --project`, which installs the project and runs its code. It does so only
    for a project made by `abi new project` or trusted here. PATH is the
    project or a folder in it (default: the current folder).
    """
    root = find_abi_project_root(path)
    if root is None:
        raise click.ClickException(
            f"There is no ABI project at {path or Path.cwd()} or above it "
            "(no pyproject.toml that names naas-abi-cli, naas-abi-core or "
            "naas-abi-marketplace)."
        )
    if remove:
        if untrust_project(root):
            click.echo(f"abi no longer runs the own abi of {root}.")
        else:
            click.echo(f"{root} was not trusted.")
        return
    trust_project(root)
    click.echo(
        f"Trusted {root}: abi runs the project's own abi there. "
        f"Undo with: abi trust --remove {root}"
    )
