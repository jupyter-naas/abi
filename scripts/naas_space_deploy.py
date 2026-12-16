#!/usr/bin/env python3
"""Create or update a Naas space; its environment is read from this process's.

`naas-python space create --env '<json>'` puts every value of the space's
environment on the command line, which every user of the machine reads in the
process list. Here `--env-from NAME=VARIABLE` sets the space's NAME to the
value of the environment variable VARIABLE: only names reach the command line.
The other settings (name, image, port, cpu, memory) are no secrets.

Used by `.github/workflows/deploy_api.yml`, with naas-python installed
(`.github/requirements/deploy.txt`), which reads its own credential from
NAAS_CREDENTIALS_JWT_TOKEN.

    python3 scripts/naas_space_deploy.py --name abi-api --image <uri>@<digest> \\
        --port 9879 --cpu 1 --memory 1Gi --env-from OPENAI_API_KEY=OPENAI_API_KEY
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from typing import Any


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--port", required=True)
    parser.add_argument("--cpu", required=True)
    parser.add_argument("--memory", required=True)
    parser.add_argument(
        "--env-from",
        action="append",
        default=[],
        metavar="NAME=VARIABLE",
        help="the space's NAME takes the value of the environment variable VARIABLE",
    )
    return parser.parse_args(argv)


def space_environment(pairs: Sequence[str], environ: Mapping[str, str]) -> dict:
    """{NAME: value} of the ``NAME=VARIABLE`` pairs, read from ``environ``."""
    environment = {}
    for pair in pairs:
        name, separator, variable = pair.partition("=")
        if not separator or not name or not variable:
            raise SystemExit(
                f"--env-from takes NAME=VARIABLE (a variable's name), not {pair!r}"
            )
        if variable not in environ:
            raise SystemExit(f"{variable} is not set (the space's {name})")
        environment[name] = environ[variable]
    return environment


def deploy(arguments: argparse.Namespace, environment: dict, domain: Any) -> None:
    """Create the space, or update it when the create fails (it exists), as
    `naas-python space create ... || naas-python space update ...` did."""
    containers = [
        {
            "name": arguments.name,
            "image": arguments.image,
            "env": environment,
            "cpu": arguments.cpu,
            "memory": arguments.memory,
            "port": arguments.port,
        }
    ]
    try:
        domain.create(name=arguments.name, domain="", containers=containers)
    except Exception as error:  # noqa: BLE001 - the CLI's `create || update`
        # The type only: an error's text could quote the request.
        print(
            f"Space {arguments.name} not created ({type(error).__name__}): "
            "updating it.",
            file=sys.stderr,
        )
        domain.update(name=arguments.name, domain=None, containers=containers)
        print(f"Updated space {arguments.name} with {arguments.image}")
        return
    print(f"Created space {arguments.name} with {arguments.image}")


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] = os.environ,
    domain: Any = None,
) -> int:
    arguments = _arguments(argv)
    environment = space_environment(arguments.env_from, environ)
    if domain is None:
        from naas_python.domains.space.handlers.PythonHandler import (
            domain as naas_domain,
        )

        domain = naas_domain
    deploy(arguments, environment, domain)
    return 0


if __name__ == "__main__":
    sys.exit(main())
