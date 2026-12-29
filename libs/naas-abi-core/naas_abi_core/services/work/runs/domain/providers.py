"""The coding agents a stage can start, how each takes a model and an effort, and which can resume a session.

The agent itself runs as an agent session; this module only checks what a stage asks for. A recipe names an
`agent_session` profile: by its id (`claude-code`), or by an agent provider's id (`claude`, as Standard was seeded
before recipes named profiles). `profiles` is the engine's map from agent providers to profiles
(`services.work.profiles`): the provider of a profile is the one the map sends to it.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

NO_PROFILES: Mapping[str, str] = {}


class InvalidPreset(ValueError):
    pass


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    executable: str
    # Every level its program takes with some model (empty: it has no effort setting). A model may take fewer: the agent
    # then starts with its own level, and its session says that the one asked for was refused.
    efforts: tuple[str, ...]
    effort_needs_model: bool = False
    resumes: bool = True  # can pick a conversation up again from its session ID


PROVIDERS: dict[str, Provider] = {
    p.id: p
    for p in (
        Provider(
            "claude", "Claude", "claude", ("low", "medium", "high", "xhigh", "max")
        ),
        Provider(
            "codex",
            "Codex",
            "codex",
            ("low", "medium", "high", "xhigh", "max", "ultra"),
        ),
        Provider(
            "cursor",
            "Cursor",
            "cursor-agent",
            ("low", "medium", "high"),
            effort_needs_model=True,
        ),
        Provider(
            "opencode",
            "OpenCode",
            "opencode",
            ("low", "medium", "high", "xhigh", "max"),
        ),
    )
}


def provider_of(
    name: str, profiles: Mapping[str, str] = NO_PROFILES
) -> Provider | None:
    """The agent provider that a recipe's `name` runs: the provider with that id, or the one that `profiles` maps to
    that profile. None for a profile that the map does not give."""
    name = name.strip()
    if name in PROVIDERS:
        return PROVIDERS[name]
    return next((p for p in PROVIDERS.values() if profiles.get(p.id) == name), None)


def profile_of(name: str, profiles: Mapping[str, str] = NO_PROFILES) -> str:
    """The profile that a recipe's `name` starts: the one `profiles` gives a provider, else `name` itself."""
    name = name.strip()
    return profiles.get(name, name)


def same_agent(
    a: "AgentPreset", b: "AgentPreset", profiles: Mapping[str, str] = NO_PROFILES
) -> bool:
    """Whether two presets start the same agent: the same profile (`claude` and the profile it maps to are one), the
    same model and the same effort."""
    return (profile_of(a.provider, profiles), a.model, a.effort) == (
        profile_of(b.provider, profiles),
        b.model,
        b.effort,
    )


def provider_label(provider: str, profiles: Mapping[str, str] = NO_PROFILES) -> str:
    """How a provider is named: its label, or its id when it is not known here."""
    known = provider_of(provider, profiles)
    return known.label if known is not None else provider


# Both are matched whole (`fullmatch`): `$` also matches before a final newline.
# Which models an agent offers comes from the offer of its workspace; none are listed here. Model names travel as
# single arguments (never through a shell), but stay plain anyway.
MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@\[\]=,+-]{0,127}$")
# Session IDs come from the agents (UUIDs, or `ses_…` for OpenCode). They can become arguments too: never a flag.
SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@dataclass(frozen=True)
class AgentPreset:
    """Which agent works on a task: provider, plus optional model and effort (the agent's defaults otherwise)."""

    provider: str
    model: str | None = None
    effort: str | None = None


def validate_preset(
    provider: str,
    model: str | None,
    effort: str | None,
    profiles: Mapping[str, str] = NO_PROFILES,
) -> AgentPreset:
    """`provider`: an agent provider's id, or the profile that `profiles` maps one to; it is kept as it is given."""
    spec = provider_of(provider, profiles)
    if spec is None:
        known = [*PROVIDERS, *(v for k, v in profiles.items() if k in PROVIDERS)]
        raise InvalidPreset(
            f"Unknown provider {provider!r}; choose one of {', '.join(dict.fromkeys(known))}."
        )
    model = (model or "").strip() or None
    effort = (effort or "").strip() or None
    if model is not None and not MODEL.fullmatch(model):
        raise InvalidPreset(f"That model name is not valid: {model!r}.")
    if effort is not None:
        if not spec.efforts:
            raise InvalidPreset(f"{spec.label} has no effort setting.")
        if effort not in spec.efforts:
            raise InvalidPreset(
                f"{spec.label} effort must be one of {', '.join(spec.efforts)}."
            )
        if spec.effort_needs_model and model is None:
            raise InvalidPreset(
                f"{spec.label} sets the effort through the model: choose a model too."
            )
    return AgentPreset(provider, model, effort)


def usable_session_id(session_id: str | None) -> bool:
    return session_id is not None and SESSION_ID.fullmatch(session_id) is not None
