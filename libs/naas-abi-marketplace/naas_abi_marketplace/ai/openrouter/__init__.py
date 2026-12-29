from naas_abi_core.models.Model import ModelProvider
from naas_abi_core.module.Module import (
    BaseModule,
    ModuleConfiguration,
    ModuleDependencies,
)
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)


class ABIModule(BaseModule):
    name: str = "OpenRouter"
    description: str = "OpenRouter unified API gateway for accessing multiple AI model providers with a single API key."
    logo_url: str = "https://pbs.twimg.com/profile_images/1682268668321726464/NEb6_n7n_400x400.jpg"
    slug: str = "openrouter"
    tags: list[str] = ["openrouter", "api gateway", "multi-model"]
    dependencies: ModuleDependencies = ModuleDependencies(
        modules=[],
        services=[ModelRegistryService, ObjectStorageService],
    )

    class Configuration(ModuleConfiguration):
        """
        Configuration example:

        module: naas_abi_marketplace.ai.openrouter
        enabled: true
        config:
            openrouter_api_key: "{{ secret.OPENROUTER_API_KEY }}"
            datastore_path: "openrouter"
        """

        openrouter_api_key: str
        datastore_path: str = "openrouter"

    def on_load(self):
        super().on_load()

        # Any other audio model of OpenRouter, by its OpenRouter id.
        from naas_abi_marketplace.ai.openrouter import audio

        api_key = self.configuration.openrouter_api_key
        registry = self.engine.services.model_registry
        registry.register_transcription_provider(
            ModelProvider.OPENROUTER,
            lambda model_id: audio.transcription_model(model_id, api_key),
        )
        registry.register_speech_provider(
            ModelProvider.OPENROUTER,
            lambda model_id: audio.speech_model(model_id, api_key),
        )
