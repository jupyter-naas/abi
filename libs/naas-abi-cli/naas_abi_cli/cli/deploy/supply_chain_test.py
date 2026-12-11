"""Where the images of every stack come from (#915, H5).

Every image a stack pulls is named by its version and its digest, every image the
project builds starts from such an image, and nothing a build downloads runs
unchecked: no `curl ... | sh`, a checksum for each download, hashes for each
package pip installs from an index. Dependabot keeps the pins current.

Covers every Compose file of the repository (the CLI's local and Dokploy
templates as `abi deploy local` and `abi deploy dokploy` render them, the
repository's own stack, the Nexus development stack) and every Dockerfile of the
audit's scope. The marketplace packages are out of it (#904): their images are
audited on their own.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import jinja2
import pytest
import yaml

from naas_abi_cli.cli.deploy import images as images_module
from naas_abi_cli.cli.deploy.dokploy import setup_dokploy_deploy
from naas_abi_cli.cli.deploy.images import (
    IMAGES_FILE,
    nexus_web_tag,
    release_tag,
    stack_images,
)
from naas_abi_cli.cli.deploy.local import (
    DEFAULT_ENV_VALUES,
    default_env_values,
    outdated_stack,
    setup_local_deploy,
)

REPO = Path(__file__).resolve().parents[5]
TEMPLATES = Path(__file__).resolve().parent / "templates"
OUT_OF_SCOPE = ("libs/naas-abi-marketplace",)

DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
# Tags that move to another release: a pin names a version.
MOVING_TAGS = {"latest", "stable", "edge", "nightly", "main", "master"}
# The project's own web image: its tag is the naas-abi release the CLI was
# installed with (the release workflow publishes one per version).
NEXUS_WEB = "${NEXUS_WEB_IMAGE}:${NEXUS_WEB_TAG}"

_CONFIG = """\
api:
  title: demo
nats:
  nats_url: "nats://engine:{{ secret.NATS_ENGINE_PASSWORD }}@nats:4222"
  auth_callout:
    nats_url: "nats://auth:{{ secret.NATS_AUTH_PASSWORD }}@nats:4222"
    issuer_seed: "{{ secret.NATS_AUTH_CALLOUT_SEED }}"
services:
  secret:
    secret_adapters:
      - adapter: "dotenv"
        config: {}
"""


# --------------------------------------------------------------- the stacks


def _local(tmp_path: Path, name: str, **kwargs) -> Path:
    project = tmp_path / name
    project.mkdir()
    setup_local_deploy(str(project), base_domain="localhost", **kwargs)
    return project


def _dokploy(tmp_path: Path, name: str, **kwargs) -> Path:
    project = tmp_path / name
    project.mkdir()
    (project / "config.local.yaml").write_text(_CONFIG, encoding="utf-8")
    (project / "Dockerfile").write_text(
        (
            REPO / "libs/naas-abi-cli/naas_abi_cli/cli/new/templates/project/Dockerfile"
        ).read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    setup_dokploy_deploy(str(project), domain="example.com", **kwargs)
    return project


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Each stack as its command writes it: {name: compose file}."""
    tmp = tmp_path_factory.mktemp("stacks")
    stacks: dict[str, Path] = {}
    for name, kwargs in {
        "local": {"nats": True},
        "local-coding-headscale": {
            "nats": True,
            "include_coding": True,
            "include_headscale": True,
        },
        "local-classic": {"nats": False},
    }.items():
        stacks[name] = _local(tmp, name, **kwargs) / "docker-compose.yml"
    for name, kwargs in {
        "dokploy": {},
        "dokploy-coding": {"include_coding": True},
        "dokploy-classic-coding": {"nats": False, "include_coding": True},
        "dokploy-classic": {"nats": False},
    }.items():
        stacks[name] = _dokploy(tmp, name, **kwargs) / "docker-compose.dokploy.yml"
    stacks["root"] = REPO / "docker-compose.yml"
    stacks["nexus-dev"] = REPO / "libs/naas-abi/naas_abi/apps/nexus/docker-compose.yml"
    return stacks


