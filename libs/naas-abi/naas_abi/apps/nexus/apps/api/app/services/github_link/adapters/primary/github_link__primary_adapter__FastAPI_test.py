"""A workspace linked to GitHub (#2210), on the real routes, a real IAM, the
workspace's Code repository in git on disk and the GitHub test double: Publish
opens one draft pull request holding the module, publishing again moves the same
branch, only owners and admins link, and the token is in no response and no log."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import SecretModel, WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__guard as guard_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__repositories as ce_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    AsUser,
    code_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.github import (
    GitHubRepoPublisher,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor
from naas_abi.apps.nexus.apps.api.app.services.git_projects.testing import FakeGitHub
from naas_abi.apps.nexus.apps.api.app.services.github_link.adapters.primary import (
    github_link__primary_adapter__FastAPI as link_api,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
    slides__primary_adapter__FastAPI as slides_api,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.factory import slides_decks
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from sqlalchemy import select

WS1 = {"workspace_id": "ws-1"}
TOKEN = "ghp_test_token_0123456789"
LINK = {"repo": "acme/project", "folder": "src/team", "token": TOKEN}
ALICE = ProjectAuthor(user_id="member", name="Member", email="member@example.com")


class World:
    def __init__(self, nexus, nexus_db, tmp_path: Path) -> None:
        self.db = nexus_db
        self.sc = SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))
        self.sc.set_services(IEngine.Services(iam=nexus.iam))
        self.github = FakeGitHub(
            "acme/project", TOKEN, files={"src/team/agents/agent.py": b"# the project's own\n"}
        )
        self.holder = {"user": "member"}
        self.responses: list[str] = []
        app = FastAPI()
        app.state.source_control = self.sc
        app.include_router(slides_api.router, prefix="/slides")
        app.include_router(ce_api.router, prefix="/coding-environments")
        app.include_router(link_api.router, prefix="/github-link")
        app.add_middleware(AsUser, nexus=nexus, holder=self.holder)
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=self.holder["user"],
            email=f"{self.holder['user']}@example.com",
            name=self.holder["user"].title(),
        )
        app.dependency_overrides[ce_api._get_source_control_service] = lambda: self.sc
        app.dependency_overrides[guard_api.get_iam] = lambda: nexus.iam
        app.dependency_overrides[link_api.get_publisher_factory] = lambda: (
            lambda repo, token: GitHubRepoPublisher(
                repo=repo, token=token, base_branch=None, opener=self.github
            )
        )

        async def _session():
            async with nexus_db() as session:
                yield session

        app.dependency_overrides[get_db] = _session
        self.http = TestClient(app)

    def call(self, user: str, method: str, path: str, **kwargs):
        self.holder["user"] = user
        response = self.http.request(method, path, params=WS1, **kwargs)
        self.responses.append(response.text)
        return response

    def link(self, user: str = "admin", **body):
        return self.call(user, "PUT", "/github-link", json={**LINK, **body})

    def publish(self, user: str = "member"):
        return self.call(user, "POST", "/github-link/publish")

    def deck(self, slug: str) -> None:
        """A deck of the workspace, published onto its Code repository's default branch."""
        made = self.call(
            "member", "POST", "/slides/projects", json={**WS1, "slug": slug, "title": slug.title()}
        )
        assert made.status_code == 200, made.text
        decks = slides_decks(self.sc, "ws-1", made.json()["repo_id"])
        decks.publish(decks.get(slug), author=ALICE)


@pytest_asyncio.fixture
async def world(nexus_db, tmp_path):
    with code_iam() as nexus:
        async with nexus_db() as session:
            session.add(
                WorkspaceModel(
                    id="ws-1",
                    name="Team",
                    slug="team-ws-1",
                    owner_id="owner",
                    organization_id="org-1",
                )
            )
            await session.commit()
        yield World(nexus, nexus_db, tmp_path)


