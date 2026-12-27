"""``abi deploy dokploy``: a Docker Compose stack for a Dokploy server.

Dokploy's Traefik is the edge, so the stack routes through Traefik labels on
the external ``dokploy-network`` instead of the local Caddy service, publishes
no host port, and builds ``abi`` from the project Dockerfile on each deploy.
Its values live in Dokploy's Environment tab; this command writes a starting
set to the gitignored ``.env.dokploy``. See https://docs.naas.ai/user-guide/deploy/dokploy.md.

The data services and the broker stay off ``dokploy-network``: every stack on
the server shares it, so ``nats`` there would open its client port (4222) to
the other stacks, and their engines, which call ``nats`` by its bare name,
could pick this broker. In NATS mode, enrolled machines reach the broker's
WebSocket listener at ``wss://<PUBLIC_API_HOST>/nats`` through the ``nats-ws``
relay: a Caddy ``reverse-proxy`` on ``dokploy-network`` and on an internal
network that only it and ``nats`` join. It runs only with the Compose profile
``machines`` (``COMPOSE_PROFILES`` in the Environment tab), and holds no
secret, no ``.env`` and no volume. NATS does not read ``X-Forwarded-For``: the
broker and its auth callout see the relay's address.
"""

import os
import re
import secrets
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import jinja2
import yaml
from naas_abi_core.engine.nats_nkeys import PREFIX_ACCOUNT, KeyPair
from rich.prompt import Prompt

import naas_abi_cli

from ..admin_credentials import (
    ADMIN_EMAIL,
    IDP_CLIENT_SECRET,
    NATS_CALLOUT_ISSUER,
    NATS_CALLOUT_SEED,
    NATS_PASSWORDS,
    ensure_idp_client_secret,
    ensure_idp_service_key,
    ensure_nats_callout_seed,
    ensure_nats_passwords,
    generate_data_service_secret,
    generate_nats_password,
)
from ..private_dir import is_secret_file, private_directory, private_file
from .local import (
    DEFAULT_ENV_VALUES,
    NO_SCHEDULER_NOTICE,
    _build_hosts_from_domain,
    _build_nexus_api_url,
    _discovery_project,
    _read_env_vars,
    compose_project_name,
    project_uses_nats,
    upgrade_data_service_config,
)

COMPOSE_FILE = "docker-compose.dokploy.yml"
CONFIG_FILE = "config.dokploy.yaml"
ENV_FILE = ".env.dokploy"
BACKUP_DIRECTORY = os.path.join(".abi-backups", "deploy-dokploy")
# The writable dotenv secret file, on the abi_secrets volume: secrets the
# engine stores at runtime (generated user passwords, keys saved from Nexus)
# outlive a redeploy. Replaces the project's `.env` dotenv adapter.
SECRETS_DIR = "/var/lib/abi-secrets"
SECRETS_FILE = f"{SECRETS_DIR}/.env"
# Where coding-init writes the minted admin tokens: on the coding_secrets
# volume, which abi mounts read-only and reads as a read-only dotenv adapter.
CODING_SECRETS_DIR = "/run/abi-secrets"
CODING_SECRETS_FILE = f"{CODING_SECRETS_DIR}/coding.env"
# Minted at deploy time into CODING_SECRETS_FILE. Never written to the env: an
# environment variable, even empty, wins over the dotenv file.
_MINTED_TOKENS = frozenset({"CODER_ADMIN_TOKEN", "FORGEJO_ADMIN_TOKEN"})
# The Traefik resolver for the *.coder wildcard certificate; set only with a
# DNS-challenge resolver.
_WILDCARD_RESOLVER_KEY = "CODER_WILDCARD_CERT_RESOLVER"

# .deploy/docker files the compose mounts, rendered from the local and coding
# templates `abi deploy local` uses.
_LOCAL_FILES = (
    "docker/postgres/initdb/002-create-nexus-db.sql",
    "docker/postgres/initdb/005-create-ducklake-db.sql",
    "docker/nats/nats.conf",
    "docker/jaeger/jaeger.yaml",
    "docker/chromium-seccomp.json",
)
_CODING_FILES = (
    "docker/postgres/initdb/003-create-coder-db.sql",
    "docker/postgres/initdb/004-create-forgejo-db.sql",
    "docker/bootstrap-coding.sh",
)

