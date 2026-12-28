"""The model and the effort of a session's agent: what was asked for, what its
program reports, and the effort set at each start (the fake agent, which
reports as each program does)."""

from __future__ import annotations

import asyncio
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.services.agent_session import AgentSessionRunner as runner_module
from naas_abi_core.services.agent_session.adapters.agent_session_codec import (
    pb_to_session,
    pb_to_spec,
    session_to_pb,
    spec_to_pb,
)
from naas_abi_core.services.agent_session.adapters.secondary import profile_codec
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_from_data,
    session_to_data,
)
from naas_abi_core.services.agent_session.agent_reports import (
    CLAUDE_EFFORT_COMMAND,
    ClaudeCodeReports,
    ProgramReports,
    claude_effort_meta,
    reports_of,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentInfo,
    AgentSettings,
    AgentValue,
    EventKind,
    InvalidContentError,
    InvalidProfileError,
    Profile,
    ValueSource,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    check_spec,
    spec_from_input,
)
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.support import (
    FAKE_MODEL,
    build,
    events,
    of_kind,
    program_of,
    spec_of,
    wait_for,
    wait_state,
    wait_turn_end,
)


def program(as_: str = "", **env: str) -> Profile:
    """The fake agent that reports as ``as_`` ("": it reports nothing)."""
    given = {**({"FAKE_ACP_AS": as_} if as_ else {}), **env}
    return Profile(
        id="fake",
        command="fake-acp-agent",
        name="Fake",
        env=given,
        terminal=("fake-acp-agent", "--tui", "{session_id}"),
    )


@pytest.fixture
def engine(tmp_path: Path) -> Any:
    services = []

    def make(profile: Profile, **changes: Any) -> Any:
        service = build(
            tmp_path,
            profiles=ProfileCatalog(
                programs=[program_of(profile)],
                builtins=[(profile.id, spec_of(profile, **changes))],
            ),
        )
        service.start_runner("engine-1")
        services.append(service)
        return service

    yield make
    for service in services:
        service.stop_runner()


def begin(service: Any, **options: Any) -> str:
    session = service.start(workspace_id="ws", profile_id="fake", **options)
    wait_state(service, session.id, "idle")
    return session.id


def say(service: Any, session_id: str, text: str) -> None:
    wait_turn_end(service, session_id, service.prompt(session_id, text))


def told(service: Any, session_id: str) -> list[dict[str, Any]]:
    return [e.data for e in of_kind(service, session_id, EventKind.AGENT_SETTINGS)]


def now(service: Any, session_id: str) -> AgentSettings:
    settings = service.get(session_id).agent_settings
    assert settings is not None
    return settings


def ended(service: Any, session_id: str) -> None:
    """The agent stops with its engine; another engine then runs."""
    service.stop_runner()
    wait_state(service, session_id, "stopped")
    service.start_runner("engine-2")


def value(
    asked: str | None, value: str | None, source: str | None, refused: bool = False
) -> dict[str, Any]:
    return {"asked": asked, "value": value, "source": source, "refused": refused}


# -- each program's reports ------------------------------------------------------------


def test_a_program_that_reports_nothing_is_only_asked_for(engine: Any) -> None:
    service = engine(program())
    session_id = begin(service)
    assert told(service, session_id) == [
        {
            "program": "Fake",
            "model": value(FAKE_MODEL, None, "asked"),
            "effort": value(None, None, None),
        }
    ]
    say(service, session_id, "text helper newmodel neweffort")
    assert len(told(service, session_id)) == 1


@pytest.mark.parametrize("as_", ["codex", "opencode"])
def test_the_options_of_a_program_are_its_values(engine: Any, as_: str) -> None:
    service = engine(program(as_))
    session_id = begin(service)
    settings = now(service, session_id)
    # The program's own id of the profile's model is that model.
    assert settings.model == AgentValue(asked=FAKE_MODEL, option=FAKE_MODEL)
    assert settings.model.source is ValueSource.OPTION
    assert settings.effort == AgentValue(option="low")
    say(service, session_id, "newmodel")
    assert now(service, session_id).model.value == "haiku"
    assert [t["model"]["value"] for t in told(service, session_id)] == [
        FAKE_MODEL,
        "haiku",
    ]


