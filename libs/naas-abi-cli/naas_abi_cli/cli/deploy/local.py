import os
import re
import secrets
import shlex
import shutil
import subprocess
import tomllib
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path
from uuid import uuid4

import click
from rich.prompt import Prompt

import naas_abi_cli

from ..admin_credentials import (
    configured_superadmins,
    ensure_api_key,
    ensure_data_service_secrets,
    ensure_idp_client_secret,
    ensure_idp_service_key,
    ensure_nats_callout_seed,
    ensure_nats_passwords,
    generate_data_service_secret,
    is_placeholder_address,
)
from ..private_dir import keep_out_of_git, private_directory, private_file
from ..utils.Copier import Copier
from .images import nexus_web_tag, pinned_web_tag, stack_images

LOCAL_ENV_MARKER = "# Added by abi deploy local command execution"
HEADSCALE_SERVICE_MARKER = "  headscale:"
BACKUP_DIRECTORY = os.path.join(".abi-backups", "deploy-local")
MIGRATE_TO_NATS_DOC = "https://docs.naas.ai/user-guide/upgrade/migrate-to-3"
# The configs a project's mode is read from, the one docker-compose runs first.
_PROJECT_CONFIGS = ("config.local.yaml", "config.yaml")
_NATS_BLOCK = re.compile(r"^nats\s*:", re.MULTILINE)
# The naas-abi-core extras a project without NATS installs: Dagster schedules
# its orchestrations, RabbitMQ is its bus. Legacy, not in naas-abi-core[all].
LEGACY_EXTRAS = ("dagster", "rabbitmq")
_CORE_REQUIREMENT = re.compile(
    r"^\s*naas[-_.]abi[-_.]core(?![\w.-])\s*(?:\[([^\]]*)\])?(.*)$", re.IGNORECASE
)

DEFAULT_ENV_VALUES: dict[str, str] = {
    "BASE_DOMAIN": "localhost",
    "POSTGRES_USER": "abi",
    "POSTGRES_DB": "abi",
    "POSTGRES_HOST": "postgres",
    "POSTGRES_PORT": "5432",
    "QDRANT_HOST": "qdrant",
    "QDRANT_PORT": "6333",
    "REDIS_PORT": "6379",
    "MINIO_HOST": "minio",
    "MINIO_PORT": "9000",
    "MINIO_ROOT_USER": "abi",
    "ABI_HOST": "abi",
    "PUBLIC_WEB_HOST": "nexus.localhost",
    "PUBLIC_API_HOST": "api.localhost",
    "RABBITMQ_USER": "abi",
    # How often (in seconds) the fuseki-compact sidecar compacts the TDB2
    # database to reclaim disk from historical/deleted data. Default: 1 day.
    "FUSEKI_COMPACT_INTERVAL_SECONDS": "86400",
    "NEXUS_WEB_IMAGE": "ghcr.io/jupyter-naas/nexus-web",
    # NEXUS_WEB_TAG: default_env_values(), when a deploy applies them.
    "NEXUS_WEB_PORT": "3042",
    "HEADSCALE_SERVER_URL": "headscale.localhost",
    "HEADSCALE_SERVER_PORT": "8083",
    "HEADSCALE_METRICS_PORT": "9090",
    "HEADSCALE_GRPC_PORT": "50443",
    "HEADSCALE_INTERNAL_DOMAIN": "vpn.localhost",
    "HEADSCALE_ACME_EMAIL": "",
}

# Where workspaces reach coderd: its service name on the stack network.
CODER_ACCESS_URL = "http://coder:7080"
_OLD_CODER_ACCESS_URL = "http://host.docker.internal:7080"


def default_env_values() -> dict[str, str]:
    """The .env defaults of a deploy, the web image's tag with them: the
    naas-abi release installed with this CLI, never a tag that moves. Read
    when a deploy runs, so a command that deploys nothing never needs it."""
    return {**DEFAULT_ENV_VALUES, "NEXUS_WEB_TAG": nexus_web_tag()}


RANDOM_ENV_KEYS: tuple[str, ...] = (
    "POSTGRES_PASSWORD",
    "MINIO_ROOT_PASSWORD",
    "RABBITMQ_PASSWORD",
    "FUSEKI_ADMIN_PASSWORD",
    "ABI_API_KEY",
)

# The headscale service `abi deploy local --with-headscale` adds to a stack
# rendered without it; its image is the templates' (templates/images).
HEADSCALE_DOCKER_COMPOSE_SNIPPET = """

  headscale:
    image: {image}
    restart: unless-stopped
    command: ["server"]
    ports:
      # Clients reach it through Caddy; metrics and gRPC stay in the container.
      - 127.0.0.1:${HEADSCALE_SERVER_PORT}:8080
    volumes:
      - ./.deploy/docker/headscale/config.yaml:/etc/headscale/config.yaml:ro
      - ./.deploy/docker/headscale/acl.hujson:/etc/headscale/acl.hujson:ro
      - ./.deploy/docker/headscale/extra-records.json:/var/lib/headscale/extra-records.json:ro
      - headscale_data:/var/lib/headscale
      - headscale_run:/var/run/headscale
    healthcheck:
      test: ["CMD", "headscale", "health"]
      interval: 15s
      timeout: 5s
      retries: 10
      start_period: 30s
    networks:
      - abi-network
"""