_SECRET_REF = re.compile(r"\{\{\s*secret\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class DokployDeployError(Exception):
    """The project cannot be rendered for Dokploy."""


def _templates(name: str) -> str:
    return os.path.join(
        os.path.dirname(naas_abi_cli.__file__), "cli/deploy/templates", name
    )


def _stack_name(project_path: str) -> str:
    # Also a DNS alias prefix: no underscores in host names.
    return compose_project_name(project_path).replace("_", "-").strip("-") or "abi"


def _render_compose(
    nats: bool,
    include_coding: bool,
    wildcard_cert: bool,
    seed_keys: list[str],
    discovery_project: str,
) -> str:
    with open(
        os.path.join(_templates("dokploy"), COMPOSE_FILE), "r", encoding="utf-8"
    ) as template:
        source = template.read()
    return jinja2.Template(
        source,
        undefined=jinja2.StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
    ).render(
        NATS=nats,
        DISCOVERY_PROJECT=discovery_project,
        INCLUDE_CODING=include_coding,
        CODER_WILDCARD_CERT=wildcard_cert,
        SECRETS_DIR=SECRETS_DIR,
        SECRETS_SETUP=_secrets_setup(seed_keys),
        CODING_SECRETS_DIR=CODING_SECRETS_DIR,
        CODING_SECRETS_FILE=CODING_SECRETS_FILE,
    )


def _render_deploy_files(
    include_coding: bool, values: dict[str, object]
) -> dict[str, str]:
    """The .deploy/docker files the compose mounts: {relative path: content}.

    Rendered from the same templates as `abi deploy local`, so a project that
    runs both stacks gets the same files.
    """
    wanted = [("local", path) for path in _LOCAL_FILES]
    if include_coding:
        wanted += [("coding", path) for path in _CODING_FILES]

    files: dict[str, str] = {}
    for tree, path in wanted:
        with open(os.path.join(_templates(tree), path), "r", encoding="utf-8") as src:
            files[os.path.join(".deploy", path)] = jinja2.Template(
                src.read(),
                undefined=jinja2.StrictUndefined,
                keep_trailing_newline=True,
            ).render(values)
    return files


# Lines that carry no YAML structure: blank, comments, Jinja tags.
_NOISE = re.compile(r"[ \t]*(#.*|\{%.*%\}|\{#.*#\})?[ \t]*")
_JINJA_TAG = re.compile(r"\{%|\{#")
_MAPPING_KEY = re.compile(
    r"(?P<indent> *)(?P<key>[A-Za-z_][A-Za-z0-9_-]*):(?P<rest>.*)"
)
_SECRET_ADAPTERS_PATH = ["services", "secret", "secret_adapters"]

# Takes the place of the project's `.env` dotenv: secrets the engine writes at
# runtime, kept on the abi_secrets volume. The environment comes first, as
# when the config is rendered, so the Environment tab wins over the file.
_PERSISTENT_ADAPTER = {
    "adapter": "dotenv",
    "config": {"path": SECRETS_FILE, "environment_first": True},
}
# Appended with --coding: the tokens coding-init mints, read-only.
_CODING_ADAPTER = {
    "adapter": "dotenv",
    "config": {"path": CODING_SECRETS_FILE, "read_only": True},
}


def _adapter_lines(indent: str, comment: list[str], adapter: dict) -> list[str]:
    config = adapter["config"]
    lines = [f"{indent}# {line}\n" for line in comment]
    lines += [f'{indent}- adapter: "{adapter["adapter"]}"\n', f"{indent}  config:\n"]
    for key, value in config.items():
        rendered = "true" if value is True else f'"{value}"'
        lines.append(f"{indent}    {key}: {rendered}\n")
    return lines


class _AdaptersBlock:
    """Where services.secret.secret_adapters sits in the config's lines."""

    def __init__(self, key: int, end: int, items: list[int], indent: str):
        self.key = key  # the `secret_adapters:` line
        self.end = end  # the line after its last item
        self.items = items  # the `- ` line of each item
        self.indent = indent  # the items' indentation

    def before_item(self, lines: list[str], index: int) -> int:
        """The line to insert at to come before item ``index``, ahead of the
        comment lines just above it."""
        at = self.items[index]
        while at - 1 > self.key and lines[at - 1].lstrip().startswith("#"):
            at -= 1
        return at


def _secret_adapters_block(lines: list[str]) -> _AdaptersBlock:
    """The services.secret.secret_adapters list, found by indentation."""
    path: list[tuple[int, str]] = []
    for start, line in enumerate(lines):
        if _NOISE.fullmatch(line.rstrip("\n")):
            continue
        match = _MAPPING_KEY.fullmatch(line.rstrip("\n"))
        if not match:
            continue
        depth = len(match.group("indent"))
        while path and path[-1][0] >= depth:
            path.pop()
        path.append((depth, match.group("key")))
        if [key for _, key in path] == _SECRET_ADAPTERS_PATH:
            break
    else:
        raise DokployDeployError(
            "config.local.yaml has no services.secret.secret_adapters list "
            "(it may come from an {% include %}). Add one to the file (see the "
            "`abi new project` template) and rerun."
        )
    rest = match.group("rest").split("#", 1)[0].strip()
    if rest:
        raise DokployDeployError(
            "services.secret.secret_adapters in config.local.yaml must be a "
            f"block list, one `- adapter:` per item, not `{rest}`."
        )

    end, items, item_depth, tags = start + 1, [], None, []
    for index in range(start + 1, len(lines)):
        line = lines[index].rstrip("\n")
        if not line.lstrip().startswith("#") and _JINJA_TAG.search(line):
            tags.append(index)
        if _NOISE.fullmatch(line):
            continue
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if indent > depth or (indent == depth and stripped.startswith("-")):
            if stripped == "-" or stripped.startswith("- "):
                item_depth = indent if item_depth is None else item_depth
                if indent == item_depth:
                    items.append(index)
            end = index + 1
            continue
        break
    # A tag inside the list, or one supplying all of it (an include): the
    # lines no longer map to the adapters. A tag after the last item closes
    # one opened outside the list, around it, so the added adapters follow it.
    if any(index < end for index in tags) or (tags and not items):
        raise DokployDeployError(
            "services.secret.secret_adapters in config.local.yaml holds Jinja "
            "tags ({% ... %}). Move the condition or include outside the list, "
            "for example around the whole services.secret section."
        )
    item_indent = " " * (depth + 2 if item_depth is None else item_depth)
    return _AdaptersBlock(start, end, items, item_indent)


def _rendered(config: str, project_path: str) -> object:
    """``config`` as the engine reads it, rendered with empty secrets (Jinja
    tags and includes resolved)."""
    from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
        EngineConfiguration,
    )

    try:
        return EngineConfiguration.render_without_secrets(config, base_dir=project_path)
    except (jinja2.TemplateError, yaml.YAMLError) as error:
        raise DokployDeployError(f"Cannot read config.local.yaml: {error!r}") from error


