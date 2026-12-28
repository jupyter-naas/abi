"""Which collections a workspace shows (#1935): its own always, another workspace's
never, the others (the platform's, an organization's) where its offer gives them and
neither it nor its organization closes them."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.vectors.access import Scope

SCOPE = Scope(
    workspace_id="ws-1",
    closed=frozenset({"secret", "kb_one"}),
    placements={
        "kb_one": "ws-1",
        "kb_two": "ws-2",
        "given": None,
        "secret": None,
        "not_given": None,
    },
    given=frozenset({"given", "secret", "kb_two"}),
)


def test_its_own_is_shown_whatever_its_offer_says():
    assert not SCOPE.hides("kb_one") and SCOPE.own("kb_one")


def test_another_workspaces_is_never_shown_even_given():
    assert SCOPE.hides("kb_two") and not SCOPE.own("kb_two")


def test_the_platforms_is_shown_where_given_and_not_closed():
    assert not SCOPE.hides("given")
    assert SCOPE.hides("secret")  # given, then closed
    assert SCOPE.hides("not_given")  # opened by nothing


def test_a_conversation_index_is_its_owners_alone_even_given():
    placements = {"chat_conv-a": "ws-1", "chat_conv-b": None}
    given = frozenset({"chat_conv-b"})
    stranger = Scope("ws-1", frozenset(), placements, given=given)
    owner = Scope("ws-1", frozenset(), placements, given=given, own_indexes=frozenset(placements))
    assert stranger.hides("chat_conv-a") and stranger.hides("chat_conv-b")
    assert not owner.hides("chat_conv-a") and not owner.hides("chat_conv-b")
