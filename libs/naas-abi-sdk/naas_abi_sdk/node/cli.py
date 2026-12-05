"""``abi-node``: the command line of an enrolled machine's node.

    abi-node enrol <api url> --code XXXX-XXXX [--name NAME]
    abi-node up [--allow-direct]
    abi-node status
    abi-node credential add NAME [--profile ID] [--env-var NAME]   (value on stdin)
    abi-node credential list
    abi-node credential remove NAME
    abi-node down
    abi-node remove [--yes]

This module checks the Python version before it imports any other part of
the node: on Python 3.10 it stops with a clear message.
"""

from __future__ import annotations

import sys

from naas_abi_sdk.node import MIN_PYTHON

# Exit statuses (``server`` adds EXIT_REVOKED and EXIT_LOST).
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_OLD_PYTHON = 5

# A credential's default provider profile, from its variable.
DEFAULT_PROFILES = {
    "ANTHROPIC_API_KEY": "abi-claude-code",
    "OPENAI_API_KEY": "abi-codex",
    "OPENROUTER_API_KEY": "abi-opencode",
}
MAX_CREDENTIAL_BYTES = 64 * 1024


def python_supported(version: tuple[int, ...] | None = None) -> bool:
    return tuple((version or sys.version_info)[:2]) >= MIN_PYTHON


def main(argv: list[str] | None = None) -> int:
    if not python_supported():
        print(
            "abi-node needs Python {}.{} or later (this is Python {}.{}): install "
            "naas-abi-sdk[node] with a newer Python, for example "
            "'uv tool install --python 3.12 \"naas-abi-sdk[node]\"'".format(
                *MIN_PYTHON, *sys.version_info[:2]
            ),
            file=sys.stderr,
        )
        return EXIT_OLD_PYTHON
    from naas_abi_sdk.node import commands

    return commands.main(argv)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