def _rendered_adapters(config: str, project_path: str) -> list:
    """The secret adapters the engine reads from ``config``."""
    data = _rendered(config, project_path)
    services = data.get("services") if isinstance(data, dict) else None
    secret = services.get("secret") if isinstance(services, dict) else None
    if not isinstance(secret, dict) or "secret_adapters" not in secret:
        raise DokployDeployError(
            "config.local.yaml has no services.secret.secret_adapters section. "
            "Add one (see the `abi new project` template) and rerun."
        )
    adapters = secret["secret_adapters"]
    if not isinstance(adapters, list):
        raise DokployDeployError(
            "services.secret.secret_adapters in config.local.yaml is not a list."
        )
    return adapters


def _dotenv_paths(adapter: object) -> list[str]:
    """The dotenv files ``adapter`` reads, including one wrapped by base64."""
    if not isinstance(adapter, dict):
        return []
    config = adapter.get("config")
    if not isinstance(config, dict):
        config = {}
    if adapter.get("adapter") == "dotenv":
        return [str(config.get("path") or ".env")]
    if adapter.get("adapter") == "base64":
        return _dotenv_paths(config.get("secret_adapter"))
    return []


def _is_project_dotenv(adapter: object) -> bool:
    paths = _dotenv_paths(adapter)
    return (
        isinstance(adapter, dict)
        and adapter.get("adapter") == "dotenv"
        and os.path.normpath(paths[0]) == ".env"
    )


def _check_dotenv_paths(adapters: list) -> None:
    """Refuse a dotenv file other than `.env`.

    The container creates `.env` empty. Any other file would have to be in
    the image Dokploy builds from git: secrets files are kept out of git, and
    `.env.*` out of the image, so the engine would stop at boot.
    """
    for adapter in adapters:
        for path in _dotenv_paths(adapter):
            if os.path.normpath(path) != ".env":
                raise DokployDeployError(
                    f"The dotenv secret adapter on `{path}` cannot work on "
                    "Dokploy: the image Dokploy builds from git does not have "
                    "that file. Put its values in the Environment tab and remove "
                    "the adapter."
                )


_TELEMETRY_KEY = re.compile(r"telemetry[ \t]*:")
_KEY_LINE = re.compile(r"(?P<indent>[ \t]+)(?P<key>[A-Za-z_][A-Za-z0-9_-]*)[ \t]*:")
_INDENTED_COMMENT = re.compile(r"[ \t]+#")
# A commented-out key (`# sample_ratio: 0.1`) is the user's: it stays.
_COMMENTED_KEY = re.compile(r"[ \t]+#[ \t]*[A-Za-z_][A-Za-z0-9_-]*[ \t]*:")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _value_end(lines: list[str], index: int, key_indent: int) -> int:
    """The index of the first line after a value that starts at ``index``:
    the lines indented deeper than its key, blank lines among them."""
    while index < len(lines):
        if lines[index].strip():
            if _indent(lines[index]) <= key_indent:
                return index
            index += 1
            continue
        after = index
        while after < len(lines) and not lines[after].strip():
            after += 1
        if after == len(lines) or _indent(lines[after]) <= key_indent:
            return index  # blank lines after the value are not part of it
        index = after
    return index


