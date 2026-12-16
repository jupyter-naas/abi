"""The work service makes a person's forge user before their session clones a repository (a build run, a Master), as
the web app's direct session start does: with the email and the name IAM has for them, for them, vouched by the `api`
account. Before, a person who never started a direct session had every clone refused ("Cloning a repository needs the
caller's forge user")."""

from __future__ import annotations

from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    call_subject,
    current_call_context,
    vouched_by_first_party,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.work.WorkPorts import WorkInvalid
from naas_abi_core.services.work.WorkService import WorkService, forge_username


class Forge:
    """`source_control` as the work service calls it: who each forge user is made for, and by whom."""

    def __init__(self, fails: bool = False) -> None:
        self.made: list[dict[str, Any]] = []
        self.fails = fails

    def ensure_user(
        self, *, email: str, username: str, external_id: str | None = None
    ) -> str:
        if self.fails:
            raise RuntimeError("the forge did not answer")
        context = current_call_context()
        self.made.append(
            {
                "for": call_subject(),
                "external_id": external_id,
                "email": email,
                "username": username,
                "vouched": vouched_by_first_party(context),
            }
        )
        return username


def _work(forge: Forge) -> tuple[WorkService, IAMHarness]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    work = WorkService(None)
    work.set_services(IEngine.Services(iam=iam, source_control=forge))  # type: ignore[arg-type]
    return work, IAMHarness(iam)


def test_a_person_s_forge_user_is_made_with_their_email_and_name_for_them_once():
    forge = Forge()
    work, h = _work(forge)
    mia = h.user("mia", email="mia@example.com", display_name="Mia Lane")

    work._ensure_forge_user(mia.id)
    work._ensure_forge_user(mia.id)  # once per person in this process

    assert forge.made == [
        {
            "for": mia.id,
            "external_id": mia.id,
            "email": "mia@example.com",
            "username": "mia-lane",
            "vouched": True,
        }
    ]


def test_with_no_email_or_no_forge_answer_the_start_says_why():
    work, h = _work(Forge())
    nameless = h.user("nemo")
    with pytest.raises(WorkInvalid, match="email"):
        work._ensure_forge_user(nameless.id)

    work, h = _work(Forge(fails=True))
    mia = h.user("mia", email="mia@example.com")
    with pytest.raises(WorkInvalid, match="did not answer"):
        work._ensure_forge_user(mia.id)


def test_a_forge_user_name_is_the_web_app_s():
    assert forge_username("Mia Lane", "mia@example.com") == "mia-lane"
    assert forge_username("", "mia.l@example.com") == "mia.l"
    assert forge_username("", "") == "abi-user"