STACK_NAMES = [
    "local",
    "local-coding-headscale",
    "local-classic",
    "dokploy",
    "dokploy-coding",
    "dokploy-classic-coding",
    "dokploy-classic",
    "root",
    "nexus-dev",
]


def _services(path: Path) -> dict[str, dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["services"]


def _pinned(reference: str) -> str | None:
    """Why ``reference`` is no pin, or None when it names a version and a digest."""
    if not DIGEST.search(reference):
        return f"{reference}: no digest"
    name = reference.split("@", 1)[0]
    last = name.rsplit("/", 1)[-1]
    if ":" not in last:
        return f"{reference}: no version tag"
    tag = last.split(":", 1)[1]
    if tag in MOVING_TAGS or not re.search(r"\d", tag):
        return f"{reference}: tag {tag!r} moves to other releases"
    return None


@pytest.mark.parametrize("stack", STACK_NAMES)
def test_every_stack_image_is_pinned_by_version_and_digest(
    rendered: dict[str, Path], stack: str
) -> None:
    problems = []
    for name, service in _services(rendered[stack]).items():
        image = service.get("image")
        if image is None:
            assert "build" in service, name
            continue
        if image == NEXUS_WEB:
            continue
        problem = _pinned(image)
        if problem:
            problems.append(f"{name}: {problem}")
    assert problems == []


@pytest.mark.parametrize("stack", STACK_NAMES)
def test_no_stack_asks_the_registry_again_at_every_start(
    rendered: dict[str, Path], stack: str
) -> None:
    always = [
        name
        for name, service in _services(rendered[stack]).items()
        if service.get("pull_policy") == "always"
    ]
    assert always == []


def test_nexus_web_runs_the_release_the_cli_was_installed_with() -> None:
    assert nexus_web_tag() == release_tag(version("naas-abi"))
    assert default_env_values()["NEXUS_WEB_TAG"] == nexus_web_tag()
    assert "NEXUS_WEB_TAG" not in DEFAULT_ENV_VALUES


@pytest.mark.parametrize(
    ("installed", "published"),
    [
        ("7.8.0", "7.8.0"),
        # semantic-release tags the dev channel `naas-abi-v1.0.6-dev.1`; the
        # package's metadata holds the PEP 440 form of it.
        ("1.0.6.dev1", "1.0.6-dev.1"),
        ("2.0.0rc2", "2.0.0-rc.2"),
        ("2.0.0a1", "2.0.0-alpha.1"),
        ("2.0.0b3", "2.0.0-beta.3"),
    ],
)
def test_nexus_web_runs_the_tag_the_release_workflow_publishes(
    installed: str, published: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The workflow tags the image with the git tag's version
    (`${RELEASE_TAG#naas-abi-v}`), not the PEP 440 form."""
    workflow = (REPO / ".github/workflows/build_nexus_web_container.yml").read_text(
        encoding="utf-8"
    )
    # The prepare job's output, which every later job tags with.
    assert 'echo "version=${RELEASE_TAG#naas-abi-v}"' in workflow
    assert '-t "${IMAGE}:${VERSION}"' in workflow
    monkeypatch.setattr(images_module, "version", lambda _name: installed)
    assert images_module.nexus_web_tag() == published


def test_every_command_starts_without_the_naas_abi_metadata(tmp_path: Path) -> None:
    """The web tag is read when a deploy needs it: without the metadata of
    naas-abi, `abi --help` still works."""
    script = (
        "import importlib.metadata as metadata\n"
        "real = metadata.version\n"
        "def version(name):\n"
        "    if name == 'naas-abi':\n"
        "        raise metadata.PackageNotFoundError(name)\n"
        "    return real(name)\n"
        "metadata.version = version\n"
        "from click.testing import CliRunner\n"
        "from naas_abi_cli.cli import _main\n"
        "result = CliRunner().invoke(_main, ['--help'])\n"
        "assert result.exit_code == 0, result.output\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        cwd=tmp_path,
    )
    assert result.stdout.strip() == "ok", result.stderr


@pytest.mark.parametrize("stack", ["local", "dokploy"])
def test_nexus_web_is_the_only_image_named_by_a_variable(
    rendered: dict[str, Path], stack: str
) -> None:
    by_variable = {
        name
        for name, service in _services(rendered[stack]).items()
        if "$" in str(service.get("image", ""))
    }
    assert by_variable == {"nexus-web"}
    assert _services(rendered[stack])["nexus-web"]["image"] == NEXUS_WEB


def test_an_existing_project_moves_off_the_latest_web_image(tmp_path: Path) -> None:
    project = _local(tmp_path, "old", nats=True)
    env = project / ".env"
    env.write_text(
        env.read_text(encoding="utf-8").replace(
            f"NEXUS_WEB_TAG={nexus_web_tag()}", "NEXUS_WEB_TAG=latest"
        ),
        encoding="utf-8",
    )
    setup_local_deploy(str(project), base_domain="localhost", nats=True)
    lines = env.read_text(encoding="utf-8").splitlines()
    assert f"NEXUS_WEB_TAG={nexus_web_tag()}" in lines
    assert "NEXUS_WEB_TAG=latest" not in lines


def test_an_existing_project_keeps_a_web_release_it_chose(tmp_path: Path) -> None:
    project = _local(tmp_path, "chosen", nats=True)
    env = project / ".env"
    env.write_text(
        env.read_text(encoding="utf-8").replace(
            f"NEXUS_WEB_TAG={nexus_web_tag()}", "NEXUS_WEB_TAG=7.0.0"
        ),
        encoding="utf-8",
    )
    setup_local_deploy(str(project), base_domain="localhost", nats=True)
    assert "NEXUS_WEB_TAG=7.0.0" in env.read_text(encoding="utf-8").splitlines()


def test_the_stack_images_come_from_the_file_dependabot_updates() -> None:
    images = stack_images()
    assert images, IMAGES_FILE
    for name, image in images.items():
        assert _pinned(image) is None, name
    for template in (
        TEMPLATES / "local/docker-compose.yml",
        TEMPLATES / "dokploy/docker-compose.dokploy.yml",
    ):
        literal = [
            line.strip()
            for line in template.read_text(encoding="utf-8").splitlines()
            if re.match(r"\s*image:\s*[a-z]", line)
        ]
        assert literal == [], template


def test_an_older_stack_with_moving_tags_regenerates_first() -> None:
    assert outdated_stack(
        "services:\n  qdrant:\n    image: qdrant/qdrant:latest\n"
        "    environment:\n      - QDRANT__SERVICE__API_KEY=x\n"
        "  caddy:\n    image: caddy:2-alpine\n"
    ) == [
        (
            "the stack pulls its images by tags that move "
            "(qdrant/qdrant:latest, caddy:2-alpine)"
        )
    ]


def test_a_service_the_user_added_keeps_the_stack_current(
    rendered: dict[str, Path], tmp_path: Path
) -> None:
    """`--regenerate` would drop a service of the user's: an image the
    templates never name is the user's to pin."""
    compose = rendered["local"].read_text(encoding="utf-8")
    compose = compose.replace(
        "\nservices:\n",
        "\nservices:\n  grafana:\n    image: grafana/grafana:11.2.0\n"
        "  dashboards:\n    image: postgres:16\n",
        1,
    )
    assert outdated_stack(compose) == [
        "the stack pulls its images by tags that move (postgres:16)"
    ]
    assert outdated_stack(compose.replace("    image: postgres:16\n", "")) == []


# Item 1: the headscale service `abi deploy local --with-headscale` adds to a
# stack rendered without it.
def test_the_headscale_service_added_later_is_pinned(tmp_path: Path) -> None:
    project = _local(tmp_path, "later", nats=True)
    setup_local_deploy(
        str(project), base_domain="localhost", nats=True, include_headscale=True
    )
    services = _services(project / "docker-compose.yml")
    headscale = services["headscale"]
    assert _pinned(headscale["image"]) is None
    assert headscale["image"] == stack_images()["headscale"]
    assert "pull_policy" not in headscale
    # The next run finds the stack current.
    assert outdated_stack((project / "docker-compose.yml").read_text()) == []
    setup_local_deploy(
        str(project), base_domain="localhost", nats=True, include_headscale=True
    )


# ------------------------------------------------------------------ Fuseki


def test_fuseki_is_built_from_the_pinned_image_in_every_stack(
    rendered: dict[str, Path],
) -> None:
    for stack in STACK_NAMES:
        services = _services(rendered[stack])
        if "fuseki" not in services:
            continue
        fuseki = services["fuseki"]
        assert "image" not in fuseki, stack
        assert fuseki["build"]["context"] == "./.deploy/docker/fuseki", stack
        context = rendered[stack].parent / ".deploy/docker/fuseki"
        assert (context / "Dockerfile").is_file(), stack
        assert (context / "fuseki-server-launcher.sh").is_file(), stack


def test_the_repository_builds_the_fuseki_of_the_templates() -> None:
    for name in ("Dockerfile", "fuseki-server-launcher.sh"):
        assert (REPO / ".deploy/docker/fuseki" / name).read_text(encoding="utf-8") == (
            TEMPLATES / "local/docker/fuseki" / name
        ).read_text(encoding="utf-8")


@pytest.mark.parametrize("stack", ["dokploy", "dokploy-coding"])
def test_dokploy_renders_the_fuseki_of_the_local_stack(
    rendered: dict[str, Path], stack: str
) -> None:
    context = rendered[stack].parent / ".deploy/docker/fuseki"
    for name in ("Dockerfile", "fuseki-server-launcher.sh"):
        assert (context / name).read_text(encoding="utf-8") == (
            TEMPLATES / "local/docker/fuseki" / name
        ).read_text(encoding="utf-8")


# ------------------------------------------------------------- Dockerfiles


def _tracked_dockerfiles() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "*Dockerfile*"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return sorted(
        path
        for path in listed
        if not path.endswith(".py")
        and Path(path).name.split(".", 1)[0] == "Dockerfile"
        and not path.startswith(OUT_OF_SCOPE)
    )


DOCKERFILES = _tracked_dockerfiles()


def _instructions(path: Path) -> list[tuple[str, str]]:
    """(instruction, arguments), continuation lines joined, comments dropped."""
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            continue
        lines.append(raw)
    joined = re.sub(r"\\\n", " ", "\n".join(lines))
    instructions = []
    for line in joined.splitlines():
        if not line.strip():
            continue
        keyword, _, rest = line.strip().partition(" ")
        instructions.append((keyword.upper(), rest.strip()))
    return instructions


def _base_images(path: Path) -> list[str]:
    """The images a Dockerfile starts from or copies from, stages left out."""
    stages: set[str] = set()
    images: list[str] = []
    for keyword, rest in _instructions(path):
        if keyword == "FROM":
            words = [word for word in rest.split() if not word.startswith("--")]
            image = words[0]
            if image not in stages and image != "scratch":
                images.append(image)
            if len(words) >= 3 and words[1].lower() == "as":
                stages.add(words[2])
        elif keyword in ("COPY", "ADD"):
            # An image has a tag, a digest or a registry path; a bare name is
            # a stage or a named build context (`additional_contexts`).
            for source in re.findall(r"--from=(\S+)", rest):
                if source not in stages and re.search(r"[:/@]", source):
                    images.append(source)
    return images


def _runs(path: Path) -> list[str]:
    return [rest for keyword, rest in _instructions(path) if keyword == "RUN"]


def test_the_audited_dockerfiles_are_found() -> None:
    assert "docker/images/Dockerfile.linux.x86_64" in DOCKERFILES
    assert (
        "libs/naas-abi-cli/naas_abi_cli/cli/new/templates/project/Dockerfile"
        in DOCKERFILES
    )
    assert ".deploy/docker/fuseki/Dockerfile" in DOCKERFILES


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_every_build_starts_from_a_pinned_image(dockerfile: str) -> None:
    problems = [
        problem
        for image in _base_images(REPO / dockerfile)
        if (problem := _pinned(image))
    ]
    assert problems == []


# A download piped into a shell runs whatever the server sends that day.
_PIPE_TO_SHELL = re.compile(r"\|\s*(sudo\s+)?(\S*/)?(ba|da|z)?sh\b")
_DOWNLOAD = re.compile(r"\b(curl|wget)\b[^|;&]*https?://(?!localhost|127\.0\.0\.1)")
_CHECKSUM = re.compile(r"\bsha(256|512)sum\b[^|;&]*-c\b")


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_no_build_pipes_a_download_into_a_shell(dockerfile: str) -> None:
    assert [run for run in _runs(REPO / dockerfile) if _PIPE_TO_SHELL.search(run)] == []


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_every_download_is_checked_against_its_checksum(dockerfile: str) -> None:
    unchecked = [
        run
        for run in _runs(REPO / dockerfile)
        if _DOWNLOAD.search(run) and not _CHECKSUM.search(run)
    ]
    assert unchecked == []


def _pip_installs(run: str) -> list[list[str]]:
    installs = []
    for command in re.split(r"&&|;|\|\|", run):
        if "pip" not in command or "install" not in command:
            continue
        try:
            words = shlex.split(command, posix=True)
        except ValueError:
            words = command.split()
        for index, word in enumerate(words[:-1]):
            if word.endswith("pip") and words[index + 1] == "install":
                installs.append(words[index + 2 :])
    return installs


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_pip_installs_only_hashed_or_local_packages(dockerfile: str) -> None:
    problems = []
    for run in _runs(REPO / dockerfile):
        for arguments in _pip_installs(run):
            if "--require-hashes" in arguments:
                continue
            named = [
                word
                for word in arguments
                if not word.startswith(("-", "/", ".", '"/', "'/"))
            ]
            if named:
                problems.append(" ".join(arguments))
    assert problems == []


def test_the_lint_refuses_what_the_audit_found(tmp_path: Path) -> None:
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "FROM python:3.12\n"
        "RUN pip install uv\n"
        "RUN curl -fsSL https://opencode.ai/install | bash\n"
        'RUN curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o a.zip \\\n'
        "    && unzip a.zip\n",
        encoding="utf-8",
    )
    assert [_pinned(image) for image in _base_images(dockerfile)] == [
        "python:3.12: no digest"
    ]
    runs = _runs(dockerfile)
    assert [bool(_PIPE_TO_SHELL.search(run)) for run in runs] == [False, True, False]
    assert [bool(_DOWNLOAD.search(run)) and not _CHECKSUM.search(run) for run in runs][
        2
    ]
    assert _pip_installs(runs[0]) == [["uv"]]
    assert _pinned("qdrant/qdrant:latest@sha256:" + "0" * 64) is not None
    assert _pinned("docker.io/headscale/headscale:stable") is not None
    assert _pinned("docker:cli@sha256:" + "0" * 64) is not None
    assert _pinned("nats:2.14.7-alpine@sha256:" + "0" * 64) is None


# --------------------------------------------------------------- Dependabot


def _dependabot(ecosystem: str) -> set[str]:
    config = yaml.safe_load((REPO / ".github/dependabot.yml").read_text())
    directories: set[str] = set()
    for update in config["updates"]:
        if update["package-ecosystem"] == ecosystem:
            directories.update(update.get("directories", []))
            if "directory" in update:
                directories.add(update["directory"])
    return directories


@pytest.mark.parametrize("dockerfile", DOCKERFILES)
def test_dependabot_updates_every_pinned_dockerfile(dockerfile: str) -> None:
    assert "/" + str(Path(dockerfile).parent) in _dependabot("docker")


def test_dependabot_updates_every_compose_file_it_can_read() -> None:
    watched = _dependabot("docker-compose")
    plain = {
        "/" + str(path.parent.relative_to(REPO)) if path.parent != REPO else "/"
        for path in (
            REPO / "docker-compose.yml",
            REPO / "libs/naas-abi/naas_abi/apps/nexus/docker-compose.yml",
            IMAGES_FILE,
        )
    }
    assert plain <= watched
    # Dependabot loads each compose file of a directory as YAML: none of the
    # directories it watches holds a Jinja template.
    for directory in watched:
        for path in (REPO / directory.lstrip("/")).glob("*compose*.y*ml"):
            text = path.read_text(encoding="utf-8")
            assert "{%" not in text and "{{" not in text, path
            yaml.safe_load(text)


def test_dependabot_reads_every_base_image_from_a_from_line() -> None:
    """Dependabot reads `FROM` lines only: an image copied from is a stage."""
    for dockerfile in DOCKERFILES:
        for keyword, rest in _instructions(REPO / dockerfile):
            if keyword in ("COPY", "ADD"):
                for source in re.findall(r"--from=(\S+)", rest):
                    assert not re.search(r"[:/@]", source), (dockerfile, rest)


def test_the_jinja_renders_of_the_templates_name_every_image() -> None:
    images = stack_images()
    for template in (
        TEMPLATES / "local/docker-compose.yml",
        TEMPLATES / "dokploy/docker-compose.dokploy.yml",
    ):
        source = template.read_text(encoding="utf-8")
        for name in re.findall(r"IMAGES\.([a-z_]+)", source):
            assert name in images, (template.name, name)
        jinja2.Template(source, undefined=jinja2.StrictUndefined)


# ------------------------------------------------------------ who runs it

PROJECT_DOCKERFILE = (
    REPO / "libs/naas-abi-cli/naas_abi_cli/cli/new/templates/project/Dockerfile"
)
DOKPLOY_STACKS = [
    "dokploy",
    "dokploy-coding",
    "dokploy-classic-coding",
    "dokploy-classic",
]


def _user(path: Path) -> str | None:
    users = [rest for keyword, rest in _instructions(path) if keyword == "USER"]
    return users[-1] if users else None


@pytest.mark.parametrize(
    "dockerfile",
    [
        PROJECT_DOCKERFILE,
        REPO / "docker/images/Dockerfile.linux.x86_64",
        REPO / "libs/naas-abi-idp/Dockerfile",
        REPO / "libs/naas-abi-core/naas_abi_core/apps/mcp/Dockerfile.mcp",
        REPO / "libs/naas-abi/naas_abi/apps/nexus/Dockerfile.release",
    ],
)
def test_the_images_that_carry_their_code_run_as_a_user_of_their_own(
    dockerfile: Path,
) -> None:
    assert _user(dockerfile) not in (None, "root", "0", "0:0")


def _engine_uid() -> str:
    found = re.search(
        r"useradd [^\n]*--uid (\d+) [^\n]*\babi\b",
        PROJECT_DOCKERFILE.read_text(encoding="utf-8"),
    )
    assert found is not None
    return found.group(1)


@pytest.mark.parametrize("stack", DOKPLOY_STACKS)
def test_dokploy_gives_the_engines_volumes_to_its_user_first(
    rendered: dict[str, Path], stack: str
) -> None:
    services = _services(rendered[stack])
    uid = _engine_uid()
    owner = services["abi-volumes"]
    assert owner["command"] == ["chown", "-R", f"{uid}:{uid}", "/volumes"]
    assert owner["network_mode"] == "none"
    assert _pinned(owner["image"]) is None
    given = {volume.split(":", 1)[0] for volume in owner["volumes"]}
    for name in ("abi", "dagster"):
        if name not in services:
            continue
        service = services[name]
        writable = {
            volume.split(":", 1)[0]
            for volume in service.get("volumes", [])
            if not volume.startswith(".") and not volume.endswith(":ro")
        }
        assert writable <= given, (name, writable - given)
        assert service["depends_on"]["abi-volumes"] == {
            "condition": "service_completed_successfully"
        }, name
        assert "HF_HOME=/var/cache/huggingface" in service["environment"], name


def test_the_project_image_owns_what_the_dokploy_engine_writes() -> None:
    text = PROJECT_DOCKERFILE.read_text(encoding="utf-8")
    assert re.search(
        r"install -d -o abi -g abi /app /var/lib/abi-secrets /var/cache/huggingface",
        text,
    )
    assert "COPY --chown=abi:abi . ." in text
    assert "uv sync --locked --no-dev" in text