def test_claude_code_says_its_answers_model_and_its_hooks_effort(engine: Any) -> None:
    service = engine(program("claude-code", FAKE_ACP_USED_MODEL="claude-sonnet-5-5"))
    session_id = begin(service)
    # Before its first answer: its options, where ``default`` names no level.
    assert told(service, session_id) == [
        {
            "program": "Fake",
            "model": value(FAKE_MODEL, FAKE_MODEL, "option"),
            "effort": value(None, None, None),
        }
    ]
    say(service, session_id, "text")
    say(service, session_id, "text")
    assert now(service, session_id) == AgentSettings(
        program="Fake",
        model=AgentValue(asked=FAKE_MODEL, option=FAKE_MODEL, used="claude-sonnet-5-5"),
        effort=AgentValue(used="high"),
    )
    # One event for each change, none for a turn that changes nothing.
    assert [
        (t["model"]["value"], t["effort"]["value"]) for t in told(service, session_id)
    ] == [
        (FAKE_MODEL, None),
        ("claude-sonnet-5-5", None),
        ("claude-sonnet-5-5", "high"),
    ]
    # The raw hook message is not in the timeline.
    assert "abi-effort" not in str([e.data for e in events(service, session_id)])


def test_a_typed_change_shows_at_once(engine: Any) -> None:
    service = engine(program("claude-code"))
    session_id = begin(service, effort="high")
    say(service, session_id, "text")
    say(service, session_id, "neweffort")
    assert now(service, session_id).effort.value == "low"
    say(service, session_id, "newmodel")
    settings = now(service, session_id)
    assert settings.model == AgentValue(
        asked=FAKE_MODEL, option="haiku", used="claude-haiku-5-5"
    )
    assert settings.effort.value == "low"  # its option still says high


# The runner's events of three sessions, which the web app's timeline test reads
# too (``settings.test.ts``): what the page gets is what the runner writes.
WRITTEN = Path(__file__).parent / "data" / "agent_settings_events.json"


@pytest.mark.parametrize(
    ("case", "prompts"),
    [
        ("the provider changes the model", ["text", "fallback text", "text"]),
        ("typed changes", ["text", "newmodel", "neweffort", "text"]),
        ("a change after a resume", ["text", None, "text", "fallback text"]),
    ],
)
def test_the_events_that_the_page_reads(
    engine: Any, case: str, prompts: list[str | None]
) -> None:
    service = engine(program("claude-code", FAKE_ACP_MODEL="claude-sonnet-5"))
    session_id = begin(service, effort="high")
    for prompt in prompts:
        if prompt is None:
            ended(service, session_id)
            service.resume(session_id)
            wait_state(service, session_id, "idle")
        else:
            say(service, session_id, prompt)
    assert told(service, session_id) == json.loads(WRITTEN.read_text())[case]


def test_a_helper_agent_changes_nothing(engine: Any) -> None:
    service = engine(program("claude-code"))
    session_id = begin(service, effort="high")
    say(service, session_id, "text")
    before = told(service, session_id)
    say(service, session_id, "helper text")
    assert told(service, session_id) == before


def test_a_model_with_no_effort_reports_none(engine: Any) -> None:
    service = engine(program("claude-code", FAKE_ACP_EFFORTS=""))
    session_id = begin(service)
    say(service, session_id, "text")
    assert now(service, session_id).effort == AgentValue()


# -- the effort asked for --------------------------------------------------------------


@pytest.mark.parametrize("as_", ["claude-code", "codex", "opencode"])
def test_the_starts_effort_comes_before_the_profiles(engine: Any, as_: str) -> None:
    service = engine(program(as_), effort="low")
    of_profile = begin(service)
    assert now(service, of_profile).effort == AgentValue(asked="low", option="low")
    of_start = begin(service, effort="max")
    assert now(service, of_start).effort == AgentValue(asked="max", option="max")
    # Written once, before the session is idle.
    kinds = [e.kind for e in events(service, of_start)]
    assert kinds.count(EventKind.AGENT_SETTINGS) == 1
    assert kinds[-1] is EventKind.STATUS


