import os
import subprocess
from uuid import uuid4

import click
import requests
from naas_abi_core import logger
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    EngineConfiguration,
)
from pydantic import BaseModel
from rich.console import Console
from rich.markdown import Markdown

from .build_context import ensure_build_context_excludes
from .dokploy import DokployDeployError, setup_dokploy_deploy
from .local import (
    ensure_legacy_extras,
    project_uses_nats,
    refuse_placeholder_admins,
    setup_local_deploy,
)


@click.group("deploy")
def deploy():
    pass


class Container(BaseModel):
    name: str
    image: str
    port: int
    cpu: str
    memory: str
    env: dict


class Space(BaseModel):
    name: str
    containers: list[Container]


class NaasAPIClient:
    naas_api_key: str
    base_url: str

    def __init__(self, naas_api_key: str):
        self.naas_api_key = naas_api_key
        self.base_url = "https://api.naas.ai"

    def create_registry(self, name: str):
        response = requests.post(
            f"{self.base_url}/registry/",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
            json={"name": name},
        )
        if response.status_code == 409:
            return self.get_registry(name)
        response.raise_for_status()
        return response.json()

    def get_registry(self, name: str):
        response = requests.get(
            f"{self.base_url}/registry/{name}",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
        )
        response.raise_for_status()
        return response.json()

    def get_registry_credentials(self, name: str):
        response = requests.get(
            f"{self.base_url}/registry/{name}/credentials",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
        )
        response.raise_for_status()
        return response.json()

    def update_space(self, space: Space) -> dict:
        response = requests.put(
            f"{self.base_url}/space/{space.name}",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
            json=space.model_dump(),
        )
        response.raise_for_status()
        return response.json()

    def create_space(self, space: Space) -> dict:
        response = requests.post(
            f"{self.base_url}/space/",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
            json=space.model_dump(),
        )

        if response.status_code == 409:
            return self.update_space(space)
        elif response.status_code == 402:
            raise click.ClickException(
                "You must have an active subscription to create a space on naas.ai."
            )

        response.raise_for_status()
        return response.json()

    def get_space(self, name: str) -> dict:
        response = requests.get(
            f"{self.base_url}/space/{name}",
            headers={"Authorization": f"Bearer {self.naas_api_key}"},
        )
        response.raise_for_status()
        return response.json()


class NaasDeployer:
    image_name: str

    naas_api_client: NaasAPIClient

    def __init__(self, configuration: EngineConfiguration):
        self.configuration = configuration
        self.image_name = str(uuid4())
        if configuration.deploy is None:
            # Fail fast with a clear, user-facing error instead of an assertion.
            raise click.ClickException(
                "Deploy configuration is missing; please add a deploy section before running this command."
            )
        self.naas_api_client = NaasAPIClient(configuration.deploy.naas_api_key)

    def docker_build(self, image_name: str):
        subprocess.run(
            ["docker", "build", "-t", image_name, ".", "--platform", "linux/amd64"],
            check=False,
        )

    def deploy(self):
        assert self.configuration.deploy is not None
        registry = self.naas_api_client.create_registry(
            self.configuration.deploy.space_name
        )

        uid = str(uuid4())

        # The image is pushed to a registry: no .env, backup, overlay or key
        # of the project goes into it, at any depth.
        if ensure_build_context_excludes(os.getcwd()):
            click.echo(
                "Updated .dockerignore: secrets and local state (every .env, "
                ".abi-backups/, .abi/dev/, .abi/stack/, keys) stay out of the image."
            )
        image_name = f"{registry['registry']['uri']}:{uid}"
        self.docker_build(image_name)
        credentials = self.naas_api_client.get_registry_credentials(
            self.configuration.deploy.space_name
        )
        # The password on stdin: on the command line, any user of the machine
        # reads it in the process list.
        subprocess.run(
            [
                "docker",
                "login",
                "-u",
                credentials["credentials"]["username"],
                "--password-stdin",
                registry["registry"]["uri"],
            ],
            input=credentials["credentials"]["password"].encode("utf-8"),
            check=False,
        )
        subprocess.run(["docker", "push", image_name], check=False)

        # Shell pipe required to extract digest via cut; image_name is a
        # registry URI constructed from trusted config, not user-controlled input.
        image_sha = (
            subprocess.run(  # nosec B602
                "docker inspect --format='{{index .RepoDigests 0}}' "
                + image_name
                + " | cut -d'@' -f2",
                shell=True,
                capture_output=True,
                check=False,
            )
            .stdout.strip()
            .decode("utf-8")
        )

        if image_sha is None or image_sha == "":
            raise click.ClickException(
                "Failed to get image SHA. Please check if the image is correctly built and pushed to the registry."
            )

        image_name_with_sha = f"{image_name.replace(':' + uid, '')}@{image_sha}"

        self.naas_api_client.create_space(
            Space(
                name=self.configuration.deploy.space_name,
                containers=[
                    Container(
                        name="api",
                        image=image_name_with_sha,
                        port=9879,
                        cpu="1",
                        memory="1Gi",
                        env=self.configuration.deploy.env,
                    )
                ],
            )
        )

        self.naas_api_client.get_space(self.configuration.deploy.space_name)

        Console().print(
            Markdown(f"""
# Deployment successful

- Space: {self.configuration.deploy.space_name}
- Image: {image_name_with_sha}
- URL: https://{self.configuration.deploy.space_name}.default.space.naas.ai

                                 """)
        )


