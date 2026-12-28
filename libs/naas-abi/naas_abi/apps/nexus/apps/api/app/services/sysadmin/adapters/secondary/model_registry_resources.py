"""The model registry, read-only: one item per canonical model id.

The registry is in memory and filled by modules at load time, per process, so
there is nothing to edit from here. Each item shows the models registered
under the id (provider, provider model id, kind, limits) and whether it is a
configured default. Ids are the canonical ids, percent-encoded (some contain
``/``, e.g. ``openai/gpt-4o``).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote, unquote

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    Action,
    InvalidResource,
    ResourceCapabilities,
    ResourceDetail,
    ResourceEntry,
    ResourceNotFound,
    ResourcePage,
    ResourceTooLarge,
    UnsupportedOperation,
    paginate,
    text_preview,
)
from naas_abi_core.models.Model import ModelType
from naas_abi_core.services.model_registry.routing import ModelRouting

SERVICE = "model_registry"
ACTIONS: tuple[Action, ...] = ("read", "download")


def _kind(model: Any) -> str:
    model_type = getattr(model, "model_type", None)
    return str(getattr(model_type, "value", model_type or "unknown"))


def _first(models: list[Any], field: str) -> Any:
    for model in models:
        value = getattr(model, field, None)
        if value not in (None, "", {}):
            return value
    return None


def _per_million(price: Any) -> str | None:
    """A per-token USD price (OpenRouter style, a string) as USD per million tokens."""
    try:
        value = float(price) * 1_000_000
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text or "0"


def _sentence(text: str, limit: int = 140) -> str:
    first = text.strip().split("\n")[0]
    cut = first.find(". ")
    if 0 < cut < limit:
        return first[: cut + 1]
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def _roles(canonical_id: str, routing: ModelRouting) -> tuple[list[str], list[str]]:
    """The kinds the model is the default of, and those it is only a backup of."""
    defaults = [k.value for k in ModelType if routing.default_id(k) == canonical_id]
    backups = [
        kind.value
        for kind in ModelType
        if kind.value not in defaults
        and any(choice.model == canonical_id for choice in routing.choices(kind))
    ]
    return defaults, backups


def _answers(
    canonical_id: str, model: Any, catalog: dict[str, list[Any]], routing: ModelRouting
) -> list[dict[str, str | None]]:
    kind = getattr(model, "model_type", None)
    if not isinstance(kind, ModelType):
        return []
    # The same embedding model set to another vector size never answers for it.
    size = getattr(model, "dimensions", None)
    serving = {
        cid: [
            str(m.provider)
            for m in models
            if m.model_type is kind and getattr(m, "dimensions", None) in (None, size)
        ]
        for cid, models in catalog.items()
    }
    return [
        {"model": choice.model, "provider": choice.provider}
        for choice in routing.answers(kind, canonical_id, serving)
    ]


class ModelRegistryResources:
    service = SERVICE
    # The registry is in memory: search filters it directly.
    capabilities = ResourceCapabilities(browse=True, search=True)

    def __init__(self, registry: Any) -> None:
        self._registry = registry

    # --- sync helpers, run in a worker thread ---------------------------------------

    def _catalog(self) -> dict[str, list[Any]]:
        catalog: dict[str, list[Any]] = {}
        for canonical_id, model in self._registry.list_registered_models():
            catalog.setdefault(str(canonical_id), []).append(model)
        return dict(sorted(catalog.items()))

    def _entry(self, canonical_id: str, models: list[Any], routing: ModelRouting) -> ResourceEntry:
        # Who serves the model, the provider asked first at the head.
        providers = routing.by_preference(canonical_id, sorted({str(m.provider) for m in models}))
        attributes = {
            "kind": ", ".join(sorted({_kind(m) for m in models})),
            "providers": ", ".join(providers),
        }
        defaults, backups = _roles(canonical_id, routing)
        if defaults:
            attributes["default"] = ", ".join(defaults)
        if backups:
            attributes["backup"] = ", ".join(backups)
        name = _first(models, "name")
        if name:
            attributes["display_name"] = str(name)
        context = max((getattr(m, "context_window", None) or 0 for m in models), default=0)
        if context:
            attributes["context_window"] = str(context)
        dimensions = _first(models, "dimensions")
        if dimensions:
            attributes["dimensions"] = str(dimensions)
        top = _first(models, "top_provider") or {}
        if isinstance(top, dict) and top.get("max_completion_tokens"):
            attributes["max_output_tokens"] = str(top["max_completion_tokens"])
        pricing = _first(models, "pricing") or {}
        if isinstance(pricing, dict):
            for key, attribute in (("prompt", "input_price"), ("completion", "output_price")):
                price = _per_million(pricing.get(key))
                if price:
                    attributes[attribute] = price
        description = _first(models, "description")
        if description:
            attributes["summary"] = _sentence(str(description))
        return ResourceEntry(
            quote(canonical_id, safe=""), canonical_id, "item", ACTIONS, attributes=attributes
        )

    @staticmethod
    def _models(catalog: dict[str, list[Any]], resource_id: str) -> tuple[str, list[Any]]:
        canonical_id = unquote(resource_id)
        models = catalog.get(canonical_id)
        if not models:
            raise ResourceNotFound(SERVICE, resource_id)
        return canonical_id, models

    def _list(
        self, parent: str, cursor: str | None, limit: int, query: str | None = None
    ) -> ResourcePage:
        if parent:
            if unquote(parent) in self._catalog():
                raise InvalidResource(SERVICE, f"{parent!r} is a model, not a folder")
            raise ResourceNotFound(SERVICE, parent)
        needle = (query or "").lower()
        # Read once per request: over NATS it is a call.
        routing = self._registry.routing()
        entries = [
            self._entry(cid, models, routing)
            for cid, models in self._catalog().items()
            if not needle
            or needle in cid.lower()
            or any(needle in str(getattr(m, "name", "") or "").lower() for m in models)
        ]
        return paginate("", entries, cursor, limit)

    def _stat(self, resource_id: str) -> ResourceEntry:
        canonical_id, models = self._models(self._catalog(), resource_id)
        return self._entry(canonical_id, models, self._registry.routing())

    def _sheet(self, resource_id: str) -> tuple[ResourceEntry, dict[str, Any]]:
        catalog = self._catalog()
        canonical_id, models = self._models(catalog, resource_id)
        routing = self._registry.routing()
        defaults, _ = _roles(canonical_id, routing)
        order = routing.by_preference(canonical_id, [str(m.provider) for m in models])
        models = sorted(models, key=lambda m: order.index(str(m.provider)))
        body = {
            "canonical_id": canonical_id,
            "default_for": defaults,
            # Who is asked for this model, first to last.
            "answers": _answers(canonical_id, models[0], catalog, routing),
            "models": [
                {
                    "provider": str(m.provider),
                    "model_id": m.model_id,
                    "kind": _kind(m),
                    "name": getattr(m, "name", None),
                    "owner": getattr(m, "owner", None),
                    "description": getattr(m, "description", None),
                    "context_window": getattr(m, "context_window", None),
                    "dimensions": getattr(m, "dimensions", None),
                    "pricing": getattr(m, "pricing", None),
                    "top_provider": getattr(m, "top_provider", None),
                    "architecture": getattr(m, "architecture", None),
                    "supported_parameters": getattr(m, "supported_parameters", None),
                }
                for m in models
            ],
        }
        return self._entry(canonical_id, models, routing), body

    def _document(self, resource_id: str) -> tuple[ResourceEntry, bytes]:
        entry, body = self._sheet(resource_id)
        return entry, json.dumps(body, indent=2, ensure_ascii=False, default=str).encode()

    def _read(self, resource_id: str) -> ResourceDetail:
        entry, body = self._sheet(resource_id)
        data = json.dumps(body, indent=2, ensure_ascii=False, default=str).encode()
        # The same sheet, as JSON values (dates and other objects as strings).
        view = {"type": "json", "value": json.loads(data)}
        return ResourceDetail(entry, text_preview(data), view=view)

    def _download(self, resource_id: str, max_bytes: int) -> bytes:
        _, data = self._document(resource_id)
        if len(data) > max_bytes:
            raise ResourceTooLarge(SERVICE, resource_id, len(data), max_bytes)
        return data

    # --- ServiceResources --------------------------------------------------------------

    async def list(
        self, parent: str = "", *, cursor: str | None = None, limit: int = 100, **options: Any
    ) -> ResourcePage:
        return await asyncio.to_thread(self._list, parent, cursor, limit, options.get("query"))

    async def stat(self, resource_id: str) -> ResourceEntry:
        return await asyncio.to_thread(self._stat, resource_id)

    async def read(self, resource_id: str, *, reveal: bool = False) -> ResourceDetail:
        return await asyncio.to_thread(self._read, resource_id)

    async def download(self, resource_id: str, *, max_bytes: int) -> bytes:
        return await asyncio.to_thread(self._download, resource_id, max_bytes)

    async def write(self, resource_id: str, content: bytes) -> ResourceEntry:
        raise UnsupportedOperation(SERVICE, "write: models are registered by modules at load")

    async def delete(self, resource_id: str) -> None:
        raise UnsupportedOperation(SERVICE, "delete: models are registered by modules at load")
