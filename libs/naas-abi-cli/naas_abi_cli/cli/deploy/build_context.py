"""What a project's image never receives from its build context.

The project Dockerfile copies the project folder (`COPY . .`): `abi deploy naas`
pushes that image to a registry, `abi deploy dokploy` builds it on the server.
Every `.env` and its backups, the dev and stack overlays (the broker's
passwords, the auth-callout seed, the identity provider's client secret) and
private keys stay out, at any depth: in a `.dockerignore`, a pattern without
`**/` matches at the root of the context only.
"""

from __future__ import annotations

from pathlib import Path

# In this order: Docker takes the last line that matches a path, so the
# exceptions (`!`) come after the excludes they narrow.
BUILD_CONTEXT_EXCLUDES = (
    "**/.env",
    "**/.env.*",
    "**/.abi-backups",
    ".abi/dev",
    ".abi/stack",
    "**/*.pem",
    "**/*.key",
    "!**/.env.example",
    # The CLI's .env templates in the `.abi` submodule: no secret, and the CLI
    # in the image renders them (`abi new project`, `abi deploy local`).
    "!.abi/libs/naas-abi-cli/naas_abi_cli/cli/deploy/templates/local/.env",
    "!.abi/libs/naas-abi-cli/naas_abi_cli/cli/new/templates/project/.env",
)

_HEADER = "# Secrets and local state never reach the image (abi deploy)."


def with_build_context_excludes(text: str) -> str | None:
    """The ``.dockerignore`` ``text`` with the excludes, or None if it has
    them in force.

    The block goes at the end, whole, when a line is missing or an exclude
    comes after its exception: the last matching line wins, so the block
    must be the last word on these paths.
    """
    lines = text.splitlines()
    if _in_force(lines):
        return None
    if lines and lines[-1].strip():
        lines.append("")
    lines += [_HEADER, *BUILD_CONTEXT_EXCLUDES]
    return "\n".join(lines) + "\n"


def ensure_build_context_excludes(project_path: str) -> bool:
    """Write the excludes into the project's ``.dockerignore``; True if it
    changed."""
    path = Path(project_path) / ".dockerignore"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    content = with_build_context_excludes(text)
    if content is None:
        return False
    path.write_text(content, encoding="utf-8")
    return True


def _in_force(lines: list[str]) -> bool:
    """The block's lines close the file, in their order: no line after them
    takes a path back or out."""
    stripped = [line.strip() for line in lines]
    starts = [i for i, line in enumerate(stripped) if line == BUILD_CONTEXT_EXCLUDES[0]]
    if not starts:
        return False
    rest = [
        line for line in stripped[starts[-1] :] if line and not line.startswith("#")
    ]
    return rest == list(BUILD_CONTEXT_EXCLUDES)
