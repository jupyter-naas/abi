from __future__ import annotations

import pytest
from naas_abi.apps.nexus.slides.export_port import (
    EXPORT_FORMATS,
    DeckExportPort,
    DeckRef,
    ExportUnavailable,
    deck_exporter,
    set_deck_exporter,
)


def test_without_an_export_service_an_export_says_so() -> None:
    with pytest.raises(ExportUnavailable, match="not available"):
        deck_exporter().export(DeckRef("ws-1", "q3"), "pptx")


def test_the_export_service_registers_itself() -> None:
    class Stored(DeckExportPort):
        def export(self, deck: DeckRef, format: str) -> str:  # type: ignore[override]
            return f"operations/slides/{deck.slug}/{deck.slug}.{format}"

    set_deck_exporter(Stored())
    try:
        assert deck_exporter().export(DeckRef("ws-1", "q3"), "pdf") == (
            "operations/slides/q3/q3.pdf"
        )
    finally:
        set_deck_exporter(None)
    assert EXPORT_FORMATS == ("html", "pptx", "pdf")
    with pytest.raises(ExportUnavailable):
        deck_exporter().export(DeckRef("ws-1", "q3"), "html")