def _copy_headscale_templates(deploy_path: str, values: dict[str, object]) -> None:
    copier = Copier(
        templates_path=os.path.join(
            os.path.dirname(naas_abi_cli.__file__),
            "cli/deploy/templates/local/docker/headscale",
        ),
        destination_path=os.path.join(deploy_path, "docker/headscale"),
    )
    copier.copy(values=values)

    headscale_config_path = os.path.join(deploy_path, "docker/headscale/config.yaml")
    headscale_extra_records_path = os.path.join(
        deploy_path, "docker/headscale/extra-records.json"
    )
    if not os.path.exists(os.path.join(deploy_path, "docker/headscale/acl.hujson")):
        raise FileNotFoundError(
            "Missing rendered Headscale ACL policy (docker/headscale/acl.hujson). "
            "Ensure the naas-abi-cli package includes the local deploy headscale templates."
        )
    if not os.path.exists(headscale_config_path):
        raise FileNotFoundError(
            f"Missing rendered Headscale config at {headscale_config_path}. "
            "Ensure the naas-abi-cli package includes the local deploy headscale templates."
        )
    if not os.path.exists(headscale_extra_records_path):
        raise FileNotFoundError(
            f"Missing rendered Headscale extra-records file at {headscale_extra_records_path}. "
            "Ensure the naas-abi-cli package includes the local deploy headscale templates."
        )


def _ensure_headscale_service(docker_compose_target_path: str) -> None:
    if not os.path.exists(docker_compose_target_path):
        return

    with open(docker_compose_target_path, "r", encoding="utf-8") as compose_file:
        compose_content = compose_file.read()

    if HEADSCALE_SERVICE_MARKER in compose_content:
        return

    volumes_anchor = "\nvolumes:\n"
    if volumes_anchor not in compose_content:
        raise ValueError(
            "Unable to add headscale service: docker compose volumes section missing"
        )

    compose_with_service = compose_content.replace(
        volumes_anchor,
        HEADSCALE_DOCKER_COMPOSE_SNIPPET.replace("{image}", stack_images()["headscale"])
        + volumes_anchor,
        1,
    )

    if "  headscale_data:" not in compose_with_service:
        compose_with_service = compose_with_service.replace(
            "  qdrant_storage: # Qdrant vector store data\n",
            "  qdrant_storage: # Qdrant vector store data\n"
            "  headscale_data: # Headscale state and sqlite database\n"
            "  headscale_run:  # Headscale unix socket runtime data\n",
            1,
        )

    with open(docker_compose_target_path, "w", encoding="utf-8") as compose_file:
        compose_file.write(compose_with_service)


def _discovery_project(project_path: str) -> str:
    """The discovery project of the project's config (``nats.discovery.project``),
    else its folder name as a subject-safe token."""
    from naas_abi_cli.cli.dev_modules import configured_discovery_project

    for name in ("config.local.yaml", "config.yaml"):
        path = os.path.join(project_path, name)
        if os.path.exists(path):
            try:
                configured = configured_discovery_project(path)
            except Exception:  # noqa: BLE001 - a config the CLI cannot render here
                configured = None
            if configured:
                return configured
    folder = re.sub(r"[^A-Za-z0-9_-]+", "-", os.path.basename(project_path)).strip("-")
    return (folder or "dev")[:64]


def project_uses_nats(project_path: str) -> bool | None:
    """Whether the project's config runs the engine on NATS: a top-level
    ``nats:`` block in ``config.local.yaml`` (what docker-compose runs), else in
    ``config.yaml``. None when the project has neither file yet."""
    for name in _PROJECT_CONFIGS:
        path = os.path.join(project_path, name)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as config_file:
                return _NATS_BLOCK.search(config_file.read()) is not None
    return None


def any_config_uses_nats(project_path: str) -> bool:
    """Whether ``config.local.yaml`` or ``config.yaml`` has a top-level
    ``nats:`` block: a project run natively on NATS (`abi dev up` reads
    ``config.yaml``) may keep a classic Docker config."""
    for name in _PROJECT_CONFIGS:
        path = os.path.join(project_path, name)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as config_file:
                if _NATS_BLOCK.search(config_file.read()):
                    return True
    return False


def _print_classic_stack_notice() -> None:
    print(
        "This project runs without NATS (its config has no `nats:` block), so "
        "the stack keeps RabbitMQ and Dagster, and the `nats` service stays "
        "behind the `nats` profile. Dagster and RabbitMQ are legacy and will be "
        "removed in the next major.\n"
        f"To move it to NATS, follow {MIGRATE_TO_NATS_DOC}\n"
    )


def legacy_extras_requirement(project_path: str) -> str | None:
    """The naas-abi-core requirement that adds the legacy extras to the
    project's ``pyproject.toml``, keeping its other extras and version; None
    when it has them already, or has no ``pyproject.toml``."""
    path = Path(project_path) / "pyproject.toml"
    if not path.is_file():
        return None
    with open(path, "rb") as pyproject:
        dependencies = (
            tomllib.load(pyproject).get("project", {}).get("dependencies", [])
        )
    matches = [m for d in dependencies if (m := _CORE_REQUIREMENT.match(d))]
    extras = {
        extra.strip()
        for match in matches
        for extra in (match.group(1) or "").split(",")
        if extra.strip()
    }
    if set(LEGACY_EXTRAS) <= extras:
        return None
    rest = matches[0].group(2).strip() if matches else ""
    return f"naas-abi-core[{','.join(sorted(extras | set(LEGACY_EXTRAS)))}]{rest}"


