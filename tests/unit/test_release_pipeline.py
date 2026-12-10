"""What the repository's workflows and locks keep: actions pinned by commit,
tooling installed with hashes, the release PAT apart from building and from
PyPI publishing, builds on hashed build dependencies, uploads of attested files
only, pull-request jobs without secrets, deploys after a successful build only,
a release-age cooldown on the locks, npm audited like the uv locks, and a
reason for every advisory the check lets through."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((REPO / ".github/workflows").glob("*.yml"))
PACKAGES = [
    "naas-abi-proto",
    "naas-abi-sdk",
    "naas-abi-idp",
    "naas-abi-core",
    "naas-abi-marketplace",
    "naas-abi",
    "naas-abi-cli",
]


def _load(path: Path) -> dict:
    # PyYAML reads the `on:` key as True.
    return yaml.safe_load(path.read_text())


def _steps(workflow: dict):
    for name, job in workflow["jobs"].items():
        for step in job.get("steps") or []:
            yield name, job, step


@pytest.mark.parametrize("path", WORKFLOWS, ids=[p.name for p in WORKFLOWS])
def test_workflow_keeps_every_action_pinned_by_commit(path: Path) -> None:
    for _, _, step in _steps(_load(path)):
        if "uses" in step and not step["uses"].startswith("./"):
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", step["uses"]), step[
                "uses"
            ]


@pytest.mark.parametrize("path", WORKFLOWS, ids=[p.name for p in WORKFLOWS])
def test_workflow_keeps_pip_installs_hashed(path: Path) -> None:
    for _, _, step in _steps(_load(path)):
        for line in str(step.get("run") or "").splitlines():
            if re.search(r"\bpip3? install\b", line):
                assert "--require-hashes -r .github/requirements/" in line, line


@pytest.mark.parametrize("name", ["build.txt", "deploy.txt", "release.txt"])
def test_ci_requirements_keep_every_package_hashed(name: str) -> None:
    text = re.sub(r"\\\n\s*", " ", (REPO / ".github/requirements" / name).read_text())
    pins = [
        line for line in text.splitlines() if "==" in line and not line.startswith("#")
    ]
    assert pins
    assert all("--hash=sha256:" in line for line in pins)


def _on(workflow: dict) -> dict:
    # PyYAML reads the `on:` key as True.
    triggers = workflow[True]
    return {triggers: None} if isinstance(triggers, str) else triggers


def test_release_keeps_its_token_apart_from_building_and_publishing() -> None:
    release = _load(REPO / ".github/workflows/release.yml")
    assert release["permissions"] == {"contents": "read"}
    jobs = release["jobs"]
    # The job that holds the PAT cannot mint PyPI tokens...
    assert "id-token" not in jobs["release"]["permissions"]
    checkout = jobs["release"]["steps"][0]
    assert checkout["with"]["persist-credentials"] is False
    holders = [
        step
        for _, _, step in _steps(release)
        if "M_ACCESS_TOKEN" in yaml.safe_dump(step)
    ]
    assert [step["name"] for step in holders] == [
        "Release | Version, tag and GitHub release of each package"
    ]
    # ...nor runs a build backend: it versions, locks without building, tags and
    # pushes. A build in that process could read the PAT from its parent's
    # environment.
    (holder,) = holders
    assert holder["env"]["UV_NO_BUILD"] == "1"
    assert "uv build" not in holder["run"]
    assert "semantic-release publish" not in holder["run"]
    assert "--skip-build" not in holder["run"]
    for package in PACKAGES:
        pyproject = tomllib.loads(
            (REPO / "libs" / package / "pyproject.toml").read_text()
        )
        command = pyproject["tool"]["semantic_release"]["build_command"]
        assert "uv build" not in command, package
        assert "pip install" not in command, package
        assert re.search(r"\buv lock --no-build\b", command), package
        # semantic-release runs build_command with a filtered environment: the
        # step's UV_NO_BUILD reaches uv only through build_command_env.
        semantic_release = pyproject["tool"]["semantic_release"]
        assert "UV_NO_BUILD" in semantic_release["build_command_env"], package
    # The one that can mint them holds nothing else.
    publish = jobs["publish"]
    assert publish["permissions"] == {"id-token": "write"}
    # PyPI gets the files only once they are attested and on the GitHub release.
    assert set(publish["needs"]) == {"release", "build", "attest"}
    assert "secrets." not in yaml.safe_dump(publish)
    uploads = [
        step for step in publish["steps"] if "pypi-publish" in step.get("uses", "")
    ]
    assert [step["with"]["packages-dir"] for step in uploads] == [
        f"libs/{p}/dist" for p in PACKAGES
    ]


def test_release_builds_without_secrets_on_hashed_build_dependencies() -> None:
    release = _load(REPO / ".github/workflows/release.yml")
    build = release["jobs"]["build"]
    assert build["permissions"] == {"contents": "read"}
    assert build["needs"] == "release"
    assert "secrets." not in yaml.safe_dump(build)
    assert build["steps"][0]["with"]["persist-credentials"] is False
    assert build["env"]["UV_EXCLUDE_NEWER"]
    builds = [
        line
        for step in build["steps"]
        for line in str(step.get("run") or "").splitlines()
        if re.search(r"\buv build\b", line)
    ]
    assert builds
    for line in builds:
        assert "--build-constraints" in line and "--require-hashes" in line, line
        assert ".github/requirements/build.txt" in line, line
    # Every package builds with the backend the constraints pin, and nothing
    # else.
    pins = (REPO / ".github/requirements/build.txt").read_text()
    for package in PACKAGES:
        pyproject = tomllib.loads(
            (REPO / "libs" / package / "pyproject.toml").read_text()
        )
        # Without [build-system], PEP 517's default: setuptools.
        build_system = pyproject.get("build-system", {"requires": ["setuptools"]})
        for requirement in build_system["requires"]:
            name = re.split(r"[<>=!~;\[ ]", requirement)[0]
            assert re.search(rf"^{name}==", pins, re.MULTILINE), (package, name)
    # Only the files of this build are uploaded, and attested as release.yml's.
    upload = [
        step for step in build["steps"] if "upload-artifact" in step.get("uses", "")
    ]
    assert [step["with"]["name"] for step in upload] == ["dist"]
    attest = release["jobs"]["attest"]
    assert attest["permissions"] == {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert "secrets." not in yaml.safe_dump(attest)
    assert not any("uv " in str(step.get("run") or "") for step in attest["steps"])
    assert any(
        "attest-build-provenance" in step.get("uses", "") for step in attest["steps"]
    )


def test_pull_requests_build_with_the_release_build_constraints() -> None:
    # A build the release would fail (a backend build.txt does not pin, a hash,
    # a metadata error) fails the pull request first: once release has tagged,
    # a failed build leaves a version that is never published.
    same = re.compile(
        r'uv build .*--build-constraints "\$\w+/\.github/requirements/build\.txt"'
        r" --require-hashes"
    )
    release = _load(REPO / ".github/workflows/release.yml")
    script = "\n".join(
        str(step.get("run") or "") for step in release["jobs"]["build"]["steps"]
    )
    assert same.search(script)
    assert same.search((REPO / "scripts/check_package_size.sh").read_text())
    pull_request = _load(REPO / ".github/workflows/pull_request.yml")
    assert any(
        step.get("run") == "make check-package-size"
        for step in pull_request["jobs"]["package-size"]["steps"]
    )


def test_publish_existing_uploads_only_files_the_release_workflow_attested() -> None:
    job = _load(REPO / ".github/workflows/release.yml")["jobs"]["publish-existing"]
    assert job["permissions"] == {
        "contents": "read",
        "id-token": "write",
        "attestations": "read",
    }
    script = "\n".join(str(step.get("run") or "") for step in job["steps"])
    assert "gh attestation verify" in script
    assert (
        "--cert-identity-regex "
        '"^https://github\\.com/${GITHUB_REPOSITORY}/\\.github/workflows/release\\.yml@refs/heads/(main|dev)$"'
        in script
    )
    assert "--deny-self-hosted-runners" in script
    # The inputs reach the script through the environment, never interpolated.
    assert "${{" not in script


@pytest.mark.parametrize("path", WORKFLOWS, ids=[p.name for p in WORKFLOWS])
def test_workflow_declares_the_permissions_of_its_token(path: Path) -> None:
    assert "permissions" in _load(path), path.name


PULL_REQUEST_WORKFLOWS = [
    p for p in WORKFLOWS if {"pull_request", "pull_request_target"} & set(_on(_load(p)))
]


@pytest.mark.parametrize(
    "path", PULL_REQUEST_WORKFLOWS, ids=[p.name for p in PULL_REQUEST_WORKFLOWS]
)
def test_pull_request_jobs_hold_no_secrets(path: Path) -> None:
    # A step after the pull request's code runs with what that code wrote to
    # $GITHUB_ENV (BASH_ENV=...): any secret in the job is the PR's to read.
    for name, job in _load(path)["jobs"].items():
        assert "secrets." not in yaml.safe_dump(job), f"{path.name}: {name}"


@pytest.mark.parametrize(
    "path", PULL_REQUEST_WORKFLOWS, ids=[p.name for p in PULL_REQUEST_WORKFLOWS]
)
def test_pull_request_scripts_interpolate_nothing_the_pull_request_controls(
    path: Path,
) -> None:
    for name, job in _load(path)["jobs"].items():
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        computed = {key for key, value in matrix.items() if "${{" in str(value)}
        for step in job.get("steps") or []:
            for expression in re.findall(
                r"\$\{\{(.*?)\}\}", str(step.get("run") or "")
            ):
                expression = expression.strip()
                assert not re.match(
                    r"(github\.event\.|github\.head_ref|inputs\.|needs\.|steps\.)",
                    expression,
                ), f"{path.name}: {name}: {expression}"
                key = re.match(r"matrix\.(\w+)", expression)
                assert not (key and key[1] in computed), (
                    f"{path.name}: {name}: {expression}"
                )


def test_advisories_job_audits_npm_like_the_uv_locks() -> None:
    job = _load(REPO / ".github/workflows/pull_request.yml")["jobs"]["advisories"]
    assert any(
        step.get("run") == "scripts/check_advisories.sh" for step in job["steps"]
    )
    assert any("pnpm/action-setup" in step.get("uses", "") for step in job["steps"])
    script = (REPO / "scripts/check_advisories.sh").read_text()
    assert "pnpm audit --prod --audit-level=moderate --json" in script
    assert "libs/naas-abi/naas_abi/apps/nexus" in script
    assert ".github/npm-advisories-allowlist.txt" in script
    makefile = (REPO / "Makefile").read_text()
    assert re.search(
        r"^check-advisories:\n\t@ scripts/check_advisories.sh$", makefile, re.MULTILINE
    )


def _advisory_check(tmp_path: Path, allowlist: str, reported: dict) -> Any:
    """``scripts/check_advisories.sh`` against ``allowlist``, with a uv that is clean
    with the allow-list applied and reports ``reported`` (its JSON report) without it."""
    (tmp_path / "scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts/check_advisories.sh", tmp_path / "scripts")
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github/advisories-allowlist.txt").write_text(allowlist)
    (tmp_path / ".github/npm-advisories-allowlist.txt").write_text("")
    (tmp_path / "libs/naas-abi/naas_abi/apps/nexus/apps/api").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "report.json").write_text(json.dumps(reported))
    (bin_dir / "uv").write_text(
        dedent(f"""\
            #!/bin/sh
            case "$*" in *--ignore*) echo "Found no known vulnerabilities"; exit 0 ;; esac
            case "$*" in *"--output-format json"*) cat '{tmp_path / "report.json"}'; exit 1 ;; esac
            echo "uv audit: text output asked"; exit 1
            """)
    )
    (bin_dir / "pnpm").write_text("#!/bin/sh\necho '{\"advisories\": {}}'\n")
    for tool in ("uv", "pnpm"):
        (bin_dir / tool).chmod(0o755)
    return subprocess.run(
        ["bash", str(tmp_path / "scripts/check_advisories.sh")],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        check=False,
    )


def _reported(id_: str, display_id: str, aliases: list[str]) -> dict:
    return {
        "schema": {"version": "preview"},
        "vulnerabilities": [
            {
                "dependency": {"name": "pkg", "version": "1.0"},
                "id": id_,
                "display_id": display_id,
                "aliases": aliases,
            }
        ],
    }


def test_advisory_check_finds_a_stale_line_whose_id_prefixes_a_reported_one(
    tmp_path: Path,
) -> None:
    # A stale PYSEC-2026-1325 must not pass on a lock reporting PYSEC-2026-13250.
    result = _advisory_check(
        tmp_path,
        "PYSEC-2026-1325 ignore  # pkg 1.0: a line the locks no longer need\n",
        _reported("GHSA-aaaa-bbbb-cccc", "PYSEC-2026-13250", ["CVE-2026-13250"]),
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "PYSEC-2026-1325 matches no lock any more" in result.stderr


def test_advisory_check_knows_an_advisory_by_any_of_its_aliases(tmp_path: Path) -> None:
    """uv 0.13 (the version CI pins) names each advisory once in its text report and
    leaves its aliases out: a line kept by an alias is not stale (#904 QA)."""
    result = _advisory_check(
        tmp_path,
        "GHSA-r374-rxx8-8654 ignore  # paramiko 3.5.1: held by paramiko<4\n"
        "PYSEC-2026-2858 until-fixed  # paramiko 3.5.1: held by paramiko<4\n",
        _reported("GHSA-r374-rxx8-8654", "PYSEC-2026-2858", ["CVE-2026-2858"]),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "matches no lock" not in result.stderr
    result = _advisory_check(
        tmp_path / "by-alias",
        "CVE-2026-2858 ignore  # paramiko 3.5.1: held by paramiko<4\n",
        _reported("GHSA-r374-rxx8-8654", "PYSEC-2026-2858", ["CVE-2026-2858"]),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _changed_apps_script() -> str:
    workflow = _load(REPO / ".github/workflows/marketplace_modules.yml")
    (step,) = [s for s in workflow["jobs"]["changed"]["steps"] if s.get("id") == "out"]
    return re.search(r"<< 'PY'\n(.*)\nPY", step["run"], re.DOTALL)[1]


def test_marketplace_apps_fail_on_a_requirements_file_they_cannot_name(
    tmp_path: Path,
) -> None:
    # A file the app-name pattern refuses fails the job, naming the file: it is
    # not left out of the build silently.
    requirements = tmp_path / "libs/naas-abi-marketplace-modules/requirements"
    requirements.mkdir(parents=True)
    (requirements / "github.txt").write_text("")
    (requirements / "Google-Sheets.txt").write_text("")
    output = tmp_path / "out"
    run = subprocess.run(
        [sys.executable, "-c", dedent(_changed_apps_script())],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "EVENT": "workflow_dispatch", "GITHUB_OUTPUT": str(output)},
        check=False,
    )
    assert run.returncode != 0
    assert "Google-Sheets.txt" in run.stdout + run.stderr
    (requirements / "Google-Sheets.txt").unlink()
    run = subprocess.run(
        [sys.executable, "-c", dedent(_changed_apps_script())],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "EVENT": "workflow_dispatch", "GITHUB_OUTPUT": str(output)},
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert 'apps=["github"]' in output.read_text()


def test_deploys_run_no_public_demo() -> None:
    # The Streamlit demo was an unauthenticated chat on the organization's model
    # key, deployed with tokens it never used.
    deploy = _load(REPO / ".github/workflows/deploy_api.yml")
    assert "streamlit" not in yaml.safe_dump(deploy).lower()


def test_no_unused_npm_release_tooling() -> None:
    assert not (REPO / ".github/package.json").exists()
    assert not (REPO / ".github/package-lock.json").exists()


def test_bandit_skips_and_excludes_nothing_stale() -> None:
    config = yaml.safe_load((REPO / "bandit.yaml").read_text())
    for directory in config["exclude_dirs"]:
        if "/" in directory:
            assert (REPO / directory).is_dir(), directory
    # The one pickle use carries its own `# nosec B301`.
    assert "B301" not in config.get("skips", [])


def test_deploy_keeps_to_successful_builds_and_the_job_token() -> None:
    deploy = _load(REPO / ".github/workflows/deploy_api.yml")
    assert deploy["permissions"] == {"contents": "read", "packages": "read"}
    assert (
        "github.event.workflow_run.conclusion == 'success'"
        in deploy["jobs"]["gate"]["if"]
    )
    for path in (
        ".github/workflows/deploy_api.yml",
        ".github/workflows/build_abi_container.yml",
    ):
        for _, _, step in _steps(_load(REPO / path)):
            if "docker/login-action" in step.get("uses", ""):
                assert step["with"]["password"] == "${{ secrets.GITHUB_TOKEN }}"


@pytest.mark.parametrize(
    "project",
    [REPO, REPO / "libs/naas-abi/naas_abi/apps/nexus/apps/api"],
    ids=["root", "nexus-api"],
)
def test_lock_keeps_a_release_age_cooldown(project: Path) -> None:
    pyproject = tomllib.loads((project / "pyproject.toml").read_text())
    assert pyproject["tool"]["uv"]["exclude-newer"] == "7 days"
    lock = tomllib.loads((project / "uv.lock").read_text())
    assert lock["options"]["exclude-newer-span"] == "P7D"
    # Never published, so under the prefix ABI holds on PyPI.
    assert pyproject["project"]["name"].startswith("naas-abi-")


@pytest.mark.parametrize(
    "name", ["advisories-allowlist.txt", "npm-advisories-allowlist.txt"]
)
def test_advisory_allowlist_keeps_a_reason_per_entry(name: str) -> None:
    lines = (REPO / ".github" / name).read_text().splitlines()
    entries = [line for line in lines if line.strip() and not line.startswith("#")]
    for line in entries:
        assert re.fullmatch(
            r"(GHSA-[\w-]+|PYSEC-\d+-\d+|CVE-\d+-\d+) (ignore|until-fixed)  # \S+ \S+: .{10,}",
            line,
        ), line