@pytest.mark.asyncio
async def test_with_a_linked_repo_publish_opens_a_draft_pull_request_of_the_module(
    world: World, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    # Not linked: nothing to show, nothing to publish.
    assert world.call("member", "GET", "/github-link").json() == {
        "linked": False,
        "repo": None,
        "folder": None,
        "token_set": False,
        "code_repo_id": None,
    }
    assert world.publish().status_code == 409

    world.deck("board-review")
    linked = world.link(repo="https://github.com/acme/project.git", folder="/src/team/")
    assert linked.status_code == 200, linked.text
    assert linked.json() == {
        "linked": True,
        "repo": "acme/project",
        "folder": "src/team",
        "token_set": True,
        "code_repo_id": "abi/team-ws-1",
    }
    shown = world.call("viewer", "GET", "/github-link").json()
    assert shown["linked"] and shown["code_repo_id"] == "abi/team-ws-1"

    published = world.publish()
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["branch"] == "nexus/team-ws-1"
    assert body["pull_request_url"] == "https://github.com/acme/project/pull/1"
    assert body["target_path"] == "src/team"
    (pull,) = world.github.pulls
    assert (pull["head"], pull["base"], pull["draft"]) == ("nexus/team-ws-1", "main", True)
    assert "`board-review`" in pull["body"]
    files = world.github.files("nexus/team-ws-1")
    assert {
        "src/team/slides/board-review/deck.json",
        "src/team/slides/board-review/project.json",
    } <= set(files)
    # The project's own files of the folder stay; nothing outside the module is copied.
    assert files["src/team/agents/agent.py"] == b"# the project's own\n"
    assert "src/team/README.md" not in files
    assert world.github.files("main") == {"src/team/agents/agent.py": b"# the project's own\n"}

    assert TOKEN not in "".join(world.responses)
    assert TOKEN not in caplog.text


@pytest.mark.asyncio
async def test_publishing_again_updates_the_same_branch_and_pull_request(world: World) -> None:
    world.deck("board-review")
    assert world.link().status_code == 200
    first = world.publish().json()
    world.deck("pipeline")

    second = world.publish()
    assert second.status_code == 200, second.text
    assert second.json()["branch"] == first["branch"]
    assert second.json()["pull_request_url"] == first["pull_request_url"]
    assert second.json()["commit_sha"] != first["commit_sha"]
    assert len(world.github.pulls) == 1
    assert "src/team/slides/pipeline/deck.json" in world.github.files("nexus/team-ws-1")
    history = world.github.history("nexus/team-ws-1")
    assert len(history) == 3  # two publishes on top of the base

    # Nothing changed: the same branch and pull request, no empty commit.
    again = world.publish().json()
    assert again["commit_sha"] == second.json()["commit_sha"]
    assert again["pull_request_url"] == first["pull_request_url"]
    assert len(world.github.history("nexus/team-ws-1")) == 3


@pytest.mark.asyncio
async def test_only_owners_and_admins_link_and_the_token_stays_a_secret(
    world: World, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    assert world.link("member").status_code == 403
    assert world.link("viewer").status_code == 403
    assert world.link("owner").status_code == 200
    assert world.call("viewer", "POST", "/github-link/publish").status_code == 403

    # A wrong token or an unknown repository is refused, and nothing is saved.
    refused = world.link(repo="acme/elsewhere")
    assert refused.status_code == 400 and "acme/elsewhere" in refused.json()["detail"]
    wrong = world.link(token="ghp_not_the_token")
    assert wrong.status_code == 400 and "401" in wrong.json()["detail"]
    assert world.link(folder="../up").status_code == 400

    # Saving again without a token keeps the saved one.
    assert world.link(token=None, folder="src/other").status_code == 200
    async with world.db() as session:
        (secret,) = (
            (await session.execute(select(SecretModel).where(SecretModel.workspace_id == "ws-1")))
            .scalars()
            .all()
        )
        row = (await session.execute(select(WorkspaceModel))).scalar_one()
    assert secret.key == "GITHUB_PUBLISH_TOKEN"
    assert TOKEN not in secret.encrypted_value
    assert (row.github_repo, row.github_folder) == ("acme/project", "src/other")

    # Unlinked: the token goes with the link, and Publish is gone.
    assert world.call("member", "DELETE", "/github-link").status_code == 403
    assert world.call("admin", "DELETE", "/github-link").status_code == 200
    assert world.call("member", "GET", "/github-link").json()["linked"] is False
    assert world.publish().status_code == 409
    async with world.db() as session:
        assert (await session.execute(select(SecretModel))).scalars().all() == []

    assert TOKEN not in "".join(world.responses)
    assert "ghp_not_the_token" not in "".join(world.responses)
    assert TOKEN not in caplog.text
