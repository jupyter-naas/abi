"""Which collections a workspace shows (#1935): its own always, another workspace's
never, the others (the platform's, an organization's) where its offer gives them and
neither it nor its organization closes them."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.vectors.access import Scope

SCOPE = Scope(
    workspace_id="ws-1",
    closed=frozenset({"secret", "chat_one"}),
    placements={
        "chat_one": "ws-1",
        "chat_two": "ws-2",
        "given": None,
        "secret": None,
        "not_given": None,
    },
    given=frozenset({"given", "secret", "chat_two"}),
)


def test_its_own_is_shown_whatever_its_offer_says():
    assert not SCOPE.hides("chat_one") and SCOPE.own("chat_one")


def test_another_workspaces_is_never_shown_even_given():
    assert SCOPE.hides("chat_two") and not SCOPE.own("chat_two")


def test_the_platforms_is_shown_where_given_and_not_closed():
    assert not SCOPE.hides("given")
    assert SCOPE.hides("secret")  # given, then closed
    assert SCOPE.hides("not_given")  # opened by nothing