def _without_trace_ui(config: str, project_path: str) -> str:
    """``config`` without ``telemetry.ui_url``: its line, the lines of its
    value, and the comment lines right above it (not a commented-out key).

    The Jaeger UI has no host port and no route on Dokploy, so no link to it:
    the Nexus System app reads traces through the API at ``query_url``. Nexus
    reads them at ``ui_url`` when ``query_url`` is not set, so a config with
    ``ui_url`` and no ``query_url`` is refused rather than left with no
    traces. The other lines of the file are kept as they are.
    """
    data = _rendered(config, project_path)
    telemetry = data.get("telemetry") if isinstance(data, dict) else None
    if not isinstance(telemetry, dict) or not telemetry.get("ui_url"):
        return config
    if not telemetry.get("query_url"):
        raise DokployDeployError(
            "config.local.yaml sets telemetry.ui_url but not telemetry.query_url. "
            "Nexus reads traces at ui_url when query_url is not set, and on "
            "Dokploy the Jaeger UI is not reachable. Add "
            '`query_url: "http://jaeger:16686"` to the telemetry block of '
            "config.local.yaml and rerun."
        )

    lines = config.splitlines(keepends=True)
    kept: list[str] = []
    in_telemetry = False
    block_indent: int | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        # A top-level key starts or ends the telemetry block.
        if line[:1] not in ("", " ", "\t", "#", "\n", "{"):
            in_telemetry = bool(_TELEMETRY_KEY.match(line))
            block_indent = None
        key = _KEY_LINE.match(line) if in_telemetry else None
        if key is not None:
            if block_indent is None:
                block_indent = len(key.group("indent"))
            if (
                key.group("key") == "ui_url"
                and len(key.group("indent")) == block_indent
            ):
                while (
                    kept
                    and _INDENTED_COMMENT.match(kept[-1])
                    and not _COMMENTED_KEY.match(kept[-1])
                ):
                    kept.pop()
                index = _value_end(lines, index, block_indent)
                continue
        kept.append(line)
    result = "".join(kept)

    data = _rendered(result, project_path)
    telemetry = data.get("telemetry") if isinstance(data, dict) else None
    if isinstance(telemetry, dict) and telemetry.get("ui_url"):
        raise DokployDeployError(
            "Cannot remove telemetry.ui_url for Dokploy, where the Jaeger UI is "
            "not reachable: write `ui_url:` on its own line of the telemetry "
            "block in config.local.yaml itself (not in a flow mapping `{...}`, "
            "an included file or under a quoted key), or remove it, and rerun."
        )
    return result


def _dokploy_config(local_config: str, include_coding: bool, project_path: str) -> str:
    """config.dokploy.yaml: config.local.yaml with Dokploy's secret adapters,
    and without ``telemetry.ui_url``.

    The project's adapters are kept line for line. A dotenv on the abi_secrets
    volume goes where the project's `.env` dotenv is (or after its first
    adapter) and, with coding, the read-only coding tokens at the end. The
    rest of the file, comments and Jinja included, is copied as is.
    """
    header = (
        "# Generated by `abi deploy dokploy` from config.local.yaml; rerunning\n"
        "# the command rewrites it. Edit config.local.yaml instead. The Dokploy\n"
        "# stack sets ENV=dokploy, so the engine reads this file.\n"
    )
    crlf = "\r\n" in local_config
    # An older project reaches Redis, Qdrant and the broker's monitoring port
    # as before they took credentials.
    local_config = upgrade_data_service_config(local_config.replace("\r\n", "\n"))
    if not local_config.endswith("\n"):
        local_config += "\n"
    local_config = _without_trace_ui(local_config, project_path)
    adapters = _rendered_adapters(local_config, project_path)
    _check_dotenv_paths(adapters)

    lines = local_config.splitlines(keepends=True)
    block = _secret_adapters_block(lines)
    if len(block.items) != len(adapters):
        raise DokployDeployError(
            "Cannot match the items of services.secret.secret_adapters in "
            "config.local.yaml with the adapters they define. Keep it a plain "
            "block list, one `- adapter:` per item."
        )
    position = next(
        (
            index
            for index, adapter in enumerate(adapters)
            if _is_project_dotenv(adapter)
        ),
        min(1, len(adapters)),
    )
    at = (
        block.before_item(lines, position) if position < len(block.items) else block.end
    )
    persistent = _adapter_lines(
        block.indent,
        [
            "Added by `abi deploy dokploy`: secrets the engine writes, kept on",
            "the abi_secrets volume. The Environment tab wins over this file.",
        ],
        _PERSISTENT_ADAPTER,
    )
    coding = (
        _adapter_lines(
            block.indent,
            ["Added by `abi deploy dokploy`: the coding tokens, read-only."],
            _CODING_ADAPTER,
        )
        if include_coding
        else []
    )
    config = "".join(
        lines[:at] + persistent + lines[at : block.end] + coding + lines[block.end :]
    )

    expected = [*adapters[:position], _PERSISTENT_ADAPTER, *adapters[position:]]
    if include_coding:
        expected.append(_CODING_ADAPTER)
    if _rendered_adapters(config, project_path) != expected:
        raise DokployDeployError(
            "Cannot add Dokploy's secret adapters to services.secret.secret_adapters "
            "in config.local.yaml: the result does not read back as written. Keep "
            "the list a plain block list."
        )
    config = header + config
    return config.replace("\n", "\r\n") if crlf else config


