"""What one user, workspace or client address may spend (``usage_limits``).

The platform's model, speech and search keys, its disk and its CPU are shared by
everyone who signs in. Each limit below bounds one caller's share of them
(``services/usage_limits.py``); the defaults sit well above what a person does by
hand, so only scripts and abuse meet them::

    usage_limits:
      model_turns_per_user: {requests: 60, window_seconds: 60}
      model_chars_per_user_per_day: 20000000
      speech_models: [openai/gpt-4o-mini-tts]

A request rate of 0 requests, or a budget of 0, turns that limit off;
``rate_limit_enabled: false`` turns every one off.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

_DAY_SECONDS = 24 * 60 * 60
_GIB = 1024 * 1024 * 1024


class RequestRate(BaseModel):
    """At most ``requests`` calls in any ``window_seconds`` (at most a day)."""

    model_config = ConfigDict(extra="forbid")

    requests: int = Field(ge=0)
    window_seconds: int = Field(ge=1, le=_DAY_SECONDS)


class UsageLimitsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Model turns: the chat (/api/chat/complete, /api/chat/stream) and the
    # OpenAI-compatible gateway (/v1/chat/completions) count against the same
    # limits, per user and per workspace the turn runs in.
    model_turns_per_user: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=60, window_seconds=60)
    )
    model_turns_per_workspace: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=600, window_seconds=60)
    )
    # Characters a client asks to send to a model in 24 hours: the message, the
    # history and the system prompt of each turn. The token budget's stand-in
    # (about four characters a token): Nexus does not meter a provider's tokens.
    model_chars_per_user_per_day: int = Field(default=20_000_000, ge=0)
    model_chars_per_workspace_per_day: int = Field(default=200_000_000, ge=0)
    # What one image sent to a model counts against those budgets, whatever its
    # size: a provider bills an image in vision tokens (about 1,500 for a large one).
    model_chars_per_image: int = Field(default=6_000, ge=0)

    # Text to speech (/api/speech) on the platform's key.
    speech_per_user: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=30, window_seconds=60)
    )
    speech_chars_per_user_per_day: int = Field(default=1_000_000, ge=0)
    # Speech models a caller may name, besides the platform's defaults and those
    # its secrets configure (OPENROUTER_TTS_MODEL, OPENAI_TTS_MODEL, ...).
    speech_models: list[str] = Field(default_factory=list)

    # Transcription (/api/transcribe) on the platform's key.
    transcribe_per_user: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=30, window_seconds=60)
    )
    transcribe_max_bytes: int = Field(default=25 * 1024 * 1024, ge=1)
    transcribe_bytes_per_user_per_day: int = Field(default=_GIB, ge=0)

    # Web search (/api/search/web) and its suggestions (/api/search/suggestions),
    # which call fixed external hosts.
    web_search_per_user: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=60, window_seconds=60)
    )
    search_suggestions_per_user: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=240, window_seconds=60)
    )

    # Starting a sign-in (/api/auth/oidc/login) and routing an email to its
    # provider (/api/auth/oidc/route): public routes, counted per client address.
    sign_in_per_ip: RequestRate = Field(
        default_factory=lambda: RequestRate(requests=120, window_seconds=300)
    )

    # Images uploaded for ontology and graph icons, kept per workspace.
    icon_images_per_workspace: int = Field(default=500, ge=0)
    # Bytes one workspace's files (Workspace Files) may hold; an upload or an
    # extraction that would pass it is refused.
    workspace_storage_bytes: int = Field(default=50 * _GIB, ge=0)
    # Bytes of files one folder archive (a zip download) may hold.
    archive_max_bytes: int = Field(default=2 * _GIB, ge=0)
