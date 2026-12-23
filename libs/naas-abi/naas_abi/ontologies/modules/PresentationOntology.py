# onto2py-source-sha256: 2063dad3eb2365ab57cc750ed7aca875bd994bdf157c8d3c730b753364446e03
from __future__ import annotations

import contextlib
import datetime
import os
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

from naas_abi.ontologies.modules.DocumentContentEntityOntology import (
    DocumentContentEntity,
)
from pydantic import BaseModel, Field, ValidationError
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD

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


class SlotContent(RDFEntity):
    """
    Slot Content
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/SlotContent"
    _name: ClassVar[str] = "Slot Content"
    _property_uris: ClassVar[dict] = {
        "alt_text": "http://ontology.naas.ai/presentation/alt",
        "cell": "http://ontology.naas.ai/presentation/cell",
        "child": "http://ontology.naas.ai/presentation/child",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "markdown": "http://ontology.naas.ai/presentation/markdown",
        "source": "http://ontology.naas.ai/presentation/src",
        "text": "http://ontology.naas.ai/presentation/text",
    }
    _object_properties: ClassVar[set[str]] = {"child"}

    # Data properties
    text: (
        Annotated[
            str,
            Field(
                description="What a reader sees of a slot content: its Markdown without markup or link targets."
            ),
        ]
        | None
    ) = None
    markdown: (
        Annotated[
            str,
            Field(
                description="A slot content as written: bold, italic, links and, in a text slot, bullets."
            ),
        ]
        | None
    ) = None
    cell: (
        Annotated[str, Field(description="The text of one cell of a table row.")] | None
    ) = None
    source: (
        Annotated[str, Field(description="Path of an image in the workspace drive.")]
        | None
    ) = None
    alt_text: (
        Annotated[
            str,
            Field(
                description="Text that replaces an image for a reader who cannot see it."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")

    # Object properties
    child: (
        Annotated[
            list[SlotContent | URIRef | str],
            Field(
                description="Relates a box of a tree slot (a person of an organization chart) to a box under it."
            ),
        ]
        | None
    ) = None


class Layout(RDFEntity):
    """
    Layout
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/Layout"
    _name: ClassVar[str] = "Layout"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "has_slot": "http://ontology.naas.ai/presentation/hasSlot",
        "has_tab_bar": "http://ontology.naas.ai/presentation/hasTabBar",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "layout_id": "http://ontology.naas.ai/presentation/layoutId",
        "layout_role": "http://ontology.naas.ai/presentation/layoutRole",
        "pptx_layout_name": "http://ontology.naas.ai/presentation/pptxLayoutName",
    }
    _object_properties: ClassVar[set[str]] = {"has_slot"}

    # Data properties
    layout_id: (
        Annotated[
            str, Field(description="Identifier of a layout, as deck.json names it.")
        ]
        | None
    ) = None
    layout_role: (
        Annotated[
            str,
            Field(
                description="The part a layout plays in a deck: cover, agenda, section, content or closing."
            ),
        ]
        | None
    ) = None
    pptx_layout_name: (
        Annotated[
            str,
            Field(
                description="Name of the slide layout of the PowerPoint master that renders this layout."
            ),
        ]
        | None
    ) = None
    has_tab_bar: (
        Annotated[
            bool,
            Field(
                description="Whether the master's tab bar, the deck's sections as tabs, tops the slides of the layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")

    # Object properties
    has_slot: (
        Annotated[
            list[Slot | URIRef | str],
            Field(
                description="Relates a layout to one of the slots it places on the slide."
            ),
        ]
        | None
    ) = None


class Theme(RDFEntity):
    """
    Theme
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/Theme"
    _name: ClassVar[str] = "Theme"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class Slot(RDFEntity):
    """
    Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/Slot"
    _name: ClassVar[str] = "Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class RenderMeasurement(RDFEntity):
    """
    Render Measurement
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/RenderMeasurement"
    _name: ClassVar[str] = "Render Measurement"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class Deck(DocumentContentEntity, RDFEntity):
    """
    Deck
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/Deck"
    _name: ClassVar[str] = "Deck"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "has_slide": "http://ontology.naas.ai/presentation/hasSlide",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "theme_id": "http://ontology.naas.ai/presentation/themeId",
        "uses_theme": "http://ontology.naas.ai/presentation/usesTheme",
    }
    _object_properties: ClassVar[set[str]] = {"has_slide", "uses_theme"}

    # Data properties
    theme_id: (
        Annotated[
            str,
            Field(
                description="Identifier of the theme a deck uses, as deck.json names it."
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

    # Object properties
    has_slide: (
        Annotated[
            list[Slide | URIRef | str],
            Field(description="Relates a deck to a slide that is one of its parts."),
        ]
        | None
    ) = None
    uses_theme: (
        Annotated[
            list[Theme | URIRef | str],
            Field(
                description="Relates a deck to the theme that prescribes its colours, fonts and type scale."
            ),
        ]
        | None
    ) = None


class Slide(DocumentContentEntity, RDFEntity):
    """
    Content, not the part of a file that carries it: a slide of a .pptx file is its bearer.
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/Slide"
    _name: ClassVar[str] = "Slide"
    _property_uris: ClassVar[dict] = {
        "arrangement": "http://ontology.naas.ai/presentation/arrangement",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "has_slot_content": "http://ontology.naas.ai/presentation/hasSlotContent",
        "is_slide_of": "http://ontology.naas.ai/presentation/isSlideOf",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "notes": "http://ontology.naas.ai/presentation/notes",
        "slide_id": "http://ontology.naas.ai/presentation/slideId",
        "uses_layout": "http://ontology.naas.ai/presentation/usesLayout",
    }
    _object_properties: ClassVar[set[str]] = {
        "has_slot_content",
        "is_slide_of",
        "uses_layout",
    }

    # Data properties
    slide_id: (
        Annotated[
            str,
            Field(
                description="Stable identifier of a slide in its deck: moving, editing or changing the layout of the slide keeps it."
            ),
        ]
        | None
    ) = None
    arrangement: (
        Annotated[
            str,
            Field(
                description="The preset of the layout that places a structured slot of the slide, as <slot>"
            ),
        ]
        | None
    ) = None
    notes: Annotated[str, Field(description="Speaker notes of a slide.")] | None = None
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

    # Object properties
    has_slot_content: (
        Annotated[
            list[SlotContent | URIRef | str],
            Field(
                description="Relates a slide to the content it puts in one slot of its layout. Each slot name is a sub-property (http://ontology.naas.ai/presentation/slot/<name>)."
            ),
        ]
        | None
    ) = None
    is_slide_of: (
        Annotated[
            list[Deck | URIRef | str],
            Field(description="Relates a slide to the deck it is part of."),
        ]
        | None
    ) = None
    uses_layout: (
        Annotated[
            list[Layout | URIRef | str],
            Field(
                description="Relates a slide to the layout that prescribes where its content goes."
            ),
        ]
        | None
    ) = None


class TitleSlot(Slot, RDFEntity):
    """
    Title Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/TitleSlot"
    _name: ClassVar[str] = "Title Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class SubtitleSlot(Slot, RDFEntity):
    """
    Subtitle Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/SubtitleSlot"
    _name: ClassVar[str] = "Subtitle Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class LeadSlot(Slot, RDFEntity):
    """
    Lead Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/LeadSlot"
    _name: ClassVar[str] = "Lead Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class HeadingSlot(Slot, RDFEntity):
    """
    Heading Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/HeadingSlot"
    _name: ClassVar[str] = "Heading Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class TextSlot(Slot, RDFEntity):
    """
    Text Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/TextSlot"
    _name: ClassVar[str] = "Text Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class BulletsSlot(Slot, RDFEntity):
    """
    Bullets Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/BulletsSlot"
    _name: ClassVar[str] = "Bullets Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class ImageSlot(Slot, RDFEntity):
    """
    Image Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/ImageSlot"
    _name: ClassVar[str] = "Image Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class FigureSlot(Slot, RDFEntity):
    """
    Figure Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/FigureSlot"
    _name: ClassVar[str] = "Figure Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class CaptionSlot(Slot, RDFEntity):
    """
    Caption Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/CaptionSlot"
    _name: ClassVar[str] = "Caption Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class ItemsSlot(Slot, RDFEntity):
    """
    Items Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/ItemsSlot"
    _name: ClassVar[str] = "Items Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class TreeSlot(Slot, RDFEntity):
    """
    Tree Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/TreeSlot"
    _name: ClassVar[str] = "Tree Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class ChoiceSlot(Slot, RDFEntity):
    """
    Choice Slot
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/ChoiceSlot"
    _name: ClassVar[str] = "Choice Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class TablePlaceholderSlot(Slot, RDFEntity):
    """
    Table Placeholder Slot
    """

    _class_uri: ClassVar[str] = (
        "http://ontology.naas.ai/presentation/TablePlaceholderSlot"
    )
    _name: ClassVar[str] = "Table Placeholder Slot"
    _property_uris: ClassVar[dict] = {
        "arrangement_id": "http://ontology.naas.ai/presentation/arrangementId",
        "box_height": "http://ontology.naas.ai/presentation/boxHeight",
        "box_width": "http://ontology.naas.ai/presentation/boxWidth",
        "box_x": "http://ontology.naas.ai/presentation/boxX",
        "box_y": "http://ontology.naas.ai/presentation/boxY",
        "capacity": "http://ontology.naas.ai/presentation/capacity",
        "choice_value": "http://ontology.naas.ai/presentation/choiceValue",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "field_name": "http://ontology.naas.ai/presentation/fieldName",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "max_items": "http://ontology.naas.ai/presentation/maxItems",
        "min_items": "http://ontology.naas.ai/presentation/minItems",
        "pptx_placeholder_idx": "http://ontology.naas.ai/presentation/pptxPlaceholderIdx",
        "pptx_placeholder_type": "http://ontology.naas.ai/presentation/pptxPlaceholderType",
        "reading_order": "http://ontology.naas.ai/presentation/readingOrder",
        "required": "http://ontology.naas.ai/presentation/required",
        "shown_in": "http://ontology.naas.ai/presentation/shownIn",
        "slot_name": "http://ontology.naas.ai/presentation/slotName",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    slot_name: (
        Annotated[
            str,
            Field(
                description="Name of a slot in its layout, the key of its value in deck.json."
            ),
        ]
        | None
    ) = None
    reading_order: (
        Annotated[
            int,
            Field(description="Rank of a slot in its layout's reading order, from 0."),
        ]
        | None
    ) = None
    required: (
        Annotated[
            bool,
            Field(description="Whether every slide on the layout must fill the slot."),
        ]
        | None
    ) = None
    min_items: (
        Annotated[int, Field(description="Fewest items a list slot takes.")] | None
    ) = None
    max_items: (
        Annotated[int, Field(description="Most items a list slot takes.")] | None
    ) = None
    shown_in: (
        Annotated[
            str,
            Field(
                description="Where a slot shows when not in its own box on its slide: tabs, the tab bar of the content slides."
            ),
        ]
        | None
    ) = None
    choice_value: (
        Annotated[
            str,
            Field(
                description="One of the values a choice slot takes; the first is the default."
            ),
        ]
        | None
    ) = None
    arrangement_id: (
        Annotated[
            str,
            Field(
                description="The id of a preset that places the items or boxes of a structured slot."
            ),
        ]
        | None
    ) = None
    field_name: (
        Annotated[
            str,
            Field(
                description="The name of a field of the items or boxes of a structured slot, a predicate of the deck graph."
            ),
        ]
        | None
    ) = None
    capacity: (
        Annotated[
            int,
            Field(
                description="Characters that fit in the slot, per item for a list slot, measured for a theme."
            ),
        ]
        | None
    ) = None
    box_x: (
        Annotated[
            int,
            Field(
                description="Left edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_y: (
        Annotated[
            int,
            Field(
                description="Top edge of the slot's box on the 1280x720 canvas, in CSS pixels."
            ),
        ]
        | None
    ) = None
    box_width: (
        Annotated[int, Field(description="Width of the slot's box, in CSS pixels.")]
        | None
    ) = None
    box_height: (
        Annotated[int, Field(description="Height of the slot's box, in CSS pixels.")]
        | None
    ) = None
    pptx_placeholder_type: (
        Annotated[
            str,
            Field(
                description="OOXML type of the placeholder that carries the slot in the PowerPoint layout (title, body, pic, ...)."
            ),
        ]
        | None
    ) = None
    pptx_placeholder_idx: (
        Annotated[
            int,
            Field(
                description="Index of the placeholder that carries the slot in the PowerPoint layout."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class BoxMeasurement(RenderMeasurement, RDFEntity):
    """
    Box Measurement
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/BoxMeasurement"
    _name: ClassVar[str] = "Box Measurement"
    _property_uris: ClassVar[dict] = {
        "clipped_px": "http://ontology.naas.ai/presentation/clippedPx",
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "floor_pt": "http://ontology.naas.ai/presentation/floorPt",
        "font_size_pt": "http://ontology.naas.ai/presentation/fontSizePt",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "overflow_px": "http://ontology.naas.ai/presentation/overflowPx",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    overflow_px: (
        Annotated[
            Any,
            Field(
                description="How far, in CSS px, the text of a box reaches past its top or its bottom edge, its scroll height against its client height included."
            ),
        ]
        | None
    ) = None
    clipped_px: (
        Annotated[
            Any,
            Field(
                description="How far, in CSS px, the text of a box reaches past one of its sides, where the box cuts it off, its scroll width against its client width included."
            ),
        ]
        | None
    ) = None
    font_size_pt: (
        Annotated[
            Any,
            Field(
                description="The smallest computed font size of the text a box holds, in points of the 1280x720 slide."
            ),
        ]
        | None
    ) = None
    floor_pt: (
        Annotated[
            Any,
            Field(
                description="The smallest font size the deck's theme allows in a slot, in points."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class AreaMeasurement(RenderMeasurement, RDFEntity):
    """
    Area Measurement
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/AreaMeasurement"
    _name: ClassVar[str] = "Area Measurement"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "outside_the_body_area_px": "http://ontology.naas.ai/presentation/outsidePx",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    outside_the_body_area_px: (
        Annotated[
            Any,
            Field(
                description="How far, in CSS px, the area of a slot reaches outside the body area of the slide: between the side margins, under the tab bar and above the footer row."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class OverlapMeasurement(RenderMeasurement, RDFEntity):
    """
    Overlap Measurement
    """

    _class_uri: ClassVar[str] = (
        "http://ontology.naas.ai/presentation/OverlapMeasurement"
    )
    _name: ClassVar[str] = "Overlap Measurement"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "overlap_px": "http://ontology.naas.ai/presentation/overlapPx",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    overlap_px: (
        Annotated[
            Any,
            Field(
                description="How deep, in CSS px, two areas of a slide overlap: the smaller side of their intersection."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class PictureMeasurement(RenderMeasurement, RDFEntity):
    """
    Picture Measurement
    """

    _class_uri: ClassVar[str] = (
        "http://ontology.naas.ai/presentation/PictureMeasurement"
    )
    _name: ClassVar[str] = "Picture Measurement"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "pixel_ratio": "http://ontology.naas.ai/presentation/pixelRatio",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    pixel_ratio: (
        Annotated[
            Any,
            Field(
                description="The pixels of a picture per CSS px it is shown at, along its more enlarged side."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


class FooterMeasurement(RenderMeasurement, RDFEntity):
    """
    Footer Measurement
    """

    _class_uri: ClassVar[str] = "http://ontology.naas.ai/presentation/FooterMeasurement"
    _name: ClassVar[str] = "Footer Measurement"
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "creator": "http://purl.org/dc/terms/creator",
        "footer_shown": "http://ontology.naas.ai/presentation/footerShown",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
    }
    _object_properties: ClassVar[set[str]] = set()

    # Data properties
    footer_shown: (
        Annotated[
            bool,
            Field(
                description="Whether the footer of the slide's layout is shown on the slide."
            ),
        ]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: Annotated[
        datetime.datetime | None,
        Field(description="Date of creation of the resource."),
    ] = datetime.datetime.now(datetime.UTC)
    creator: Annotated[
        Any | None,
        Field(description="An entity responsible for making the resource."),
    ] = os.environ.get("USER")


# Rebuild models to resolve forward references
SlotContent.model_rebuild()
Layout.model_rebuild()
Theme.model_rebuild()
Slot.model_rebuild()
RenderMeasurement.model_rebuild()
Deck.model_rebuild()
Slide.model_rebuild()
TitleSlot.model_rebuild()
SubtitleSlot.model_rebuild()
LeadSlot.model_rebuild()
HeadingSlot.model_rebuild()
TextSlot.model_rebuild()
BulletsSlot.model_rebuild()
ImageSlot.model_rebuild()
FigureSlot.model_rebuild()
CaptionSlot.model_rebuild()
ItemsSlot.model_rebuild()
TreeSlot.model_rebuild()
ChoiceSlot.model_rebuild()
TablePlaceholderSlot.model_rebuild()
BoxMeasurement.model_rebuild()
AreaMeasurement.model_rebuild()
OverlapMeasurement.model_rebuild()
PictureMeasurement.model_rebuild()
FooterMeasurement.model_rebuild()
