# onto2py-source-sha256: d7481e24477cf37bba45f18083af5f3f1134bd85dbd1dcfab34f2f7bd6d2ddf5
from __future__ import annotations

import contextlib
import datetime
import uuid
from collections.abc import Callable, Iterable
from typing import (
    Annotated,
    Any,
    ClassVar,
    Union,
    get_args,
    get_origin,
)

from pydantic import BaseModel, Field, ValidationError
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD

from naas_abi_core.services.event.ontologies.modules.EventOntology import (
    LogProcess,
)

BFO = Namespace("http://purl.obolibrary.org/obo/")
ABI = Namespace("http://ontology.naas.ai/abi/")
CCO = Namespace("https://www.commoncoreontologies.org/")


# Base class for all RDF entities
class RDFEntity(BaseModel):
    """Base class for all RDF entities with URI and namespace management"""

    _namespace: ClassVar[str] = "http://ontology.naas.ai/abi/"
    _uri: str = ""
    _object_properties: ClassVar[set[str]] = set()
    _query_executor: ClassVar[Callable[[str], Iterable[object]] | None] = None

    model_config = {"arbitrary_types_allowed": True, "extra": "forbid"}

    def __init__(self, **kwargs):
        uri = kwargs.pop("_uri", None)
        super().__init__(**kwargs)
        if uri is not None:
            self._uri = uri
        elif not self._uri:
            self._uri = f"{self._namespace}{uuid.uuid4()}"

    @classmethod
    def set_namespace(cls, namespace: str):
        """Set the namespace for generating URIs"""
        cls._namespace = namespace

    @classmethod
    def set_query_executor(
        cls, query_executor: Callable[[str], Iterable[object]] | None
    ):
        """Set the SPARQL query executor used by from_iri()."""
        cls._query_executor = query_executor

    @staticmethod
    def _extract_result_value(row: object, key: str) -> object | None:
        """Extract a SPARQL binding value from a ResultRow-like object."""
        if hasattr(row, key):
            return getattr(row, key)
        with contextlib.suppress(LookupError, TypeError):
            return row[key]  # type: ignore[index]

        labels = getattr(row, "labels", None)
        if labels and key in labels:
            with contextlib.suppress(LookupError, TypeError):
                return row[key]  # type: ignore[index]

        if isinstance(row, (list, tuple)):
            idx = 0 if key == "p" else 1
            if len(row) > idx:
                return row[idx]

        return None

    @staticmethod
    def _coerce_rdf_value(value: object, is_object_property: bool) -> object:
        """Convert RDFLib values to python values used by generated models."""
        if value is None:
            return None
        if is_object_property:
            return str(value)
        if isinstance(value, Literal):
            return value.toPython()
        return str(value)

    @staticmethod
    def _field_expects_list(field_annotation: object) -> bool:
        """Return True when a field annotation contains a list type."""
        origin = get_origin(field_annotation)
        if origin in (list, list):
            return True
        if origin is Annotated:
            args = get_args(field_annotation)
            if args:
                return RDFEntity._field_expects_list(args[0])
            return False
        if origin is Union:
            return any(
                RDFEntity._field_expects_list(arg)
                for arg in get_args(field_annotation)
                if arg is not type(None)
            )
        return False

    @staticmethod
    def _fallback_label_from_iri(iri: str) -> str:
        """Build a best-effort label from an IRI."""
        trimmed = iri.rstrip("/")
        if "#" in trimmed:
            return trimmed.split("#")[-1] or trimmed
        return trimmed.split("/")[-1] or trimmed

    @classmethod
    def from_iri(
        cls,
        iri: str,
        query_executor: Callable[[str], Iterable[object]] | None = None,
        graph_name: str | None = None,
    ):
        """Load a class instance from an IRI using SPARQL query results."""
        iri = str(iri).strip()
        if not iri:
            raise ValueError("iri must be a non-empty string")
        if "<" in iri or ">" in iri:
            raise ValueError("iri must not contain angle brackets")
        if graph_name is not None:
            graph_name = str(graph_name).strip()
            if not graph_name:
                graph_name = None
            elif "<" in graph_name or ">" in graph_name:
                raise ValueError("graph_name must not contain angle brackets")

        executor = query_executor or cls._query_executor
        if executor is None:
            raise ValueError(
                "No query executor configured. Pass query_executor to from_iri() "
                "or set it with set_query_executor()."
            )

        if graph_name:
            sparql_query = f"""
                SELECT ?p ?o
                WHERE {{
                    GRAPH <{graph_name}> {{
                        <{iri}> ?p ?o .
                        FILTER(?p != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>)
                    }}
                }}
            """
        else:
            sparql_query = f"""
                SELECT ?p ?o
                WHERE {{
                    <{iri}> ?p ?o .
                    FILTER(?p != <http://www.w3.org/1999/02/22-rdf-syntax-ns#type>)
                }}
            """

        results = executor(sparql_query)
        reverse_property_uris = {
            prop_uri: prop_name
            for prop_name, prop_uri in getattr(cls, "_property_uris", {}).items()
        }
        object_props: set[str] = getattr(cls, "_object_properties", set())
        model_fields = getattr(cls, "model_fields", {})
        values: dict[str, Any] = {}

        for row in results:  # type: ignore[assignment]
            predicate = cls._extract_result_value(row, "p")
            obj = cls._extract_result_value(row, "o")
            if predicate is None:
                continue
            prop_name = reverse_property_uris.get(str(predicate))
            if not prop_name:
                continue

            coerced = cls._coerce_rdf_value(
                obj,
                is_object_property=prop_name in object_props,
            )
            field_info = model_fields.get(prop_name)
            expects_list = False
            if field_info is not None:
                expects_list = cls._field_expects_list(field_info.annotation)

            if prop_name not in values:
                if expects_list:
                    values[prop_name] = [coerced]
                else:
                    values[prop_name] = coerced
            else:
                existing = values[prop_name]
                if isinstance(existing, list):
                    existing.append(coerced)
                elif expects_list:
                    values[prop_name] = [existing, coerced]
                else:
                    values[prop_name] = existing

        if "label" in model_fields and "label" not in values:
            values["label"] = cls._fallback_label_from_iri(iri)

        for field_name, field_info in model_fields.items():
            if field_name in values:
                continue
            if field_info.is_required():
                if cls._field_expects_list(field_info.annotation):
                    values[field_name] = []
                else:
                    values[field_name] = None

        try:
            return cls(_uri=iri, **values)
        except ValidationError:
            # Keep loading permissive for partially populated RDF resources.
            return cls.model_construct(
                _fields_set=set(values.keys()), _uri=iri, **values
            )

    def rdf(
        self, subject_uri: str | None = None, visited: set[str] | None = None
    ) -> Graph:
        """Generate RDF triples for this instance

        Args:
            subject_uri: Optional URI to use as subject (defaults to self._uri)
            visited: Set of URIs that have already been processed (for cycle detection)
        """
        # Initialize visited set if not provided
        if visited is None:
            visited = set()

        g = Graph()
        g.bind("cco", CCO)
        g.bind("bfo", BFO)
        g.bind("abi", ABI)
        g.bind("rdfs", RDFS)
        g.bind("rdf", RDF)
        g.bind("owl", OWL)
        g.bind("xsd", XSD)

        # Use stored URI or provided subject_uri
        if subject_uri is None:
            subject_uri = self._uri
        subject = URIRef(subject_uri)

        # Check if we've already processed this entity (cycle detection)
        if subject_uri in visited:
            # Already processed, just return empty graph to avoid infinite recursion
            # The relationship triple will be added by the caller
            return g

        # Mark this entity as visited before processing
        visited.add(subject_uri)

        # Add class type
        if hasattr(self, "_class_uri"):
            g.add((subject, RDF.type, URIRef(self._class_uri)))

        # Add owl:NamedIndividual type
        g.add((subject, RDF.type, OWL.NamedIndividual))

        # Add label if it exists
        if hasattr(self, "label"):
            g.add((subject, RDFS.label, Literal(self.label)))

        object_props: set[str] = getattr(self, "_object_properties", set())

        # Add properties
        if hasattr(self, "_property_uris"):
            for prop_name, prop_uri in self._property_uris.items():
                is_object_prop = prop_name in object_props
                prop_value = getattr(self, prop_name, None)
                if prop_value is not None:
                    if isinstance(prop_value, list):
                        for item in prop_value:
                            if hasattr(item, "rdf") and hasattr(item, "_uri"):
                                # Check if this entity was already visited to prevent cycles
                                if item._uri not in visited:
                                    # Add triples from related object
                                    g += item.rdf(visited=visited)
                                # Always add the triple, even if already visited
                                g.add((subject, URIRef(prop_uri), URIRef(item._uri)))
                            elif is_object_prop and isinstance(item, (str, URIRef)):
                                g.add((subject, URIRef(prop_uri), URIRef(str(item))))
                            else:
                                g.add((subject, URIRef(prop_uri), Literal(item)))
                    elif hasattr(prop_value, "rdf") and hasattr(prop_value, "_uri"):
                        # Check if this entity was already visited to prevent cycles
                        if prop_value._uri not in visited:
                            # Add triples from related object
                            g += prop_value.rdf(visited=visited)
                        # Always add the triple, even if already visited
                        g.add((subject, URIRef(prop_uri), URIRef(prop_value._uri)))
                    elif is_object_prop and isinstance(prop_value, (str, URIRef)):
                        g.add((subject, URIRef(prop_uri), URIRef(str(prop_value))))
                    else:
                        g.add((subject, URIRef(prop_uri), Literal(prop_value)))

        return g