def ensure_legacy_extras(project_path: str) -> None:
    """Add Dagster and RabbitMQ to a project without NATS that lacks them.

    Before 3.0 naas-abi-core installed them by default; the stack's `dagster`
    service and a `rabbitmq` bus still need them.
    """
    requirement = legacy_extras_requirement(project_path)
    if requirement is None:
        return
    command = ["uv", "add", requirement]
    print(
        "Adding the legacy Dagster and RabbitMQ extras, which this project's "
        f"stack runs on: {shlex.join(command)}"
    )
    if shutil.which("uv") is None:
        print(f"uv is not on PATH: run `{shlex.join(command)}` in {project_path}.")
        return
    if subprocess.run(command, cwd=project_path, check=False).returncode != 0:
        print(
            f"`{shlex.join(command)}` failed (see above): run it in "
            f"{project_path} before starting the stack."
        )


def compose_project_name(project_path: str) -> str:
    """Compose's default project name: the directory basename, lowercased,
    with non-``[a-z0-9_-]`` stripped."""
    base = os.path.basename(os.path.abspath(project_path)).lower()
    return re.sub(r"[^a-z0-9_-]", "", base) or "abi"


def _compose_project_network(project_path: str, name: str = "coding") -> str:
    """A network of the project's compose stack, as Docker names it.

    ``coding`` is the one the coding workspaces attach to, ``ci`` the one CI
    jobs run on: ``<compose project>_<name>``. Users can override
    CODING_WORKSPACE_DOCKER_NETWORK in .env (e.g. when they set
    COMPOSE_PROJECT_NAME).
    """
    return f"{compose_project_name(project_path)}_{name}"


def _copy_coding_templates(deploy_path: str, values: dict[str, object]) -> None:
    """Render the coding-only deploy files (coder/forgejo initdb + runner config).

    Kept in a sibling ``templates/coding`` tree (not ``templates/local``) so the
    base deploy never carries them; copied into ``.deploy`` only with ``--coding``.
    """
    copier = Copier(
        templates_path=os.path.join(
            os.path.dirname(naas_abi_cli.__file__),
            "cli/deploy/templates/coding",
        ),
        destination_path=deploy_path,
    )
    copier.copy(values=values)


def _split_host_and_port(host: str) -> tuple[str, str | None]:
    normalized_host = host.strip()

    if normalized_host.startswith("["):
        bracket_end = normalized_host.find("]")
        if bracket_end == -1:
            return normalized_host, None

        host_part = normalized_host[1:bracket_end]
        remainder = normalized_host[bracket_end + 1 :]
        if remainder.startswith(":") and remainder[1:].isdigit():
            return host_part, remainder[1:]
        return host_part, None

    host_parts = normalized_host.rsplit(":", 1)
    if len(host_parts) == 2 and host_parts[1].isdigit() and ":" not in host_parts[0]:
        return host_parts[0], host_parts[1]

    return normalized_host, None


def _is_localhost_or_ip(host: str) -> bool:
    host_without_port, _ = _split_host_and_port(host)

    if host_without_port.lower() == "localhost":
        return True

    try:
        ip_address(host_without_port)
        return True
    except ValueError:
        return False


def _build_nexus_api_url(
    public_api_host: str,
    public_api_scheme: str | None = None,
    abi_port: str = "9879",
) -> str:
    scheme = public_api_scheme
    if scheme is None:
        scheme = "http" if _is_localhost_or_ip(public_api_host) else "https"

    _, explicit_port = _split_host_and_port(public_api_host)

    if explicit_port is not None:
        return f"{scheme}://{public_api_host}"

    if _is_localhost_or_ip(public_api_host):
        return f"{scheme}://{public_api_host}:{abi_port}"

    return f"{scheme}://{public_api_host}"


def _build_hosts_from_domain(domain: str) -> dict[str, str]:
    normalized_domain = domain.strip().lower()
    return {
        "PUBLIC_WEB_HOST": f"nexus.{normalized_domain}",
        "PUBLIC_API_HOST": f"api.{normalized_domain}",
        "HEADSCALE_SERVER_URL": f"headscale.{normalized_domain}",
        "HEADSCALE_INTERNAL_DOMAIN": f"vpn.{normalized_domain}",
    }


def _print_domain_recap(
    base_domain: str,
    public_api_host: str,
    public_web_host: str,
    nexus_api_url: str,
    include_headscale: bool,
    headscale_server_url: str,
    headscale_internal_domain: str,
    include_coding: bool = False,
) -> None:
    print("\nLocal deploy domain recap")
    print(f"- base domain: {base_domain}")
    print(f"- API host: {public_api_host}")
    print(f"- Nexus host: {public_web_host}")
    print(f"- NEXUS_API_URL: {nexus_api_url}")
    if include_headscale:
        print(f"- Headscale host: {headscale_server_url}")
        print(f"- VPN domain: {headscale_internal_domain}")
    if include_coding:
        print(f"- Coder host: coder.{public_web_host}")
        print(f"- Git host: git.{public_web_host}")
    print()


