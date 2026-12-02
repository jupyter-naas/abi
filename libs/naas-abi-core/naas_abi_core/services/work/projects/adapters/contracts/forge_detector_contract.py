"""Generic tests every ForgeDetector adapter must pass. Subclass and provide a `detector` fixture: an async function taking
the remote URL of the repository of project `PROJECT` (None: it has no remote) and whether its host answers, and
returning the adapter."""

from naas_abi_core.services.work.projects.domain.models import (
    ForgeDetected,
    Project,
    ProjectForge,
)

PROJECT = Project(7, "w1", "web")


class ForgeDetectorContract:
    async def test_a_remote_on_a_known_host_is_that_forge(self, detector):
        found = await (await detector("git@github.com:acme/web.git")).detect(PROJECT)

        assert found == ForgeDetected(
            ProjectForge("github", "github.com", "acme", "web", "https")
        )

    async def test_a_gitlab_subgroup_stays_in_the_owner(self, detector):
        found = await (
            await detector("https://gitlab.com/acme/platform/web.git")
        ).detect(PROJECT)

        assert found.forge == ProjectForge(
            "gitlab", "gitlab.com", "acme/platform", "web", "https"
        )
        assert found.forge.web_url == "https://gitlab.com/acme/platform/web"

    async def test_a_repository_without_a_remote_says_why_there_is_no_forge(
        self, detector
    ):
        found = await (await detector(None)).detect(PROJECT)

        assert found.forge is None and found.reason and found.unanswered is False

    async def test_a_host_that_does_not_answer_is_a_reason_never_an_exception(
        self, detector
    ):
        found = await (
            await detector("git@github.com:acme/web.git", answers=False)
        ).detect(PROJECT)

        assert found.forge is None and found.reason and found.unanswered is True
