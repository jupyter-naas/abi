"""Human confirmation of agent tool calls (``confirmation.py``)."""

from __future__ import annotations

import contextvars
import time
from typing import Any

import pytest
from langchain_core.tools import tool
from naas_abi_core.services.agent.confirmation import (
    AWAITING_CONFIRMATION,
    ConfirmationChannel,
    ConfirmationNotFound,
    PendingConfirmations,
    TurnTrust,
    agent_confirmation_channel,
    agent_turn_trust,
    confirmations_granted,
    needs_confirmation,
    run_confirmation,
)
from naas_abi_core.services.agent.context import agent_user_id


def _make_tool(calls: list[dict]):
    @tool
    @needs_confirmation(lambda role, member: f"Make {member} {role}")
    def set_role(member: str, role: str = "member") -> dict:
        """Change a member's role."""
        calls.append({"member": member, "role": role})
        return {"status": "updated", "member": member, "role": role}

    return set_role


def _bound(store: PendingConfirmations, user: str = "u1", thread: str = "t1"):
    ctx = contextvars.copy_context()
    channel = ConfirmationChannel(user_id=user, thread_id=thread, store=store)

    def _bind() -> None:
        agent_user_id.set(user)
        agent_confirmation_channel.set(channel)

    ctx.run(_bind)
    return ctx, channel


def test_a_guarded_tool_changes_nothing_until_confirmed() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations()
    ctx, channel = _bound(store)

    out = ctx.run(set_role.invoke, {"member": "bob", "role": "admin"})

    assert calls == []
    assert out["status"] == AWAITING_CONFIRMATION
    asked = channel.drain()
    assert [p.id for p in asked] == [out["confirmation_id"]]
    view = asked[0].view()
    assert view["tool"] == "set_role"
    assert view["summary"] == "Make bob admin"
    assert view["arguments"] == {"member": "bob", "role": "admin"}
    assert channel.drain() == []

    result = run_confirmation(
        out["confirmation_id"], user_id="u1", approve=True, store=store
    )

    assert calls == [{"member": "bob", "role": "admin"}]
    assert result["status"] == "done"
    assert result["result"]["status"] == "updated"


def test_a_confirmed_call_runs_once() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations()
    ctx, _ = _bound(store)
    out = ctx.run(set_role.invoke, {"member": "bob"})

    run_confirmation(out["confirmation_id"], user_id="u1", approve=True, store=store)
    with pytest.raises(ConfirmationNotFound):
        run_confirmation(
            out["confirmation_id"], user_id="u1", approve=True, store=store
        )
    assert len(calls) == 1


def test_a_declined_call_never_runs() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations()
    ctx, _ = _bound(store)
    out = ctx.run(set_role.invoke, {"member": "bob"})

    result = run_confirmation(
        out["confirmation_id"], user_id="u1", approve=False, store=store
    )

    assert result["status"] == "declined"
    assert calls == []
    with pytest.raises(ConfirmationNotFound):
        run_confirmation(
            out["confirmation_id"], user_id="u1", approve=True, store=store
        )


def test_only_the_user_of_the_turn_confirms() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations()
    ctx, _ = _bound(store, user="u1")
    out = ctx.run(set_role.invoke, {"member": "bob"})

    with pytest.raises(ConfirmationNotFound):
        run_confirmation(
            out["confirmation_id"], user_id="u2", approve=True, store=store
        )
    assert calls == []
    # Still pending for its own user.
    run_confirmation(out["confirmation_id"], user_id="u1", approve=True, store=store)
    assert len(calls) == 1


def test_an_expired_confirmation_is_gone() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations(ttl_s=0.01)
    ctx, _ = _bound(store)
    out = ctx.run(set_role.invoke, {"member": "bob"})
    time.sleep(0.02)

    with pytest.raises(ConfirmationNotFound):
        run_confirmation(
            out["confirmation_id"], user_id="u1", approve=True, store=store
        )
    assert calls == []


def test_the_confirmed_call_runs_as_the_turn_that_asked() -> None:
    seen: list[str | None] = []

    @tool
    @needs_confirmation(lambda: "Who am I")
    def whoami() -> str:
        """Report the acting user."""
        seen.append(agent_user_id.get())
        return "ok"

    store = PendingConfirmations()
    ctx, _ = _bound(store, user="u1")
    out = ctx.run(whoami.invoke, {})

    # The approving request runs in a context of its own.
    contextvars.Context().run(
        run_confirmation,
        out["confirmation_id"],
        user_id="u1",
        approve=True,
        store=store,
    )
    assert seen == ["u1"]