def _ensure_env_var(env_path: str, key: str, value: str) -> None:
    existing_content = ""
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as env_file:
            existing_content = env_file.read()

    for line in existing_content.splitlines():
        if line.strip().startswith(f"{key}="):
            return

    with open(env_path, "a", encoding="utf-8") as env_file:
        if existing_content and not existing_content.endswith("\n"):
            env_file.write("\n")
        env_file.write(f"{key}={value}\n")


def _replace_env_var(env_path: str, key: str, value: str) -> None:
    with open(env_path, "r", encoding="utf-8") as env_file:
        lines = env_file.read().splitlines()
    lines = [
        f"{key}={value}" if line.strip().startswith(f"{key}=") else line
        for line in lines
    ]
    with open(env_path, "w", encoding="utf-8") as env_file:
        env_file.write("\n".join(lines) + "\n")


def _pin_nexus_web_tag(env_path: str) -> None:
    """Move an older project off a web image tag that moves (``latest``) to
    the release installed with this CLI; a release the project chose stays."""
    current = _get_env_var(env_path, "NEXUS_WEB_TAG")
    if current is None or pinned_web_tag(current) == current:
        return
    pinned = pinned_web_tag(current)
    _replace_env_var(env_path, "NEXUS_WEB_TAG", pinned)
    print(
        f"Updated .env: NEXUS_WEB_TAG={current!r} became {pinned}, the Nexus web "
        "release installed with this CLI. A tag that moves would run whatever "
        "was published last.\n"
    )


def _get_env_var(env_path: str, key: str) -> str | None:
    if not os.path.exists(env_path):
        return None

    with open(env_path, "r", encoding="utf-8") as env_file:
        for line in env_file:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if not stripped.startswith(f"{key}="):
                continue
            return stripped.split("=", 1)[1]

    return None


def _append_local_env_once(source_env_path: str, destination_env_path: str) -> None:
    with open(source_env_path, "r", encoding="utf-8") as source_file:
        source_content = source_file.read()

    if source_content.strip() == "":
        open(destination_env_path, "a", encoding="utf-8").close()
        return

    current_content = ""
    if os.path.exists(destination_env_path):
        with open(destination_env_path, "r", encoding="utf-8") as destination_file:
            current_content = destination_file.read()

    if LOCAL_ENV_MARKER in current_content:
        return

    with open(destination_env_path, "a", encoding="utf-8") as destination_file:
        if current_content and not current_content.endswith("\n"):
            destination_file.write("\n")
        destination_file.write(source_content)


def _read_env_vars(env_path: str) -> dict[str, str]:
    env_vars: dict[str, str] = {}

    if not os.path.exists(env_path):
        return env_vars

    with open(env_path, "r", encoding="utf-8") as env_file:
        for line in env_file:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            env_vars[key] = value

    return env_vars


def _is_dead_admin_password(key: str) -> bool:
    """The admin password an older CLI generated: nothing reads it any more
    (Nexus has no login of its own), so it is not carried over."""
    return key == "NEXUS_USER_ADMIN_PASSWORD" or (
        key.startswith("NEXUS_USER_") and key.endswith("_PASSWORD")
    )


def _merge_local_env_template(
    source_env_path: str,
    destination_env_path: str,
    existing_env_vars: dict[str, str],
) -> None:
    with open(source_env_path, "r", encoding="utf-8") as source_file:
        source_lines = source_file.read().splitlines()

    template_keys: set[str] = set()
    merged_lines: list[str] = []

    for line in source_lines:
        stripped = line.strip()
        if (
            stripped
            and not stripped.startswith("#")
            and "=" in stripped
            and not stripped.startswith("{%")
            and not stripped.startswith("{{")
        ):
            key, value = stripped.split("=", 1)
            template_keys.add(key)
            if key in existing_env_vars:
                merged_lines.append(f"{key}={existing_env_vars[key]}")
                continue
            merged_lines.append(f"{key}={value}")
            continue

        merged_lines.append(line)

    additional_keys = [
        key
        for key in existing_env_vars
        if key not in template_keys and not _is_dead_admin_password(key)
    ]
    if additional_keys:
        if merged_lines and merged_lines[-1].strip() != "":
            merged_lines.append("")
        merged_lines.append("# Preserved custom values from previous .env")
        for key in additional_keys:
            merged_lines.append(f"{key}={existing_env_vars[key]}")

    merged_content = "\n".join(merged_lines)
    if merged_content and not merged_content.endswith("\n"):
        merged_content += "\n"

    with open(destination_env_path, "w", encoding="utf-8") as destination_file:
        destination_file.write(merged_content)


