"""Which provider serves a model, and what is tried when it does not answer.

Read from the configuration only (``services.model_registry``): a deployment that
lists one model per kind and no ``provider_order`` never has a call go elsewhere.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from naas_abi_core.models.Model import ModelProviderLike, ModelType


@dataclass(frozen=True)
class ModelChoice:
    """A model, at one provider (None: the preferred one)."""

    model: str
    provider: str | None = None

    def __str__(self) -> str:
        return (
            f"{self.model!r} at {self.provider}" if self.provider else f"{self.model!r}"
        )


ChoiceLike = str | ModelChoice
# One model, or several in the order they are tried.
DefaultLike = ChoiceLike | Sequence[ChoiceLike] | None


def _choices(value: DefaultLike) -> tuple[ModelChoice, ...]:
    if value is None:
        return ()
    items = [value] if isinstance(value, (str, ModelChoice)) else value
    if not items:
        raise ValueError("A list of default models names one model at least.")
    return tuple(
        dict.fromkeys(
            ModelChoice(item.model, item.provider and str(item.provider))
            if isinstance(item, ModelChoice)
            else ModelChoice(str(item))
            for item in items
        )
    )


@dataclass(frozen=True)
class ModelRouting:
    # Per kind, the default model then its backups.
    defaults: Mapping[ModelType, tuple[ModelChoice, ...]] = field(default_factory=dict)
    # The providers a model several of them serve is asked of, in order.
    provider_order: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        defaults: Mapping[ModelType, DefaultLike],
        provider_order: Iterable[ModelProviderLike] = (),
    ) -> ModelRouting:
        routing = cls(
            {kind: _choices(value) for kind, value in defaults.items()},
            tuple(dict.fromkeys(str(provider) for provider in provider_order)),
        )
        embeddings = {choice.model for choice in routing.choices(ModelType.EMBEDDING)}
        if len(embeddings) > 1:
            raise ValueError(
                "default_embedding_model lists several models "
                f"({', '.join(sorted(embeddings))}). Vectors of two models cannot be "
                "compared: list one model at several providers."
            )
        return routing

    def choices(self, kind: ModelType) -> tuple[ModelChoice, ...]:
        return self.defaults.get(kind, ())

    def default_id(self, kind: ModelType) -> str | None:
        choices = self.choices(kind)
        return choices[0].model if choices else None

    def falls_back(self, kind: ModelType) -> bool:
        """Whether a call of this kind may be answered by another provider or model."""
        return bool(self.provider_order) or len(self.choices(kind)) > 1

    def preferred_providers(self, model: str) -> list[str]:
        """The providers asked for ``model``, first to last: those the defaults name
        with it, then ``provider_order``."""
        named = [
            choice.provider
            for choices in self.defaults.values()
            for choice in choices
            if choice.model == model and choice.provider
        ]
        return list(dict.fromkeys([*named, *self.provider_order]))

    def by_preference(self, model: str, providers: Iterable[str]) -> list[str]:
        """``providers`` (those that serve ``model``), the preferred ones first."""
        served = list(dict.fromkeys(providers))
        first = [p for p in self.preferred_providers(model) if p in served]
        return list(dict.fromkeys([*first, *served]))

    def answers(
        self, kind: ModelType, model: str, serving: Mapping[str, Iterable[str]]
    ) -> list[ModelChoice]:
        """Who is asked for ``model``, first to last, each with its provider.
        ``serving``: the providers registered for each model of this kind."""
        found = []
        for choice in [ModelChoice(model), *self.backups(kind, model)]:
            providers = self.by_preference(choice.model, serving.get(choice.model, ()))
            if choice.provider is None and providers:
                found.append(ModelChoice(choice.model, providers[0]))
            elif choice.provider in providers:
                found.append(choice)
        return list(dict.fromkeys(found))

    def backups(self, kind: ModelType, model: str) -> list[ModelChoice]:
        """What may answer instead of ``model``, in order: its other providers, then
        the defaults of its kind. An embedding model has only its other providers."""
        if not self.falls_back(kind):
            return []
        found = [ModelChoice(model, p) for p in self.preferred_providers(model)]
        listed = self.choices(kind)
        if len(listed) > 1:
            found += [
                choice
                for choice in listed
                if kind is not ModelType.EMBEDDING or choice.model == model
            ]
        return list(dict.fromkeys(found))
