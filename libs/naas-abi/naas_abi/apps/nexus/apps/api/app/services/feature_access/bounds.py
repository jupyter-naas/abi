"""What the policies above the one a page edits leave open of its models, search sources and
ontology files (#1913): a workspace's within its organization's "<O> access", another policy of
the workspace within "<W> access" too.

IAM refuses a sub-policy naming what its chain does not allow; these say it before: what is
closed above shows closed, with the name of the nearest policy that closes it. Each policy above
is read as IAM reads it: a model, a source or a file it does not name is closed below it (``*``
names every model; ``EVERY_FILE`` or ``EVERY_ONTOLOGY``, every ontology file). A document of an older version (no
allow-list yet: the access migration converts it) bounds nothing here. Pure: no IAM.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import ontologies_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import EVERY_MODEL
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    EVERY_ONTOLOGY,
    in_offer_form,
    offer_of,
)


@dataclass(frozen=True)
class Bound:
    """A policy above, by name: the models it lets a policy below name (None: every one),
    its search sources, and its ontology files (None: every one)."""

    name: str
    models: frozenset[str] | None
    search_sources: frozenset[str]
    ontologies: frozenset[str] | None


def bound_of(name: str, document: Any) -> Bound | None:
    """What ``document`` (a policy above, named ``name``) lets the one below name; None for a
    document that is no allow-list (it bounds nothing here)."""
    every_file = ontologies_offer.has_every_file(document)
    rest = ontologies_offer.with_every_file(document, False)
    if rest["statements"] and not in_offer_form(rest):
        return None
    offer = offer_of(document)
    models: frozenset[str] | None
    if EVERY_MODEL in offer.models:
        models = None
    else:
        models = offer.models | ({offer.default_model} if offer.default_model else frozenset())
    return Bound(
        name=name,
        models=models,
        search_sources=offer.search_sources,
        ontologies=None if every_file or EVERY_ONTOLOGY in offer.ontologies else offer.ontologies,
    )


def bounds_of(policies: Iterable[Any]) -> list[Bound]:
    """The bounds of ``policies`` (each with ``name`` and ``document``), nearest first."""
    found = (bound_of(str(policy.name), policy.document) for policy in policies)
    return [bound for bound in found if bound is not None]


def _closer(bounds: Sequence[Bound], closes: Callable[[Bound], bool]) -> str | None:
    return next((bound.name for bound in bounds if closes(bound)), None)


def model_closed_by(bounds: Sequence[Bound], model: str) -> str | None:
    """The nearest policy above that does not let ``model`` be named; None when all do."""
    return _closer(bounds, lambda b: b.models is not None and model not in b.models)


def every_model_closed_by(bounds: Sequence[Bound]) -> str | None:
    """The nearest policy above that names some models only: no policy below names every
    one (``*``)."""
    return _closer(bounds, lambda b: b.models is not None)


def models_ceiling(bounds: Sequence[Bound]) -> list[str] | None:
    """The models every policy above lets be named, A to Z; None when none names some only."""
    named = [b.models for b in bounds if b.models is not None]
    if not named:
        return None
    return sorted(frozenset.intersection(*named))


def source_closed_by(bounds: Sequence[Bound], source: str) -> str | None:
    """The nearest policy above that does not offer the search source ``source``."""
    return _closer(bounds, lambda b: source not in b.search_sources)


def every_ontology_closed_by(bounds: Sequence[Bound]) -> str | None:
    """The nearest policy above that names some ontology files only: no policy below
    offers every one (``EVERY_ONTOLOGY``, #2016)."""
    return _closer(bounds, lambda b: b.ontologies is not None)


def ontology_closed_by(
    bounds: Sequence[Bound], named: Callable[[frozenset[str]], bool]
) -> str | None:
    """The nearest policy above whose ontology files do not name a file (``named(refs)``:
    whether ``refs`` name it, by any of its refs)."""
    return _closer(bounds, lambda b: b.ontologies is not None and not named(b.ontologies))