def _backup_local_deploy_files(
    project_path: str,
    deploy_path: str,
    docker_compose_target_path: str,
    local_env_target_path: str,
) -> str | None:
    paths_to_backup = [
        deploy_path,
        docker_compose_target_path,
        local_env_target_path,
    ]
    existing_paths = [path for path in paths_to_backup if os.path.exists(path)]
    if not existing_paths:
        return None

    backup_root = os.path.join(project_path, BACKUP_DIRECTORY)
    backup_timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(backup_root, backup_timestamp)
    # The backup holds a copy of .env: every level its owner's only.
    private_directory(os.path.dirname(backup_root))
    private_directory(backup_root)
    os.makedirs(backup_path, exist_ok=False)
    os.chmod(backup_path, 0o700)
    # The backup holds a copy of .env.
    keep_out_of_git(Path(backup_root).parent)

    for source_path in existing_paths:
        destination_path = os.path.join(backup_path, os.path.basename(source_path))
        if os.path.isdir(source_path):
            shutil.copytree(source_path, destination_path)
        else:
            private_file(destination_path)
            shutil.copyfile(source_path, destination_path)

    return backup_path


def _require_writable_env(path: str) -> None:
    """Fail before writing anything when .env cannot be rewritten: a 2.x
    container running as root rewrites the bind-mounted .env as root."""
    if os.path.exists(path) and not os.access(path, os.W_OK):
        raise click.ClickException(
            f"{path} is not writable by this user (a container running as root "
            "rewrote it). Give it back, then run the command again:\n"
            f"  sudo chown {os.getuid()}:{os.getgid()} {shlex.quote(path)}"
        )


# The lines older projects' config.local.yaml reach the stack's Redis, Qdrant
# and NATS monitoring with, from before these took credentials or moved to the
# nats-monitor network. `abi deploy local` rewrites them in place.
_OLD_REDIS_URL = re.compile(
    r'^([ \t]*redis_url:[ \t]*)"redis://redis:6379"[ \t]*$', re.MULTILINE
)
_QDRANT_WITHOUT_KEY = re.compile(
    r'^(?P<indent>[ \t]*)host:[ \t]*"qdrant"\n(?P=indent)port:[ \t]*6333[ \t]*\n'
    r"(?!(?P=indent)api_key:)",
    re.MULTILINE,
)
_OLD_MONITORING_URL = re.compile(
    r'^([ \t]*monitoring_url:[ \t]*)"http://nats:8222"', re.MULTILINE
)
# The plain-HTTP origins older projects listed in api.cors_origins. The stack
# is served over TLS (Caddy, Traefik): a credentialed http:// origin would let
# a network attacker read the API as the user.
_PLAIN_HTTP_ORIGIN = re.compile(
    r'^[ \t]*-[ \t]*"http://\{\{ secret\.PUBLIC_(?:WEB|API)_HOST \}\}"[ \t]*\n',
    re.MULTILINE,
)


def _configured_admin(project_path: str) -> str:
    """The first superadmin of the project's config.local.yaml, else ""."""
    path = os.path.join(project_path, "config.local.yaml")
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as config_file:
        admins = configured_superadmins(config_file.read())
    return admins[0] if admins else ""


def refuse_placeholder_admins(project_path: str) -> None:
    """Refuse to deploy a project whose config.local.yaml makes an address that
    receives no mail its platform administrator: nobody would get its sign-in
    codes, and every such project would share it."""
    path = os.path.join(project_path, "config.local.yaml")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as config_file:
        admins = configured_superadmins(config_file.read())
    placeholders = [email for email in admins if is_placeholder_address(email)]
    if placeholders:
        edits = "\n".join(
            f'  - email: "{email}"  ->  - email: "<the administrator\'s address>"\n'
            f'    owner_email: "{email}"  ->  owner_email: "<the administrator\'s address>"'
            for email in placeholders
        )
        raise click.ClickException(
            f"config.local.yaml makes {', '.join(placeholders)} a platform "
            "administrator: that address receives no mail, so nobody would get its "
            "sign-in codes. In config.local.yaml, under the Nexus module's "
            "`nexus_config:`, replace it everywhere (`users:` and each "
            "`owner_email:`):\n"
            + edits
            + "\nthen run the command again. `abi dev` keeps accepting it."
        )


def upgrade_data_service_config(text: str) -> str:
    """``text`` (a config) with the stack's Redis password, Qdrant API key and
    NATS monitoring address, and without the plain-HTTP CORS origins, where it
    has the lines older projects shipped."""
    text = _PLAIN_HTTP_ORIGIN.sub("", text)
    text = _OLD_REDIS_URL.sub(
        r'\1"redis://:{{ secret.REDIS_PASSWORD }}@redis:6379"', text
    )
    text = _QDRANT_WITHOUT_KEY.sub(
        lambda m: (
            m.group(0) + m.group("indent") + 'api_key: "{{ secret.QDRANT_API_KEY }}"\n'
        ),
        text,
    )
    return _OLD_MONITORING_URL.sub(r'\1"http://nats-monitor:8222"', text)


def _image_name(image: str) -> str:
    """``registry/name`` of an image reference, without tag or digest."""
    name = image.split("@", 1)[0]
    last = name.rsplit("/", 1)
    if ":" in last[-1]:
        name = name[: name.rindex(":")]
    return name.removeprefix("docker.io/").removeprefix("library/")


