"""The voice service of the running engine."""

from __future__ import annotations

from functools import cache

from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.registry_models import (
    RegistryVoiceModels,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.secret_models import (
    SecretVoiceModels,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.voice_secrets import (
    platform_secret,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.service import VoiceService


def _registry():
    from naas_abi import ABIModule

    return ABIModule.get_instance().engine.services.model_registry


def voice_service() -> VoiceService:
    """One per request: a secret is read once for it."""
    secret = cache(platform_secret)
    return VoiceService([RegistryVoiceModels(_registry, secret), SecretVoiceModels(secret)])