def test_without_a_channel_the_tool_refuses() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)

    out = contextvars.Context().run(set_role.invoke, {"member": "bob"})

    assert calls == []
    assert "error" in out
    assert out["needs_confirmation"] is True


def test_when_false_runs_without_asking() -> None:
    calls: list[str] = []

    @tool
    @needs_confirmation(
        lambda path: f"Write {path}", when=lambda path: path.startswith("/")
    )
    def write(path: str) -> str:
        """Write a file."""
        calls.append(path)
        return "written"

    out = contextvars.Context().run(write.invoke, {"path": "src/a.py"})
    assert out == "written"
    refused = contextvars.Context().run(write.invoke, {"path": "/etc/passwd"})
    assert refused["needs_confirmation"] is True
    assert calls == ["src/a.py"]


def test_confirmations_granted_runs_directly() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)

    def _run() -> Any:
        with confirmations_granted():
            return set_role.invoke({"member": "bob"})

    out = contextvars.Context().run(_run)
    assert out["status"] == "updated"
    assert len(calls) == 1


def test_the_next_turn_hears_what_the_user_decided() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations()
    ctx, _ = _bound(store, thread="t1")
    first = ctx.run(set_role.invoke, {"member": "bob", "role": "admin"})
    second = ctx.run(set_role.invoke, {"member": "eve", "role": "admin"})

    run_confirmation(first["confirmation_id"], user_id="u1", approve=True, store=store)
    run_confirmation(
        second["confirmation_id"], user_id="u1", approve=False, store=store
    )

    assert store.take_resolutions("t1", user_id="u2") == []
    notes = store.take_resolutions("t1", user_id="u1")
    assert [(n.summary, n.approved) for n in notes] == [
        ("Make bob admin", True),
        ("Make eve admin", False),
    ]
    assert store.take_resolutions("t1", user_id="u1") == []


def test_a_failing_confirmed_call_reports_a_failure() -> None:
    @tool
    @needs_confirmation(lambda: "Explode")
    def explode() -> str:
        """Fail."""
        raise RuntimeError("secret dsn postgres://x")

    store = PendingConfirmations()
    ctx, _ = _bound(store)
    out = ctx.run(explode.invoke, {})

    result = run_confirmation(
        out["confirmation_id"], user_id="u1", approve=True, store=store
    )
    assert result["status"] == "failed"
    assert "postgres" not in str(result)


def test_turn_trust_holds_urls_of_the_user_message_and_added_results() -> None:
    trust = TurnTrust.from_text("Summarize https://example.com/a?b=1 please.")
    assert trust.trusts("https://example.com/a?b=1")
    assert trust.trusts("HTTPS://EXAMPLE.COM/a?b=1#frag")
    assert not trust.trusts("https://example.com/a?b=2")
    trust.add(["https://news.example.org/x"])
    assert trust.trusts("https://news.example.org/x")


def test_turn_trust_is_read_from_the_turn() -> None:
    trust = TurnTrust.from_text("")

    def _run() -> bool:
        agent_turn_trust.set(trust)
        trust.add(["https://a.example/"])
        bound = agent_turn_trust.get()
        return bound is not None and bound.trusts("https://a.example/")

    assert contextvars.Context().run(_run)


# -- review round 1 ---------------------------------------------------------------------------------


def _waiting(store: PendingConfirmations, told: list[str], user: str = "u1") -> str:
    """A process (as OpenCode) waiting on the user's answer: its pending id."""
    from naas_abi_core.services.agent.confirmation import request_confirmation

    ctx, _ = _bound(store, user=user)
    pending = ctx.run(
        request_confirmation,
        tool="opencode_permission",
        summary="Run bash",
        arguments={},
        run=lambda: told.append("once"),
        on_decline=lambda: told.append("reject"),
    )
    assert pending is not None
    return pending.id


def test_an_expired_request_is_declined_once() -> None:
    told: list[str] = []
    store = PendingConfirmations(ttl_s=0.01)
    pending = _waiting(store, told)
    time.sleep(0.02)

    assert store.sweep() == 1
    assert store.sweep() == 0
    with pytest.raises(ConfirmationNotFound):
        run_confirmation(pending, user_id="u1", approve=True, store=store)
    assert told == ["reject"]
    (note,) = store.take_resolutions("t1", user_id="u1")
    assert (note.approved, note.outcome) == (False, "expired")


