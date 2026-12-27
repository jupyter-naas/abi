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

SCALEWAY_BASE_URL = "https://api.scaleway.ai/v1"


class ABIModule(BaseModule):
    name: str = "Scaleway"
    description: str = (
        "Scaleway Generative APIs: open-weight chat and embedding models "
        "(Mistral, Qwen, Llama, Gemma, DeepSeek, GLM, gpt-oss) served from "
        "European data centers through an OpenAI-compatible API."
    )
    logo_url: str = "https://www.scaleway.com/favicon.ico"
    tags: list[str] = ["scaleway", "generative apis", "open-weight", "europe"]
    slug: str = "scaleway"
    dependencies: ModuleDependencies = ModuleDependencies(
        modules=[],
        services=[ModelRegistryService, ObjectStorageService],
    )

    class Configuration(ModuleConfiguration):
        """
        Configuration example:

        module: naas_abi_marketplace.ai.scaleway
        enabled: true
        config:
            scaleway_api_key: "{{ secret.SCW_SECRET_KEY }}"
            datastore_path: "scaleway"

        ``scaleway_project_id`` bills the calls to a project other than the
        key's default one (``https://api.scaleway.ai/<project_id>/v1``).
        """

        scaleway_api_key: str
        scaleway_project_id: str | None = None
        datastore_path: str = "scaleway"

        @property
        def base_url(self) -> str:
            if self.scaleway_project_id:
                return f"https://api.scaleway.ai/{self.scaleway_project_id}/v1"
            return SCALEWAY_BASE_URL

    def on_load(self):
        super().on_load()