def _unpinned_images(compose_text: str) -> list[str]:
    """The images of the stack's own services (those the templates pull,
    and the stain Fuseki of before) named without a digest. An image the
    templates never name is the user's own service: theirs to pin, and
    `--regenerate` would drop it."""
    own = {_image_name(image) for image in stack_images().values()}
    own.add("stain/jena-fuseki")
    return [
        image
        for image in re.findall(r"(?m)^\s*image:\s*(\S+)", compose_text)
        if not image.startswith("${")
        and "@sha256:" not in image
        and _image_name(image) in own
    ]


def outdated_stack(compose_text: str) -> list[str]:
    """What a project's docker-compose.yml lacks that this CLI's config and
    .env rely on: one line per missing piece, empty when it is current."""
    missing = []
    if "\n  redis:\n" in compose_text and "REDIS_PASSWORD" not in compose_text:
        missing.append("Redis runs without REDIS_PASSWORD")
    if (
        "\n  qdrant:\n" in compose_text
        and "QDRANT__SERVICE__API_KEY" not in compose_text
    ):
        missing.append("Qdrant runs without QDRANT_API_KEY")
    if "\n  fuseki:\n" in compose_text and "ENGINE_PASSWORD" not in compose_text:
        missing.append("Fuseki has no engine user")
    if "\n  nats:\n" in compose_text and "nats-monitor" not in compose_text:
        missing.append("the broker has no nats-monitor network")
    if "\n  coder:\n" in compose_text and "coder-owner" not in compose_text:
        missing.append("coding workspaces and CI jobs have no networks of their own")
    if "\n  act-runner:\n" in compose_text and "ci-docker" not in compose_text:
        missing.append("CI jobs reach the host's Docker without the guard")
    if re.search(r'DOCKER_GUARD_NAME: "(coder|ci)"', compose_text):
        missing.append("the Docker guards share their names with other stacks")
    if (
        "\n  coder-docker:\n" in compose_text
        and "DOCKER_GUARD_HUBS" not in compose_text
    ):
        missing.append("coding workspaces share one network")
    unpinned = _unpinned_images(compose_text)
    if unpinned:
        missing.append(
            "the stack pulls its images by tags that move (" + ", ".join(unpinned) + ")"
        )
    if "\n  headscale:\n" in compose_text and "acl.hujson" not in compose_text:
        missing.append("headscale has no ACL policy mounted")
    if "\n  abi:\n" in compose_text:
        if "ENVIRONMENT=production" not in compose_text:
            missing.append(
                "the engine runs with development settings (no ENVIRONMENT=production: "
                "public API docs, plain-HTTP origins, no HSTS)"
            )
        if "FORWARDED_ALLOW_IPS" not in compose_text:
            missing.append(
                "the API takes forwarded client addresses from every private network "
                "(no FORWARDED_ALLOW_IPS)"
            )
    return missing


def refuse_outdated_stack(project_path: str) -> None:
    """Stop before anything is written when the project's docker-compose.yml
    predates what the configs and .env this command writes rely on: the
    stack would start against them and fail."""
    compose = os.path.join(project_path, "docker-compose.yml")
    if not os.path.exists(compose):
        return
    with open(compose, "r", encoding="utf-8") as compose_file:
        missing = outdated_stack(compose_file.read())
    if missing:
        raise click.ClickException(
            "docker-compose.yml was written by an older `abi deploy local`: "
            + "; ".join(missing)
            + ". Run `abi deploy local --regenerate`: it rewrites the stack and "
            "its config lines, keeps the values of .env, and backs up the "
            "previous files in .abi-backups/deploy-local/ (reapply your own "
            "edits from there). Nothing was changed."
        )


def upgrade_project_config(project_path: str) -> None:
    """Point an older project's config.local.yaml at the stack's credentials."""
    path = os.path.join(project_path, "config.local.yaml")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as config_file:
        text = config_file.read()
    upgraded = upgrade_data_service_config(text)
    if upgraded == text:
        return
    with open(path, "w", encoding="utf-8") as config_file:
        config_file.write(upgraded)
    print(
        "Updated config.local.yaml: the engine now reaches Redis with "
        "REDIS_PASSWORD, Qdrant with QDRANT_API_KEY and the broker's monitoring "
        "port at nats-monitor:8222, and trusts the https origins of its hosts "
        "only.\n"
    )