def test_no_effort_chosen_asks_the_program_for_none(
    engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*args: Any) -> None:
        raise AssertionError("no effort was chosen")

    monkeypatch.setattr(runner_module.AcpRunner, "_set_effort", never)
    begin(engine(program("codex")))


@pytest.mark.parametrize(
    ("env", "real"),
    [
        ({}, "low"),  # the program refuses this level
        ({"FAKE_ACP_EFFORTS": ""}, None),  # it has no such option
        ({"FAKE_ACP_EFFORT_HANGS": "1"}, "low"),  # it does not answer in time
    ],
)
def test_a_refused_effort_does_not_stop_the_start(
    engine: Any, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], real: str | None
) -> None:
    monkeypatch.setattr(runner_module, "EFFORT_SECONDS", 0.3)
    service = engine(program("codex", **env))
    session_id = begin(service, effort="xhigh" if not env else "max")
    effort = now(service, session_id).effort
    assert (effort.value, effort.refused) == (real, True)
    assert told(service, session_id)[-1]["effort"]["refused"] is True
    say(service, session_id, "text")


def test_a_program_that_reports_nothing_refuses_an_effort(engine: Any) -> None:
    service = engine(program())
    session_id = begin(service, effort="high")
    assert told(service, session_id)[-1]["effort"] == value("high", None, "asked", True)


@pytest.mark.parametrize("effort", ["default", "High", "a b", "-x", "x" * 40])
def test_an_effort_is_a_levels_name(engine: Any, effort: str) -> None:
    service = engine(program("codex"))
    with pytest.raises(InvalidContentError):
        service.start(workspace_id="ws", profile_id="fake", effort=effort)
    with pytest.raises(InvalidProfileError):
        check_spec(
            spec_from_input(
                {
                    "name": "P",
                    "program": "fake",
                    "model": FAKE_MODEL,
                    "runs": "sandbox",
                    "effort": effort,
                }
            ),
            {"fake": program_of(program())},
        )


# -- resume, takeover --------------------------------------------------------------------


def test_a_resume_reads_again_and_sets_the_effort_again(engine: Any) -> None:
    service = engine(program("claude-code"))
    session_id = begin(service, effort="max")
    say(service, session_id, "newmodel neweffort")
    assert now(service, session_id).effort.value == "low"
    ended(service, session_id)
    # Stopped, it keeps what it last worked with.
    assert now(service, session_id).model.value == "claude-haiku-5-5"
    service.resume(session_id)
    wait_state(service, session_id, "idle")
    settings = now(service, session_id)
    assert settings.model == AgentValue(asked=FAKE_MODEL, option=FAKE_MODEL)
    assert settings.effort == AgentValue(asked="max", option="max")


def test_a_resume_may_change_the_effort(engine: Any) -> None:
    service = engine(program("claude-code"))
    session_id = begin(service, effort="max")
    say(service, session_id, "text")
    service.resume(session_id, effort="low")  # its agent is live: it is asked now
    wait_for(lambda: now(service, session_id).effort.asked == "low", what="low")
    assert now(service, session_id).effort == AgentValue(asked="low", option="low")
    assert service.store.get_session(session_id).profile.effort == "low"
    service.resume(session_id, effort="")
    wait_for(lambda: now(service, session_id).effort.asked is None, what="none")
    assert now(service, session_id).effort.value == "low"
    with pytest.raises(InvalidContentError):
        service.resume(session_id, effort="default")