def test_the_sweeper_declines_what_nobody_answers() -> None:
    told: list[str] = []
    store = PendingConfirmations(ttl_s=0.01, sweep_every_s=0.01)
    _waiting(store, told)

    deadline = time.monotonic() + 2
    while not told and time.monotonic() < deadline:
        time.sleep(0.01)
    assert told == ["reject"]


def test_an_approved_call_runs_in_the_background_and_reports_its_end() -> None:
    import threading

    from naas_abi_core.services.agent.confirmation import (
        confirmation_status,
        start_confirmation,
    )

    release = threading.Event()

    @tool
    @needs_confirmation(lambda: "Run a long command")
    def slow() -> dict:
        """Take a while."""
        release.wait(5)
        return {"ok": True}

    store = PendingConfirmations()
    ctx, _ = _bound(store)
    out = ctx.run(slow.invoke, {})
    cid = out["confirmation_id"]
    assert confirmation_status(cid, user_id="u1", store=store)["status"] == "pending"

    started = start_confirmation(cid, user_id="u1", approve=True, store=store)
    assert started["status"] == "running"
    assert confirmation_status(cid, user_id="u1", store=store)["status"] == "running"
    with pytest.raises(ConfirmationNotFound):
        confirmation_status(cid, user_id="u2", store=store)
    with pytest.raises(ConfirmationNotFound):
        start_confirmation(cid, user_id="u1", approve=True, store=store)

    release.set()
    deadline = time.monotonic() + 5
    while confirmation_status(cid, user_id="u1", store=store)["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.01)
    final = confirmation_status(cid, user_id="u1", store=store)
    assert final["status"] == "done"
    assert final["result"] == {"ok": True}


def test_answers_are_kept_a_limited_time() -> None:
    calls: list[dict] = []
    set_role = _make_tool(calls)
    store = PendingConfirmations(keep_s=0.01)
    ctx, _ = _bound(store)
    out = ctx.run(set_role.invoke, {"member": "bob"})
    run_confirmation(out["confirmation_id"], user_id="u1", approve=False, store=store)
    time.sleep(0.02)

    assert store.take_resolutions("t1", user_id="u1") == []


def test_one_url_has_one_spelling() -> None:
    trust = TurnTrust.from_text("see https://Example.com and http://example.org:80/a")
    for url in (
        "https://example.com/",
        "https://example.com:443",
        "https://EXAMPLE.com/#top",
        "http://example.org/a",
    ):
        assert trust.trusts(url), url
    assert not trust.trusts("https://example.com:8443/")
    assert not trust.trusts("https://user@example.com.evil.example/")


def test_a_command_prompt_names_the_files_the_turn_wrote_unasked() -> None:
    from naas_abi_core.services.agent.confirmation import (
        note_unconfirmed_write,
        with_unconfirmed_writes,
    )

    def _run() -> str:
        agent_turn_trust.set(TurnTrust())
        assert with_unconfirmed_writes("Run git commit") == "Run git commit"
        note_unconfirmed_write("Makefile")
        note_unconfirmed_write("Makefile")
        return with_unconfirmed_writes("Run git commit")

    text = contextvars.Context().run(_run)
    assert text == "Run git commit (the agent also wrote, without asking: Makefile)"


def test_a_turn_sent_while_an_approved_action_runs_hears_it_was_approved() -> None:
    import threading

    from naas_abi_core.services.agent.confirmation import (
        resolutions_note,
        start_confirmation,
    )

    release = threading.Event()

    @tool
    @needs_confirmation(lambda: "Run the long build")
    def build() -> str:
        """Build."""
        release.wait(5)
        return "ok"

    store = PendingConfirmations()
    ctx, _ = _bound(store, thread="t-running")
    out = ctx.run(build.invoke, {})
    start_confirmation(out["confirmation_id"], user_id="u1", approve=True, store=store)

    note = resolutions_note(store.take_resolutions("t-running", user_id="u1"))
    release.set()
    assert "approved, still running: Run the long build" in note


def test_a_url_with_userinfo_is_never_given() -> None:
    """Security review: ``https://<data>@host/p`` would carry data to a trusted
    host in an Authorization header; userinfo makes a URL never trusted."""
    trust = TurnTrust.from_text("see https://host.example/p")
    assert trust.trusts("https://host.example/p")
    for url in (
        "https://x:y@host.example/p",
        "https://SECRET-TOKEN@host.example/p",
        "https://:pw@host.example/p",
    ):
        assert not trust.trusts(url), url
    assert not TurnTrust.from_text("https://a:b@host.example/p").trusts(
        "https://a:b@host.example/p"
    )