def setup_local_deploy(
    project_path: str,
    include_headscale: bool = False,
    include_coding: bool = False,
    base_domain: str | None = None,
    regenerate: bool = False,
    backup: bool = True,
    nats: bool | None = None,
    admin_email: str | None = None,
) -> None:
    """Render the docker-compose stack into ``project_path``.

    ``admin_email`` is the platform administrator (`abi new project` asks
    for it); by default, the superadmin of the project's config.local.yaml.

    ``nats`` picks the stack: True runs the engine on the `nats` service (no
    RabbitMQ, no Dagster), False keeps the classic stack. None (``abi deploy
    local``) follows the project's config, so regenerating an older project
    never switches it to NATS; a directory without a config gets NATS.
    """
    project_path = os.path.abspath(os.path.expanduser(project_path))
    _require_writable_env(os.path.join(project_path, ".env"))
    if not regenerate:
        refuse_outdated_stack(project_path)
    # .env holds the stack's secrets: its owner's only, before anything is
    # written to it.
    os.makedirs(project_path, exist_ok=True)
    private_file(os.path.join(project_path, ".env"))
    # An engine before the sidecar wrote its own keys (iam/..., idp/...) into
    # .env, and docker compose refuses the file since: move them out first.
    from naas_abi_core.services.secret.adaptors.secondary.dotenv_secret_secondaryadaptor import (
        move_keys_to_sidecar,
    )

    move_keys_to_sidecar(os.path.join(project_path, ".env"))
    if nats is None:
        detected = project_uses_nats(project_path)
        nats = True if detected is None else detected
        if not nats:
            _print_classic_stack_notice()

    deploy_path = os.path.join(project_path, ".deploy")
    docker_compose_template_path = os.path.join(deploy_path, "docker-compose.yml")
    docker_compose_target_path = os.path.join(project_path, "docker-compose.yml")
    local_env_template_path = os.path.join(deploy_path, ".env")
    local_env_target_path = os.path.join(project_path, ".env")

    selected_base_domain = base_domain
    if selected_base_domain is None:
        selected_base_domain = Prompt.ask(
            f"Base domain (example: {DEFAULT_ENV_VALUES['BASE_DOMAIN']})",
            default=DEFAULT_ENV_VALUES["BASE_DOMAIN"],
        )

    generated_hosts = _build_hosts_from_domain(selected_base_domain)
    public_web_host = generated_hosts["PUBLIC_WEB_HOST"]
    public_api_host = generated_hosts["PUBLIC_API_HOST"]
    headscale_server_url = generated_hosts["HEADSCALE_SERVER_URL"]
    headscale_internal_domain = generated_hosts["HEADSCALE_INTERNAL_DOMAIN"]
    nexus_api_url = _build_nexus_api_url(public_api_host=public_api_host)

    _print_domain_recap(
        base_domain=selected_base_domain,
        public_api_host=public_api_host,
        public_web_host=public_web_host,
        nexus_api_url=nexus_api_url,
        include_headscale=include_headscale,
        headscale_server_url=headscale_server_url,
        headscale_internal_domain=headscale_internal_domain,
        include_coding=include_coding,
    )

    coding_network = _compose_project_network(project_path)
    ci_network = _compose_project_network(project_path, "ci")

    template_values = {
        **default_env_values(),
        # The third-party images, by version and digest.
        "IMAGES": stack_images(),
        **generated_hosts,
        "NEXUS_API_URL": nexus_api_url,
        "INCLUDE_HEADSCALE": include_headscale,
        "INCLUDE_CODING": include_coding,
        "NATS": nats,
        # The discovery project the stack's modules register in (the built-in
        # identity provider's service account is module/<project>/idp).
        "DISCOVERY_PROJECT": _discovery_project(project_path),
        "CODING_WORKSPACE_DOCKER_NETWORK": coding_network,
        "CODING_CI_DOCKER_NETWORK": ci_network,
        # Names the stack's Docker guards (<project>-coder, <project>-ci).
        "COMPOSE_PROJECT": compose_project_name(project_path),
        "NEXUS_USER_ADMIN_EMAIL": admin_email or _configured_admin(project_path),
        "POSTGRES_PASSWORD": str(uuid4()),
        "MINIO_ROOT_PASSWORD": str(uuid4()),
        "RABBITMQ_PASSWORD": str(uuid4()),
        "FUSEKI_ADMIN_PASSWORD": str(uuid4()),
        "FUSEKI_ENGINE_PASSWORD": generate_data_service_secret(),
        "REDIS_PASSWORD": generate_data_service_secret(),
        "QDRANT_API_KEY": generate_data_service_secret(),
        "ABI_API_KEY": str(uuid4()),
    }

    existing_env_vars = _read_env_vars(local_env_target_path)

    if regenerate:
        backup_path = None
        if backup:
            backup_path = _backup_local_deploy_files(
                project_path=project_path,
                deploy_path=deploy_path,
                docker_compose_target_path=docker_compose_target_path,
                local_env_target_path=local_env_target_path,
            )
            if backup_path is not None:
                print(f"Backed up previous local deploy files to {backup_path}")

        if os.path.exists(deploy_path):
            shutil.rmtree(deploy_path)

    if regenerate or not os.path.exists(deploy_path):
        os.makedirs(deploy_path, exist_ok=False)

        copier = Copier(
            templates_path=os.path.join(
                os.path.dirname(naas_abi_cli.__file__), "cli/deploy/templates/local"
            ),
            destination_path=deploy_path,
        )
        copier.copy(values=template_values)

    if os.path.exists(docker_compose_template_path):
        if regenerate and os.path.exists(docker_compose_target_path):
            os.remove(docker_compose_target_path)

        if os.path.exists(docker_compose_target_path):
            os.remove(docker_compose_template_path)
        else:
            shutil.move(docker_compose_template_path, docker_compose_target_path)

    if os.path.exists(local_env_template_path):
        if regenerate:
            _merge_local_env_template(
                source_env_path=local_env_template_path,
                destination_env_path=local_env_target_path,
                existing_env_vars=existing_env_vars,
            )
        else:
            _append_local_env_once(local_env_template_path, local_env_target_path)
        os.remove(local_env_template_path)

    for key, value in default_env_values().items():
        if not include_headscale and key.startswith("HEADSCALE_"):
            continue
        if key in {"PUBLIC_WEB_HOST", "PUBLIC_API_HOST"}:
            continue
        if key in {"BASE_DOMAIN", "HEADSCALE_SERVER_URL", "HEADSCALE_INTERNAL_DOMAIN"}:
            continue
        _ensure_env_var(local_env_target_path, key, value)

    _pin_nexus_web_tag(local_env_target_path)
    _ensure_env_var(local_env_target_path, "PUBLIC_WEB_HOST", public_web_host)
    _ensure_env_var(local_env_target_path, "PUBLIC_API_HOST", public_api_host)
    if include_headscale:
        _ensure_env_var(
            local_env_target_path, "HEADSCALE_SERVER_URL", headscale_server_url
        )
        _ensure_env_var(
            local_env_target_path,
            "HEADSCALE_INTERNAL_DOMAIN",
            headscale_internal_domain,
        )

    for key in RANDOM_ENV_KEYS:
        _ensure_env_var(local_env_target_path, key, str(uuid4()))
    # The API refuses a placeholder or a short key: an older .env's is replaced,
    # and the line the first run appends below an existing one is dropped.
    ensure_api_key(Path(local_env_target_path))

    # Fuseki, Redis and Qdrant refuse to start without their credentials.
    ensure_data_service_secrets(Path(local_env_target_path))
    upgrade_project_config(project_path)
    # The NATS broker's users (nats.conf), also when the nats profile is off,
    # and the account seed its auth callout signs admitted modules with.
    ensure_nats_passwords(Path(local_env_target_path))
    ensure_nats_callout_seed(Path(local_env_target_path))
    # The secret of the client ABI signs in to the built-in identity provider
    # with: the engine's config and the `idp` service both read it from .env.
    ensure_idp_client_secret(Path(local_env_target_path))
    # The key the `idp` service logs in with; the engine registers it at boot.
    ensure_idp_service_key(Path(local_env_target_path))

    persisted_public_api_host = (
        _get_env_var(local_env_target_path, "PUBLIC_API_HOST")
        or DEFAULT_ENV_VALUES["PUBLIC_API_HOST"]
    )
    public_api_scheme = _get_env_var(local_env_target_path, "PUBLIC_API_SCHEME")
    _ensure_env_var(
        local_env_target_path,
        "NEXUS_API_URL",
        _build_nexus_api_url(
            public_api_host=persisted_public_api_host,
            public_api_scheme=public_api_scheme,
        ),
    )

    if include_headscale:
        _copy_headscale_templates(deploy_path, values=template_values)
        _ensure_headscale_service(docker_compose_target_path)

    if include_coding:
        _copy_coding_templates(deploy_path, values=template_values)
        # Coding-workspaces env, generated ONCE and preserved across regenerates
        # (via _ensure_env_var, which never overwrites an existing key). The
        # coding-init one-shot service mints the two admin *tokens* on first `up`
        # from these admin passwords; the runner secret is a random 40-hex shared
        # between Forgejo and the act-runner. Only the passwords/secret are truly
        # secret — emails/usernames/org are conventional defaults.
        coding_env = {
            "CODER_ACCESS_URL": CODER_ACCESS_URL,
            "CODING_WORKSPACE_DOCKER_NETWORK": coding_network,
            "CODING_FORGEJO_ORG": "abi",
            "CODER_ADMIN_EMAIL": "admin@example.com",
            "CODER_ADMIN_USERNAME": "admin",
            "FORGEJO_ADMIN_EMAIL": "admin@example.com",
            "FORGEJO_ADMIN_USERNAME": "forgejo-admin",
            # Random, complexity-safe (upper+lower+digit+special) admin passwords.
            "CODER_ADMIN_PASSWORD": f"Abi1!{secrets.token_urlsafe(24)}",
            "FORGEJO_ADMIN_PASSWORD": f"Abi1!{secrets.token_urlsafe(24)}",
            # Forgejo runner registration is a 40-char hex shared secret.
            "FORGEJO_RUNNER_REGISTRATION_TOKEN": secrets.token_hex(20),
            # Minted by coding-init on first `up`; start blank.
            "CODER_ADMIN_TOKEN": "",
            "FORGEJO_ADMIN_TOKEN": "",
        }
        # Older projects reached coderd through the host's published port,
        # which is now bound to this machine only.
        # Workspaces used to join the stack's own network, with its data
        # services: move them to the `coding` network.
        if _get_env_var(
            local_env_target_path, "CODING_WORKSPACE_DOCKER_NETWORK"
        ) == _compose_project_network(project_path, "abi-network"):
            _replace_env_var(
                local_env_target_path, "CODING_WORKSPACE_DOCKER_NETWORK", coding_network
            )
        if _get_env_var(local_env_target_path, "CODER_ACCESS_URL") == (
            _OLD_CODER_ACCESS_URL
        ):
            _replace_env_var(
                local_env_target_path, "CODER_ACCESS_URL", CODER_ACCESS_URL
            )
        for key, value in coding_env.items():
            _ensure_env_var(local_env_target_path, key, value)