class SignIn(LogProcess, RDFEntity):
    """
    SignIn
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/identity/SignIn"
    _name: ClassVar[str] = "SignIn"
    _property_uris: ClassVar[dict] = {
        "actor_container": "http://ontology.naas.ai/abi/actorContainer",
        "actor_id": "http://ontology.naas.ai/abi/actorId",
        "actor_user_id": "http://ontology.naas.ai/abi/actorUserId",
        "actor_workspace_id": "http://ontology.naas.ai/abi/actorWorkspaceId",
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "method": "http://ontology.naas.ai/abi/identity/method",
        "outcome": "http://ontology.naas.ai/abi/identity/outcome",
        "provider": "http://ontology.naas.ai/abi/identity/provider",
        "reason": "http://ontology.naas.ai/abi/identity/reason",
        "span_id": "http://ontology.naas.ai/abi/spanId",
        "subject": "http://ontology.naas.ai/abi/identity/subject",
        "trace_id": "http://ontology.naas.ai/abi/traceId",
        "triggered_via": "http://ontology.naas.ai/abi/triggeredVia",
        "user_id": "http://ontology.naas.ai/abi/identity/userId",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    provider: (
        Annotated[
            str,
            Field(
                description="The name of the configured identity provider the person signed in through."
            ),
        ]
        | None
    ) = None
    subject: (
        Annotated[
            str,
            Field(
                description="The provider's id of the person (the token's sub claim), when the sign-in got as far as a verified token."
            ),
        ]
        | None
    ) = None
    user_id: (
        Annotated[
            str,
            Field(
                description="The IAM principal id of the user the sign-in resolved or refused, or who signed out, when known."
            ),
        ]
        | None
    ) = None
    method: (
        Annotated[
            str,
            Field(
                description="How the sign-in came: code (an interactive sign-in, a relying party's authorization code exchanged), or refresh (a session refresh refused because its user is suspended or deleted); for a sign-out, session (the person ended their session). A record copied from an earlier release keeps the method it named (oidc, email_otp...)."
            ),
        ]
        | None
    ) = None
    outcome: (
        Annotated[
            str,
            Field(
                description="signed_in, failed (see reason), or the status that refused the user (suspended, deleted)."
            ),
        ]
        | None
    ) = None
    reason: (
        Annotated[
            str,
            Field(
                description="For a failed sign-in, its code: the provider's OAuth error (invalid_grant...), the token check that refused it, the kind of failure, or the relying party's own refusal (expired_request, browser_mismatch, email_in_use...). Never the error's message."
            ),
        ]
        | None
    ) = None
    created_at: (
        Annotated[
            datetime.datetime,
            Field(
                description="ISO 8601 timestamp at which the event occurred. Populated by EventService.publish() if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_user_id: (
        Annotated[
            str,
            Field(
                description="Identifier of the user account the event happened for. Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_container: (
        Annotated[
            str,
            Field(
                description="Name of the container the event happened in (abi:..., e.g. a Nexus workspace's). Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_workspace_id: (
        Annotated[
            str,
            Field(
                description="Identifier of the workspace the event happened in, on events recorded before container paths. No longer populated: see actor container."
            ),
        ]
        | None
    ) = None
    triggered_via: (
        Annotated[
            str,
            Field(
                description="Channel that triggered the event, e.g. api, configuration, system. Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_id: (
        Annotated[
            str,
            Field(
                description="IAM principal id of whom the event happened for: the call's user, else the service account that made the call. The same identifier as the activity log's actor. Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    trace_id: (
        Annotated[
            str,
            Field(
                description="W3C trace id (32 hex digits) of the work the event happened in: the key shared by its spans, its events and its activity log row. Populated by EventService.publish() from the call's trace if not set by the caller."
            ),
        ]
        | None
    ) = None
    span_id: (
        Annotated[
            str,
            Field(
                description="W3C span id (16 hex digits) of the span current when the event was published, in the trace of trace id. Populated by EventService.publish() if not set by the caller."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: (
        Annotated[
            datetime.datetime, Field(description="Date of creation of the resource.")
        ]
        | None
    ) = None
    creator: (
        Annotated[
            Any, Field(description="An entity responsible for making the resource.")
        ]
        | None
    ) = None


class SignOut(LogProcess, RDFEntity):
    """
    SignOut
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/abi/identity/SignOut"
    _name: ClassVar[str] = "SignOut"
    _property_uris: ClassVar[dict] = {
        "actor_container": "http://ontology.naas.ai/abi/actorContainer",
        "actor_id": "http://ontology.naas.ai/abi/actorId",
        "actor_user_id": "http://ontology.naas.ai/abi/actorUserId",
        "actor_workspace_id": "http://ontology.naas.ai/abi/actorWorkspaceId",
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "method": "http://ontology.naas.ai/abi/identity/method",
        "provider": "http://ontology.naas.ai/abi/identity/provider",
        "span_id": "http://ontology.naas.ai/abi/spanId",
        "trace_id": "http://ontology.naas.ai/abi/traceId",
        "triggered_via": "http://ontology.naas.ai/abi/triggeredVia",
        "user_id": "http://ontology.naas.ai/abi/identity/userId",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    provider: (
        Annotated[
            str,
            Field(
                description="The name of the configured identity provider the person signed in through."
            ),
        ]
        | None
    ) = None
    user_id: (
        Annotated[
            str,
            Field(
                description="The IAM principal id of the user the sign-in resolved or refused, or who signed out, when known."
            ),
        ]
        | None
    ) = None
    method: (
        Annotated[
            str,
            Field(
                description="How the sign-in came: code (an interactive sign-in, a relying party's authorization code exchanged), or refresh (a session refresh refused because its user is suspended or deleted); for a sign-out, session (the person ended their session). A record copied from an earlier release keeps the method it named (oidc, email_otp...)."
            ),
        ]
        | None
    ) = None
    created_at: (
        Annotated[
            datetime.datetime,
            Field(
                description="ISO 8601 timestamp at which the event occurred. Populated by EventService.publish() if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_user_id: (
        Annotated[
            str,
            Field(
                description="Identifier of the user account the event happened for. Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_container: (
        Annotated[
            str,
            Field(
                description="Name of the container the event happened in (abi:..., e.g. a Nexus workspace's). Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_workspace_id: (
        Annotated[
            str,
            Field(
                description="Identifier of the workspace the event happened in, on events recorded before container paths. No longer populated: see actor container."
            ),
        ]
        | None
    ) = None
    triggered_via: (
        Annotated[
            str,
            Field(
                description="Channel that triggered the event, e.g. api, configuration, system. Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    actor_id: (
        Annotated[
            str,
            Field(
                description="IAM principal id of whom the event happened for: the call's user, else the service account that made the call. The same identifier as the activity log's actor. Populated by EventService.publish() from the request context if not set by the caller."
            ),
        ]
        | None
    ) = None
    trace_id: (
        Annotated[
            str,
            Field(
                description="W3C trace id (32 hex digits) of the work the event happened in: the key shared by its spans, its events and its activity log row. Populated by EventService.publish() from the call's trace if not set by the caller."
            ),
        ]
        | None
    ) = None
    span_id: (
        Annotated[
            str,
            Field(
                description="W3C span id (16 hex digits) of the span current when the event was published, in the trace of trace id. Populated by EventService.publish() if not set by the caller."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: (
        Annotated[
            datetime.datetime, Field(description="Date of creation of the resource.")
        ]
        | None
    ) = None
    creator: (
        Annotated[
            Any, Field(description="An entity responsible for making the resource.")
        ]
        | None
    ) = None


# Rebuild models to resolve forward references
SignIn.model_rebuild()
SignOut.model_rebuild()
