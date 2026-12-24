"""``ShaclEnginePort`` on pyshacl (docs/adr/20261222_nexus_slides_deck_contract.md)."""

from __future__ import annotations

from naas_abi.apps.nexus.slides.port import ShaclEnginePort, ShaclResult
from rdflib import RDF, Graph, Namespace

SH = Namespace("http://www.w3.org/ns/shacl#")


class PyShaclEngine(ShaclEnginePort):
    def validate(
        self, data: Graph, shapes: Graph, ontology: Graph | None = None
    ) -> list[ShaclResult]:
        from pyshacl import validate  # imported on first use: it loads owlrl

        _conforms, report, text = validate(
            data,
            shacl_graph=shapes,
            ont_graph=ontology,
            inference="none",
            advanced=True,  # SPARQL targets (SHACL-AF)
            abort_on_first=False,
            allow_warnings=False,
            meta_shacl=False,
            do_owl_imports=False,
            js=False,
        )
        if not isinstance(report, Graph):  # the shapes themselves are wrong
            raise TypeError(f"SHACL validation failed to run: {text}")
        return [
            ShaclResult(
                focus=report.value(result, SH.focusNode),
                component=report.value(result, SH.sourceConstraintComponent),
                shape=report.value(result, SH.sourceShape),
                path=report.value(result, SH.resultPath),
                value=report.value(result, SH.value),
            )
            # Top-level results only: those of a nested shape (sh:node) are details.
            for validation in report.subjects(RDF.type, SH.ValidationReport)
            for result in report.objects(validation, SH.result)
        ]