def _get_configuration(env: str):
    # Set the ENV environment variable for the EngineConfiguration.load_configuration() to load the correct configuration file.
    os.environ["ENV"] = env

    configuration: EngineConfiguration = EngineConfiguration.load_configuration()

    if configuration.deploy is None:
        logger.error(
            "Deploy configuration not found in the yaml configuration file. Please add a deploy section to the configuration file."
        )
        raise click.ClickException("Missing deploy configuration; aborting.")

    return configuration


@deploy.command("naas")
@click.option(
    "-e",
    "--env",
    type=str,
    default="prod",
    help="Environment to use (default: prod). This is used to know which configuration file to load. (config.prod.yaml, config.yaml, ...)",
)
def naas(env: str):
    configuration = _get_configuration(env)

    deployer = NaasDeployer(configuration)
    deployer.deploy()


@deploy.command("local")
@click.option(
    "-e",
    "--env",
    type=str,
    default="local",
    help="Environment to use (default: local). This is used to know which configuration file to load. (config.local.yaml, config.yaml, ...)",
)
@click.option(
    "--regenerate",
    is_flag=True,
    default=False,
    help="Regenerate local deploy files from latest templates.",
)
@click.option(
    "--no-backup",
    is_flag=True,
    default=False,
    help="Do not create a backup before regeneration.",
)
@click.option(
    "--headscale",
    is_flag=True,
    default=False,
    help="Include Headscale service and configuration in local deploy.",
)
@click.option(
    "--coding",
    is_flag=True,
    default=False,
    help="Include coding workspaces (Coder + Forgejo + Actions CI): services, "
    "Caddy routes, DB init, and .env scaffolding.",
)
def local_deploy(
    env: str, regenerate: bool, no_backup: bool, headscale: bool, coding: bool
):
    """Write the project's docker-compose stack.

    A project whose config has a `nats:` block runs on the `nats` service. One
    without it keeps the classic stack, with Dagster and RabbitMQ (legacy, to be
    removed in the next major), and gets the naas-abi-core[dagster,rabbitmq]
    extras they need added to its pyproject.toml.
    """
    project_path = os.getcwd()
    refuse_placeholder_admins(project_path)
    setup_local_deploy(
        project_path,
        include_headscale=headscale,
        include_coding=coding,
        regenerate=regenerate,
        backup=not no_backup,
    )
    if project_uses_nats(project_path) is False:
        ensure_legacy_extras(project_path)


@deploy.command("dokploy")
@click.option(
    "--domain",
    type=str,
    default=None,
    help="Base domain: Nexus at nexus.<domain>, the API at api.<domain>. "
    "Prompted on the first run; later runs keep the hosts in .env.dokploy.",
)
@click.option(
    "--coding",
    is_flag=True,
    default=False,
    help="Include coding workspaces (Coder + Forgejo + Actions CI).",
)
@click.option(
    "--regenerate",
    is_flag=True,
    default=False,
    help="Generate new secrets in .env.dokploy, keeping the hosts, settings and "
    "your own keys (the previous file is backed up).",
)
@click.option(
    "--wildcard-cert-resolver",
    type=str,
    default=None,
    help="With --coding: the DNS-challenge resolver in Dokploy's Traefik that "
    "issues the *.coder wildcard certificate. Kept on later runs.",
)
@click.option(
    "--headscale",
    is_flag=True,
    default=False,
    hidden=True,
)
def dokploy_deploy(
    domain: str | None,
    coding: bool,
    regenerate: bool,
    wildcard_cert_resolver: str | None,
    headscale: bool,
):
    """Render docker-compose.dokploy.yml and .env.dokploy for a Dokploy server."""
    if headscale:
        raise click.ClickException(
            "--headscale is not supported on Dokploy yet: deploy Headscale "
            "separately, or use `abi deploy local --headscale`."
        )
    refuse_placeholder_admins(os.getcwd())
    try:
        setup_dokploy_deploy(
            os.getcwd(),
            domain=domain,
            include_coding=coding,
            regenerate=regenerate,
            wildcard_cert_resolver=wildcard_cert_resolver,
        )
    except DokployDeployError as error:
        raise click.ClickException(str(error)) from error


# `abi new module` declares remote modules in the override file, which
# `--regenerate` never rewrites. `--file` turns off Compose's own lookup of it.
COMPOSE_OVERRIDE = "docker-compose.override.yml"


def _compose_command(*args: str) -> list[str]:
    files = ["--file", "docker-compose.yml"]
    if os.path.exists(COMPOSE_OVERRIDE):
        files += ["--file", COMPOSE_OVERRIDE]
    return [
        "docker",
        "compose",
        *files,
        "--env-file",
        ".env",
        "--profile",
        "infrastructure",
        "--profile",
        "container",
        *args,
    ]


@deploy.command("local-up")
@click.option(
    "-d",
    "--detach",
    is_flag=True,
    default=False,
    help="Run containers in the background.",
)
def local_up(detach: bool):
    cmd = _compose_command("up")
    if detach:
        cmd.append("-d")
    print(" ".join(cmd))
    subprocess.run(cmd, check=False)


@deploy.command("local-down")
@click.option(
    "-v",
    "--volumes",
    is_flag=True,
    default=False,
    help="Remove volumes along with the containers.",
)
def local_down(volumes: bool):
    cmd = _compose_command("down")
    if volumes:
        cmd.append("-v")
    subprocess.run(cmd, check=False)


@deploy.command("local-logs")
def local_logs():
    subprocess.run(_compose_command("logs", "-f"), check=False)
