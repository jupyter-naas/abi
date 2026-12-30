"""The commits of a real Claude Code session in a real OpenShell sandbox: they
name the person who runs it, with no co-author line, at a start, after a resume,
and for a Master's git command in the same sandbox.

Skipped unless ``AGENT_GIT_IDENTITY_LIVE_TEST=1``. It needs what
``agent_session_login_credential_live_test.py`` does: Docker on this host,
``OPENSHELL_LIVE_IMAGE``, and ``CLAUDE_SUBSCRIPTION_TEST_TOKEN`` (read from the
environment only). ``AGENT_LOGIN_SESSION_LIVE_PREFIX`` is the prefix of what it
makes.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.services.agent_session.tests import (
    agent_session_login_credential_live_test as login_live,
)
from naas_abi_core.services.agent_session.tests.agent_session_login_credential_live_test import (
    gateway,
)

__all__ = ["gateway"]  # the fixture

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENT_GIT_IDENTITY_LIVE_TEST") != "1",
    reason="AGENT_GIT_IDENTITY_LIVE_TEST is not 1",
)

NAME = 'Zoë "Ada" O\'Neil-Núñez $(touch /sandbox/ran)'
EMAIL = "zoe@example.com"
PERSON = f"{NAME} <{EMAIL}>"
# A history by somebody else, whose name the repository's configuration holds.
REPOSITORY = """
mkdir -p /sandbox/demo && cd /sandbox/demo && git init -q &&
git config user.name abiadmin && git config user.email admin@example.com &&
echo one > notes.txt && git add notes.txt &&
GIT_AUTHOR_NAME=abiadmin GIT_AUTHOR_EMAIL=admin@example.com \
GIT_COMMITTER_NAME=abiadmin GIT_COMMITTER_EMAIL=admin@example.com \
git commit -qm "chore: start" && git log --format=%an
"""
COMMIT = (
    "In the git repository /sandbox/demo, add the line '{line}' to notes.txt, then "
    "commit the change with git, with a short message of your own. Say done."
)


def _say(what: str) -> None:
    print(f"[git-identity-live] {what}", flush=True)


def test_live_a_real_agent_commits_as_its_person_with_no_co_author_line(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi_core.engine.call_context import as_service_account, use_call_context
    from naas_abi_core.services.agent_session.adapters.secondary import (
        OpenShellSandboxAdapters_live_test as sandbox_live,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
        FakeClock,
    )
    from naas_abi_core.services.agent_session.git_identity import identity_in_iam
    from naas_abi_core.services.agent_session.LoginPorts import (
        ACKNOWLEDGEMENT_VERSION,
        CLAUDE_CODE_TOKEN,
    )
    from naas_abi_core.services.work.actor import Actor
    from naas_abi_core.services.work.host.master_sandboxes import (
        AgentSessionSandboxes,
    )
    from naas_abi_core.services.work.master.adapters.secondary.sandbox_master_git import (
        Sandbox,
        SandboxMasterGit,
    )
    from naas_abi_core.services.work.master.domain.models import GitRun, Place

    monkeypatch.setattr(login_live, "MODEL", "claude-sonnet-5")
    monkeypatch.setattr(login_live, "USAGE", "static")
    clock = FakeClock(datetime.now(UTC))
    with login_live._world(gateway, clock=clock) as world:
        service, iam, alice = world.service, world.h.iam, world.alice
        with as_service_account("engine"):
            iam.ensure_user(alice.issuer, alice.subject, display_name=NAME, email=EMAIL)
        service.runner.git_identity = lambda person: identity_in_iam(iam, person)

        with use_call_context(world.as_alice):
            login = service.logins.add_login(
                CLAUDE_CODE_TOKEN,
                "Live",
                world.token,
                acknowledged=ACKNOWLEDGEMENT_VERSION,
            )
            session = service.start(
                workspace_id="ws-1", profile_id="claude-code", credential=login.id
            ).id
        stored = login_live._wait_state(service, session, "idle", "failed")
        assert stored.state.value == "idle", sandbox_live._errors(service, session)

        def sh(script: str) -> str:
            with use_call_context(world.as_engine):
                out = login_live._out(world.ce, stored.environment_id, script)
                return asyncio.run(out).decode()

        def committed(what: str, count: int) -> None:
            log = sh("cd /sandbox/demo && git log -1 --format=full")
            _say(f"{what}:\n{log}")
            assert f"Author: {PERSON}" in log and f"Commit: {PERSON}" in log
            assert "co-authored-by" not in log.lower()
            assert "claude" not in log.lower() and "generated" not in log.lower()
            assert sh("cd /sandbox/demo && git rev-list --count HEAD") == f"{count}\n"

        def agent_commits(line: str) -> None:
            with use_call_context(world.as_alice):
                turn = service.prompt(session, COMMIT.format(line=line))
            sandbox_live._wait_turn(service, session, turn)
            login_live._wait_state(service, session, "idle")

        assert sh(REPOSITORY) == "abiadmin\n"
        agent_commits("two")
        committed("the agent, after its start", 2)

        clock.advance(login_live.START_SECONDS * 10)
        service.runner.check_idle()
        login_live._wait_state(service, session, "stopped")
        sh("git config --global user.name abiadmin")
        with use_call_context(world.as_alice):
            service.resume(session)
        login_live._wait_state(service, session, "idle", "failed")
        agent_commits("three")
        committed("the agent, after a resume", 3)
        assert sh("git config --global user.name") == f"{NAME}\n"

        class Places(AgentSessionSandboxes):
            """The Master's sandboxes, without a Work service to find this one."""

            async def sandbox(self, place: Place, *, by: Actor | None = None):
                return Sandbox(stored.environment_id, "/sandbox/demo", alice.id)

        none: Any = None
        places = Places(
            none,
            none,
            none,
            service,
            lambda: world.ce,
            lambda person: identity_in_iam(iam, person),
        )
        run = GitRun(("commit", "--allow-empty", "-m", "chore: by the Master"))
        with use_call_context(world.as_engine):
            master = SandboxMasterGit(places)
            done = asyncio.run(master.run(Place(1, 1), run, by=Actor(alice.id, "Zoë")))
        assert done.code == 0, done
        committed("a Master's git", 4)
        assert sh("ls /sandbox/ran 2>/dev/null; true") == ""
        with use_call_context(world.as_alice):
            service.close(session)