@pytest.mark.parametrize("live", [True, False])
def test_a_resume_with_no_effort_returns_to_the_profiles(
    engine: Any, live: bool
) -> None:
    service = engine(program("opencode"), effort="high")
    session_id = begin(service)

    def resume(effort: str) -> AgentValue:
        if not live:
            ended(service, session_id)
        service.resume(session_id, effort=effort)
        wait_state(service, session_id, "idle")
        asked = effort or "high"
        wait_for(
            lambda: now(service, session_id).effort == AgentValue(asked, option=asked),
            what=asked,
        )
        return now(service, session_id).effort

    resume("")  # as its start: nothing was chosen
    resume("max")
    resume("")  # the choice is taken back
    # A start with an effort of its own keeps the profile's apart too.
    session_id = begin(service, effort="low")
    resume("")


@pytest.mark.parametrize("while_it_starts", [True, False])
def test_a_resumes_effort_stays_when_its_start_fails(
    engine: Any, monkeypatch: pytest.MonkeyPatch, while_it_starts: bool
) -> None:
    service = engine(program("opencode"))
    session_id = begin(service)
    ended(service, session_id)

    def kept() -> bool:
        return service.store.get_session(session_id).profile.effort == "max"

    async def fails(*args: Any) -> None:
        for _ in range(500):
            if kept():
                raise RuntimeError("no credential today")
            await asyncio.sleep(0.01)
        raise AssertionError("the effort was not kept")

    with monkeypatch.context() as patched:
        patched.setattr(runner_module.AcpRunner, "_choose_credential", fails)
        if while_it_starts:
            service.resume(session_id)
        service.resume(session_id, effort="max")
        wait_for(
            lambda: any(
                "no credential today" in str(e.data)
                for e in events(service, session_id)
            ),
            what="the failed start",
        )
        wait_state(service, session_id, "stopped")
    service.resume(session_id)
    wait_state(service, session_id, "idle")
    assert now(service, session_id).effort == AgentValue("max", option="max")


def test_a_takeover_shows_no_old_value(engine: Any) -> None:
    service = engine(program("claude-code"))
    session_id = begin(service, effort="max")
    say(service, session_id, "newmodel")
    service.take_over(session_id)
    wait_state(service, session_id, "taken_over")
    assert now(service, session_id) == AgentSettings(
        program="Fake",
        model=AgentValue(asked=FAKE_MODEL),
        effort=AgentValue(asked="max"),
    )
    service.give_back(session_id)
    wait_state(service, session_id, "idle")
    assert now(service, session_id).effort == AgentValue(asked="max", option="max")
    assert now(service, session_id).model.source is ValueSource.OPTION


# -- stored sessions ------------------------------------------------------------------------


def test_an_old_session_opens_with_what_was_asked_for(engine: Any) -> None:
    service = engine(program("claude-code"))
    stored = session_to_data(service.store.get_session(begin(service, effort="max")))
    kept = session_from_data(stored, 1).settings
    assert kept is not None and kept.effort.option == "max"
    del stored["settings"]
    for field in ("effort", "own_effort", "program_name", "model_id"):
        del stored["profile"][field]
    old = session_from_data(stored, 1)
    assert old.settings is None
    assert old.agent_settings == AgentSettings(
        program="fake", model=AgentValue(asked=FAKE_MODEL)
    )
    assert replace(old, profile=None).agent_settings is None


@pytest.mark.parametrize(
    "settings",
    [
        None,
        AgentSettings(),
        AgentSettings(
            program="Fake",
            model=AgentValue(asked="a", used="b", option="c"),
            effort=AgentValue(asked="max", option="low", refused=True),
        ),
    ],
)
def test_the_values_go_over_the_wire(
    engine: Any, settings: AgentSettings | None
) -> None:
    service = engine(program())
    stored = service.store.get_session(begin(service, effort="high"))
    session = replace(stored, settings=settings)
    # With none, the wire says what the profile asks for: a client has no copy of it.
    assert pb_to_session(session_to_pb(session)).settings == session.agent_settings
    assert (
        pb_to_session(session_to_pb(replace(session, profile=None))).settings
        == settings
    )


