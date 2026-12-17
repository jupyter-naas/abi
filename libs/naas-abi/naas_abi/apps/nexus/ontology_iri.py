"""The platform's ontology namespace and the IRIs Nexus builds from it.

The platform has a domain (``nexus_config.tenant.domain``). Its ontology
namespace is ``https://ontology.<domain>/`` unless ``nexus_config.ontology_base_uri``
names one; with neither, it stays ``http://ontology.naas.ai/``. Every new IRI is
built here, joined to the namespace with exactly one ``/``:

- a graph: ``<namespace>graph/<graph-slug>``
- an ontology: ``<namespace><OntologyName>`` (PascalCase; ``Graph`` is reserved,
  because ``graph/`` is the graphs' prefix)

Existing IRIs (the system graphs, graphs already created, module ontologies)
keep theirs: nothing here moves one.
"""

from __future__ import annotations

import re
import unicodedata

DEFAULT_ONTOLOGY_NAMESPACE = "http://ontology.naas.ai/"
GRAPH_SEGMENT = "graph"
# Ontology names refused (compared case-insensitively): ``Graph`` is the graphs' prefix.
RESERVED_ONTOLOGY_NAMES = frozenset({"Graph"})

_DOMAIN_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN_PATTERN = re.compile(rf"^{_DOMAIN_LABEL}(?:\.{_DOMAIN_LABEL})*$")
_GRAPH_SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$")
_ONTOLOGY_NAME_PATTERN = re.compile(r"^[A-Z][A-Za-z0-9]*$")


class OntologyIriError(ValueError):
    """A value an ontology IRI cannot be built from."""


class InvalidDomainError(OntologyIriError):
    """The platform domain is not a host name (``example.org``)."""


class InvalidGraphSlugError(OntologyIriError):
    """A graph slug is not lowercase letters, digits, ``-`` and ``_``."""


class InvalidOntologyNameError(OntologyIriError):
    """An ontology name gives no PascalCase name starting with a letter."""


class ReservedOntologyNameError(InvalidOntologyNameError):
    """An ontology name is reserved (``Graph``)."""


def _ascii(value: str) -> str:
    return (
        unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    )


def normalize_domain(domain: str | None) -> str | None:
    """The domain as a lowercase host name, or None when it is empty.

    Raises ``InvalidDomainError`` for anything else (a URL, a path, spaces).
    """
    if domain is None:
        return None
    cleaned = domain.strip().lower().rstrip(".")
    if not cleaned:
        return None
    if not _DOMAIN_PATTERN.match(cleaned):
        raise InvalidDomainError(
            f"{domain!r} is not a domain: give a host name such as 'example.org'"
        )
    return cleaned


def _namespace(base: str) -> str:
    """``base`` ending with exactly one ``/`` (a ``#`` namespace is kept as is)."""
    cleaned = base.strip()
    if cleaned.endswith("#"):
        return cleaned
    return cleaned.rstrip("/") + "/"


def ontology_namespace(domain: str | None = None, base_uri: str | None = None) -> str:
    """The platform's ontology namespace.

    An explicit ``base_uri`` wins; else a domain gives ``https://ontology.<domain>/``;
    else the default ``http://ontology.naas.ai/``. Always ends with one ``/``.
    """
    if base_uri and base_uri.strip():
        return _namespace(base_uri)
    host = normalize_domain(domain)
    if host:
        return f"https://ontology.{host}/"
    return DEFAULT_ONTOLOGY_NAMESPACE


def join_iri(namespace: str, *segments: str) -> str:
    """``namespace`` followed by ``segments``, each joined with exactly one ``/``."""
    parts = []
    for segment in segments:
        cleaned = segment.strip().strip("/")
        if not cleaned:
            raise OntologyIriError(f"An IRI segment is empty: {segments!r}")
        parts.append(cleaned)
    return _namespace(namespace) + "/".join(parts)


def graph_namespace(namespace: str) -> str:
    """Where the graphs are: ``<namespace>graph/``."""
    return join_iri(namespace, GRAPH_SEGMENT) + "/"


def graph_slug(label: str) -> str:
    """A graph's slug from its label: ASCII, lowercase, words joined by ``-``.

    Empty when the label has no letter or digit.
    """
    cleaned = re.sub(r"[^\w\s-]", "", _ascii(label)).strip().lower()
    return re.sub(r"[-\s]+", "-", cleaned).strip("-_")


def graph_iri(namespace: str, slug: str) -> str:
    """A graph's IRI: ``<namespace>graph/<slug>``.

    Raises ``InvalidGraphSlugError`` when ``slug`` is not one (see ``graph_slug``).
    """
    if not _GRAPH_SLUG_PATTERN.match(slug):
        raise InvalidGraphSlugError(
            f"{slug!r} is not a graph slug: lowercase letters, digits, '-' and '_'"
        )
    return graph_namespace(namespace) + slug


def ontology_name(name: str) -> str:
    """The PascalCase form of an ontology's name (``my sales`` gives ``MySales``).

    Raises ``InvalidOntologyNameError`` when it does not start with a letter, and
    ``ReservedOntologyNameError`` for a reserved name (``Graph``).
    """
    words = re.split(r"[^A-Za-z0-9]+", _ascii(name))
    pascal = "".join(word[0].upper() + word[1:] for word in words if word)
    if not _ONTOLOGY_NAME_PATTERN.match(pascal):
        raise InvalidOntologyNameError(
            f"{name!r} gives no ontology name: it must start with a letter"
        )
    reserved = {reserved.casefold() for reserved in RESERVED_ONTOLOGY_NAMES}
    if pascal.casefold() in reserved:
        raise ReservedOntologyNameError(
            f"{pascal!r} is reserved: '{GRAPH_SEGMENT}/' is where the graphs are"
        )
    return pascal


def ontology_iri(namespace: str, name: str) -> str:
    """An ontology's IRI: ``<namespace><OntologyName>`` (see ``ontology_name``)."""
    return join_iri(namespace, ontology_name(name))