def _config_secret_names(config: str) -> list[str]:
    """The ``secret.X`` names the config reads, outside YAML comments."""
    names: list[str] = []
    for line in config.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for name in _SECRET_REF.findall(line):
            if name not in names:
                names.append(name)
    return names


def _with_ignored(path: Path, entries: list[str]) -> str | None:
    """The ignore file with ``entries`` added, or None if it has them all."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    missing = [entry for entry in entries if entry not in lines]
    if not missing:
        return None
    if lines and lines[-1].strip():
        lines.append("")
    lines += ["# abi deploy dokploy", *missing]
    return "\n".join(lines) + "\n"


def _fixed(value: str) -> Callable[[], str]:
    """A setting, not a secret: ``--regenerate`` keeps the value the file has."""

    def factory() -> str:
        return value

    factory.keeps_existing = True  # type: ignore[attr-defined]
    return factory


def _new_idp_service_key() -> str:
    """A service key (``abi_sk_...``) for module/<project>/idp."""
    from naas_abi_core.services.iam import keys

    return keys.generate_key("service").value


def _env_layout(
    *,
    stack_name: str,
    hosts: dict[str, str],
    nats: bool,
    include_coding: bool,
    wildcard_resolver: str | None,
) -> list[tuple[str, list[tuple[str, Callable[[], str]]]]]:
    """Sections of .env.dokploy for the values the stack itself needs:
    (title, [(key, value factory)])."""

    fixed = _fixed

    def uuid() -> str:
        return str(uuid4())

    def password() -> str:
        # Complexity-safe (upper+lower+digit+special) for Coder and Forgejo.
        return f"Abi1!{secrets.token_urlsafe(24)}"

    stack: list[tuple[str, Callable[[], str]]] = [
        # Router names, DNS aliases and the network name; unique per stack on a
        # server.
        ("ABI_STACK_NAME", fixed(stack_name)),
        ("PUBLIC_WEB_HOST", fixed(hosts["PUBLIC_WEB_HOST"])),
        ("PUBLIC_API_HOST", fixed(hosts["PUBLIC_API_HOST"])),
        ("NEXUS_API_URL", fixed(hosts["NEXUS_API_URL"])),
        ("TRAEFIK_CERT_RESOLVER", fixed("letsencrypt")),
        ("NEXUS_WEB_IMAGE", fixed(DEFAULT_ENV_VALUES["NEXUS_WEB_IMAGE"])),
        ("NEXUS_WEB_TAG", fixed(DEFAULT_ENV_VALUES["NEXUS_WEB_TAG"])),
    ]
    infrastructure: list[tuple[str, Callable[[], str]]] = [
        ("POSTGRES_USER", fixed(DEFAULT_ENV_VALUES["POSTGRES_USER"])),
        ("POSTGRES_PASSWORD", uuid),
        ("POSTGRES_DB", fixed(DEFAULT_ENV_VALUES["POSTGRES_DB"])),
        ("POSTGRES_PORT", fixed(DEFAULT_ENV_VALUES["POSTGRES_PORT"])),
        ("QDRANT_PORT", fixed(DEFAULT_ENV_VALUES["QDRANT_PORT"])),
        ("REDIS_PORT", fixed(DEFAULT_ENV_VALUES["REDIS_PORT"])),
        ("MINIO_PORT", fixed(DEFAULT_ENV_VALUES["MINIO_PORT"])),
        ("MINIO_ROOT_USER", fixed(DEFAULT_ENV_VALUES["MINIO_ROOT_USER"])),
        ("MINIO_ROOT_PASSWORD", uuid),
        ("FUSEKI_ADMIN_PASSWORD", uuid),
        # Fuseki, Redis and Qdrant refuse to start without these.
        ("FUSEKI_ENGINE_PASSWORD", generate_data_service_secret),
        ("REDIS_PASSWORD", generate_data_service_secret),
        ("QDRANT_API_KEY", generate_data_service_secret),
        (
            "FUSEKI_COMPACT_INTERVAL_SECONDS",
            fixed(DEFAULT_ENV_VALUES["FUSEKI_COMPACT_INTERVAL_SECONDS"]),
        ),
    ]
    sign_in: list[tuple[str, Callable[[], str]]] = []
    if nats:
        infrastructure += [(key, generate_nats_password) for key in NATS_PASSWORDS]
        # The account key the broker's auth callout is signed with: the seed
        # stays with the engine, nats.conf trusts its public key.
        callout = KeyPair.create(PREFIX_ACCOUNT)
        infrastructure += [
            (NATS_CALLOUT_SEED, lambda: callout.seed),
            (NATS_CALLOUT_ISSUER, lambda: callout.public_key),
        ]
        sign_in = [
            # Nexus signs in to the built-in identity provider as this client.
            (IDP_CLIENT_SECRET, lambda: secrets.token_urlsafe(32)),
            # The service key of module/<project>/idp: the engine registers it
            # at boot and approves the IdP's own manifest.
            ("IDP_SERVICE_KEY", _new_idp_service_key),
        ]
    else:
        infrastructure += [
            ("RABBITMQ_USER", fixed(DEFAULT_ENV_VALUES["RABBITMQ_USER"])),
            ("RABBITMQ_PASSWORD", uuid),
        ]

    sections = [
        ("Stack: hosts and routing", stack),
        ("Infrastructure (generated)", infrastructure),
    ]
    if sign_in:
        sections.append(
            (
                (
                    "Sign-in: the built-in identity provider. There is no admin "
                    f"password: {ADMIN_EMAIL} signs in with the code it emails."
                ),
                sign_in,
            )
        )
    if include_coding:
        coding: list[tuple[str, Callable[[], str]]] = []
        if wildcard_resolver:
            # The DNS-challenge resolver for *.coder.<web host>; changing
            # whether it is set needs a rerun (the compose labels follow it).
            coding.append((_WILDCARD_RESOLVER_KEY, fixed(wildcard_resolver)))
        coding += [
            ("CODING_FORGEJO_ORG", fixed("abi")),
            ("CODER_ADMIN_EMAIL", fixed(ADMIN_EMAIL)),
            ("CODER_ADMIN_USERNAME", fixed("admin")),
            ("CODER_ADMIN_PASSWORD", password),
            ("FORGEJO_ADMIN_EMAIL", fixed(ADMIN_EMAIL)),
            ("FORGEJO_ADMIN_USERNAME", fixed("forgejo-admin")),
            ("FORGEJO_ADMIN_PASSWORD", password),
            # Forgejo runner registration: a 40-char hex shared secret.
            ("FORGEJO_RUNNER_REGISTRATION_TOKEN", lambda: secrets.token_hex(20)),
        ]
        sections.append(
            (
                (
                    "Coding workspaces (Coder + Forgejo + Actions CI). The admin "
                    "tokens are minted on the coding_secrets volume, not here."
                ),
                coding,
            )
        )
    elif wildcard_resolver:
        # Kept for the next --coding run.
        sections.append(
            (
                "Used with --coding: the *.coder certificate resolver",
                [(_WILDCARD_RESOLVER_KEY, fixed(wildcard_resolver))],
            )
        )

    return sections


def _config_only_secrets(
    sections: list[tuple[str, list[tuple[str, Callable[[], str]]]]],
    config_secrets: list[str],
) -> list[str]:
    """The secrets the config reads that the stack does not set, minted tokens
    aside (an empty value would hide the coding_secrets file)."""
    listed = {key for _, entries in sections for key, _ in entries}
    return [
        name
        for name in config_secrets
        if name not in listed and name not in _MINTED_TOKENS
    ]


def _secrets_setup(seed_keys: list[str]) -> str:
    """Shell run before the engine starts.

    Creates the dotenv files the config reads, and adds each of
    ``seed_keys`` with no value to the abi_secrets file unless it is there: a
    first boot then renders it empty instead of stopping on a missing secret,
    and a value saved later is never overwritten.
    """
    setup = f"touch {SECRETS_FILE} .env"
    if seed_keys:
        setup += (
            f" && for k in {' '.join(seed_keys)}; do "
            f'grep -q "^$${{k}}=" {SECRETS_FILE} || echo "$${{k}}=" >> {SECRETS_FILE}; '
            "done"
        )
    return setup


def _render_env(
    sections: list[tuple[str, list[tuple[str, Callable[[], str]]]]],
    existing: dict[str, str],
    overrides: dict[str, str],
    regenerate: bool = False,
) -> tuple[str, list[str]]:
    """The content of .env.dokploy, and the keys left empty.

    ``regenerate`` draws new values for the generated secrets only: the hosts,
    the other settings, the values you filled in and your own keys stay.
    """
    lines = [
        "# Paste into the Dokploy compose app's Environment tab.",
        (
            "# Generated by `abi deploy dokploy`; values are kept on reruns, "
            "`--regenerate` replaces them."
        ),
        "# Gitignored: it holds this stack's passwords.",
    ]
    written: set[str] = set()
    empty: list[str] = []
    for title, entries in sections:
        lines += ["", f"# {title}"]
        for key, factory in entries:
            if key in overrides:
                value = overrides[key]
            elif key in existing and (
                not regenerate or getattr(factory, "keeps_existing", False)
            ):
                value = existing[key]
            else:
                value = factory()
            written.add(key)
            if value == "":
                # Commented out: an empty variable would still win over the
                # engine's secrets file.
                lines.append(f"# {key}=")
                empty.append(key)
            else:
                lines.append(f"{key}={value}")

    custom = [
        key for key in existing if key not in written and key not in _MINTED_TOKENS
    ]
    if custom:
        lines += ["", "# Your own values"]
        # Empty ones commented out: an empty variable still wins over the
        # engine's secrets file.
        lines += [
            f"{key}={existing[key]}" if existing[key] else f"# {key}=" for key in custom
        ]

    return "\n".join(lines) + "\n", empty


def _backup_env(project_path: str, env_path: Path) -> str | None:
    if not env_path.exists():
        return None
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(project_path, BACKUP_DIRECTORY, timestamp)
    # A copy of the secrets: every level its owner's only.
    private_directory(os.path.join(project_path, os.path.dirname(BACKUP_DIRECTORY)))
    private_directory(backup_path)
    backup_file = os.path.join(backup_path, ENV_FILE)
    private_file(backup_file)
    shutil.copyfile(env_path, backup_file)
    return backup_path


def _print_next_steps(
    hosts: dict[str, str],
    include_coding: bool,
    wildcard_cert: bool,
    empty: list[str],
) -> None:
    web, api = hosts["PUBLIC_WEB_HOST"], hosts["PUBLIC_API_HOST"]
    print(f"\nWrote {COMPOSE_FILE}, {CONFIG_FILE}, .deploy/docker and {ENV_FILE}.")
    print("\nNext steps")
    print(
        f"1. Commit {COMPOSE_FILE}, {CONFIG_FILE} and .deploy/ "
        f"(never {ENV_FILE}) and push."
    )
    print(
        "2. In Dokploy, create a Compose app from this repository, compose type "
        f"Docker Compose, compose path ./{COMPOSE_FILE}."
    )
    print(f"3. Paste {ENV_FILE} into the app's Environment tab.")
    if empty:
        print(f"   Uncomment and fill in: {', '.join(empty)}")
    records = [web, api]
    if include_coding:
        records += [f"coder.{web}", f"*.coder.{web}", f"git.{web}"]
    print(f"4. Point these DNS records at the Dokploy server: {', '.join(records)}")
    if include_coding and not wildcard_cert:
        print(
            "   Workspace apps on *.coder get Traefik's default certificate until "
            "you add a DNS-challenge resolver to Dokploy's Traefik and rerun with "
            "--wildcard-cert-resolver <name>."
        )
    print(
        f"5. Deploy, then sign in at https://{web} as {ADMIN_EMAIL}: the built-in "
        "identity provider emails a code (there is no password). It starts once "
        'its service key exists: see "Sign-in" in the guide.'
    )
    print(
        "Guide: https://github.com/jupyter-naas/abi/blob/main/docs/site/docs/user-guide/deploy/dokploy.md\n"
    )
    print("Guide: https://docs.naas.ai/user-guide/deploy/dokploy.md\n")


def setup_dokploy_deploy(
    project_path: str,
    domain: str | None = None,
    include_coding: bool = False,
    regenerate: bool = False,
    nats: bool | None = None,
    wildcard_cert_resolver: str | None = None,
) -> None:
    """Render the Dokploy stack and its env into ``project_path``.

    ``docker-compose.dokploy.yml``, ``config.dokploy.yaml`` and the
    ``.deploy/docker`` files are rewritten on every run. ``.env.dokploy`` keeps
    its values; ``regenerate`` draws new generated secrets and keeps the rest
    (hosts, settings, your own keys); ``domain`` moves the hosts only.
    ``wildcard_cert_resolver`` names a DNS-challenge resolver for the
    ``*.coder`` certificate; it is kept on later runs, even regenerated ones.
    """
    project_path = os.path.abspath(os.path.expanduser(project_path))
    local_config_path = os.path.join(project_path, "config.local.yaml")
    if not os.path.exists(local_config_path):
        raise DokployDeployError(
            f"No config.local.yaml in {project_path}: run `abi deploy dokploy` "
            "from an ABI project (created with `abi new project`)."
        )
    if wildcard_cert_resolver is not None and not include_coding:
        raise DokployDeployError(
            "--wildcard-cert-resolver only applies to the coding stack: add --coding."
        )
    if nats is None:
        nats = bool(project_uses_nats(project_path))
    if not nats:
        print(
            "This project runs without NATS (its config has no `nats:` block). "
            f"{NO_SCHEDULER_NOTICE}\n"
        )
    if not os.path.exists(os.path.join(project_path, "Dockerfile")):
        print(
            "Warning: no Dockerfile at the project root. Dokploy builds `abi` "
            "from it: add one (see the `abi new project` template)."
        )

    env_path = Path(project_path) / ENV_FILE
    existing = _read_env_vars(str(env_path))
    # Kept across runs, with or without --coding, and across --regenerate;
    # written from here only.
    if wildcard_cert_resolver is None:
        wildcard_cert_resolver = existing.get(_WILDCARD_RESOLVER_KEY) or None
    wildcard_cert = include_coding and bool(wildcard_cert_resolver)
    existing.pop(_WILDCARD_RESOLVER_KEY, None)

    overrides: dict[str, str] = {}
    if domain is None and "PUBLIC_WEB_HOST" not in existing:
        domain = Prompt.ask("Domain (example: example.com)")
    if domain is not None:
        hosts = _build_hosts_from_domain(domain)
        overrides = {
            "PUBLIC_WEB_HOST": hosts["PUBLIC_WEB_HOST"],
            "PUBLIC_API_HOST": hosts["PUBLIC_API_HOST"],
            "NEXUS_API_URL": _build_nexus_api_url(
                public_api_host=hosts["PUBLIC_API_HOST"], public_api_scheme="https"
            ),
        }
    hosts = {
        key: overrides.get(key) or existing.get(key, "")
        for key in ("PUBLIC_WEB_HOST", "PUBLIC_API_HOST", "NEXUS_API_URL")
    }

    # Render everything before writing anything: a failure leaves the
    # project's files as they were.
    with open(local_config_path, "r", encoding="utf-8", newline="") as config_file:
        dokploy_config = _dokploy_config(
            config_file.read(), include_coding, project_path
        )
    sections = _env_layout(
        stack_name=_stack_name(project_path),
        hosts=hosts,
        nats=nats,
        include_coding=include_coding,
        wildcard_resolver=wildcard_cert_resolver,
    )
    # Listed commented out in .env.dokploy, and added empty to the abi_secrets
    # file by the container, so a first boot starts without them.
    seed_keys = _config_only_secrets(sections, _config_secret_names(dokploy_config))
    if seed_keys:
        sections.append(
            (
                (
                    "Read by config.dokploy.yaml: uncomment and fill in. Left "
                    "commented out, the engine reads them from its secrets file "
                    "(empty until saved from Nexus)."
                ),
                [(name, _fixed("")) for name in seed_keys],
            )
        )
    files = {
        COMPOSE_FILE: _render_compose(
            nats=nats,
            include_coding=include_coding,
            wildcard_cert=wildcard_cert,
            seed_keys=seed_keys,
            discovery_project=_discovery_project(project_path),
        ),
        CONFIG_FILE: dokploy_config,
        **_render_deploy_files(
            include_coding=include_coding,
            values={
                **DEFAULT_ENV_VALUES,
                "NATS": nats,
                # The broker's WebSocket listener for enrolled machines, on
                # the stack's networks only: the nats-ws relay (profile
                # `machines`) carries it from Traefik, and nats stays off
                # dokploy-network.
                "NATS_WEBSOCKET": nats,
                "INCLUDE_CODING": include_coding,
                "INCLUDE_HEADSCALE": False,
            },
        ),
    }
    files[ENV_FILE], empty = _render_env(sections, existing, overrides, regenerate)
    # Dokploy writes the Environment tab to .env in the build context: keep it
    # out of the image.
    for name, entries in (
        (".gitignore", [ENV_FILE]),
        (".dockerignore", [".env", ".env.*"]),
    ):
        content = _with_ignored(Path(project_path) / name, entries)
        if content is not None:
            files[name] = content

    if regenerate:
        backup_path = _backup_env(project_path, env_path)
        if backup_path is not None:
            print(f"Backed up the previous {ENV_FILE} to {backup_path}")
    for name, content in files.items():
        target = os.path.join(project_path, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if is_secret_file(name):
            private_file(target)
        with open(target, "w", encoding="utf-8", newline="") as out:
            out.write(content)

    # Validators: they keep valid values and replace a shipped default or a
    # value too short to be safe.
    if nats:
        ensure_nats_passwords(env_path)
        ensure_nats_callout_seed(env_path)
        ensure_idp_client_secret(env_path)
        ensure_idp_service_key(env_path)

    _print_next_steps(
        hosts, include_coding=include_coding, wildcard_cert=wildcard_cert, empty=empty
    )