def test_a_profile_keeps_its_effort() -> None:
    spec = spec_of(program(), effort="high")
    assert profile_codec.spec_from_data(profile_codec.spec_to_data(spec)) == spec
    assert pb_to_spec(spec_to_pb(spec)) == spec
    old = profile_codec.spec_to_data(spec)
    del old["effort"]
    assert profile_codec.spec_from_data(old).effort is None


# -- Claude Code's hook ----------------------------------------------------------------------


CLAUDE = AgentInfo("@agentclientprotocol/claude-agent-acp", "1", 1, True)


def test_the_hook_is_added_to_the_meta_that_is_there() -> None:
    given: dict[str, Any] = {
        "systemPrompt": {"append": "Be brief."},
        "claudeCode": {
            "emitRawSDKMessages": [{"type": "result"}],
            "options": {
                "allowedTools": ["Read"],
                "settings": {"hooks": {"Stop": [{"hooks": ["mine"]}]}},
            },
        },
    }
    meta = reports_of(CLAUDE, program()).meta(given)
    ours = claude_effort_meta()["claudeCode"]
    assert meta["systemPrompt"] == {"append": "Be brief."}
    claude = meta["claudeCode"]
    assert claude["emitRawSDKMessages"] == [
        {"type": "result"},
        *ours["emitRawSDKMessages"],
    ]
    assert claude["options"]["allowedTools"] == ["Read"]
    assert claude["options"]["includeHookEvents"] is True
    hooks = claude["options"]["settings"]["hooks"]
    assert hooks["Stop"] == [
        {"hooks": ["mine"]},
        *ours["options"]["settings"]["hooks"]["Stop"],
    ]
    assert "PreToolUse" in hooks
    assert given["claudeCode"]["emitRawSDKMessages"] == [{"type": "result"}]


@pytest.mark.parametrize("name", ["OpenCode", "@agentclientprotocol/codex-acp", ""])
def test_another_program_gets_no_hook(name: str) -> None:
    reports = reports_of(AgentInfo(name, "1", 1, True), program())
    assert type(reports) is ProgramReports
    assert reports.meta({"a": 1}) == {"a": 1}


@pytest.mark.parametrize(
    ("stdin", "said"),
    [
        ('{"hook_event_name":"Stop","session_id":"s"}', "abi-effort=high"),
        ('{"agent_id":"a1","agent_type":"general-purpose"}', ""),
    ],
)
def test_the_hooks_command_says_nothing_in_a_helper_agent(
    stdin: str, said: str
) -> None:
    ran = subprocess.run(
        ["sh", "-c", CLAUDE_EFFORT_COMMAND],
        input=stdin,
        env={"CLAUDE_EFFORT": "high", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert ran.stdout == said


@pytest.mark.parametrize(
    ("changes", "effort"),
    [
        ({}, "high"),
        ({"stdout": "abi-effort=high\n"}, "high"),
        ({"stdout": "abi-effort="}, None),
        ({"stdout": "abi-effort=default"}, None),
        ({"stdout": "hello abi-effort=high"}, "low"),
        ({"stdout": "abi-effort=high; rm"}, "low"),
        ({"stdout": None}, "low"),
        ({"hook_event": "SessionStart"}, "low"),
        ({"subtype": "init"}, "low"),
    ],
)
def test_only_the_hooks_own_output_is_read(
    changes: dict[str, Any], effort: str | None
) -> None:
    known = AgentSettings(effort=AgentValue(used="low", option="max"))
    message = {
        "subtype": "hook_response",
        "hook_event": "Stop",
        "stdout": "abi-effort=high",
        **changes,
    }
    reports = ClaudeCodeReports(program())
    params = {"sessionId": "s1", "message": message}
    for method in ("claude/sdkMessage", "_claude/sdkMessage"):
        read = reports.notification(known, method, params, "s1")
        # With no level said, what the program accepted is still known.
        assert read.effort == AgentValue(used=effort, option="max")
    assert reports.notification(known, "claude/sdkMessage", params, "s2") == known
    assert reports.notification(known, "other", params, "s1") == known
    assert reports.notification(known, "claude/sdkMessage", {}, None) == known
