"""LibreOffice, the PPTX's renderer for the parity gate: the PPTX to a PDF, and the
PDF's pages and words.

``OfficeRendererPort`` is what the gate asks; ``LibreOfficeRenderer`` runs
``soffice --headless --convert-to pdf`` in a temporary profile of its own (concurrent
runs never share LibreOffice's lock), with none of the process's environment but what
it needs. The Nexus API hands the gate its own sealed converter instead
(``files/office_conversion.py``: limits, no macros, a session of its own). PyMuPDF
reads the PDF.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

SOFFICE_ENV = "SLIDES_SOFFICE"
CONVERSION_TIMEOUT = 180


class OfficeUnavailable(RuntimeError):
    """No LibreOffice to render the PPTX with."""


class ConversionFailed(RuntimeError):
    """LibreOffice ran and made no PDF."""


class OfficeRendererPort(ABC):
    @abstractmethod
    def to_pdf(self, pptx: bytes) -> bytes:
        """The PDF the office suite renders of ``pptx``."""


def soffice() -> str | None:
    configured = os.environ.get(SOFFICE_ENV, "").strip()
    if configured:
        return configured
    return shutil.which("soffice") or shutil.which("libreoffice")


class LibreOfficeRenderer(OfficeRendererPort):
    def __init__(
        self, binary: str | None = None, *, timeout: float = CONVERSION_TIMEOUT
    ):
        self.binary = binary or soffice()
        self.timeout = timeout

    def to_pdf(self, pptx: bytes) -> bytes:
        if not self.binary:
            raise OfficeUnavailable("LibreOffice (soffice) is not installed")
        with tempfile.TemporaryDirectory(prefix="slides-office-") as tmp:
            folder = Path(tmp)
            source = folder / "deck.pptx"
            source.write_bytes(pptx)
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(folder),
                "TMPDIR": str(folder),
                "LANG": "C.UTF-8",
                "SAL_USE_VCLPLUGIN": "svp",
            }
            result = subprocess.run(  # nosec B603 - fixed argv, no shell
                [
                    self.binary,
                    f"-env:UserInstallation={(folder / 'profile').as_uri()}",
                    "--headless",
                    "--norestore",
                    "--nolockcheck",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(folder),
                    str(source),
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
            out = folder / "deck.pdf"
            if result.returncode != 0 or not out.is_file() or not out.stat().st_size:
                detail = (result.stderr or result.stdout or "").strip()[-800:]
                raise ConversionFailed(
                    f"LibreOffice could not convert the PPTX: {detail}"
                )
            return out.read_bytes()


@dataclass(frozen=True)
class Word:
    """A word drawn on a slide: its text, its box in the CSS px of the 1280×720 slide,
    and its font size (px)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float


def _fitz():
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    return pymupdf


def pdf_pages(pdf: bytes, width: int = 1280) -> list[bytes]:
    """Each page as a PNG ``width`` pixels wide."""
    fitz = _fitz()
    pages = []
    with fitz.open(stream=pdf, filetype="pdf") as document:
        for page in document:
            zoom = width / page.rect.width
            pages.append(
                page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes(
                    "png"
                )
            )
    return pages


def pdf_words(pdf: bytes, width: int = 1280) -> list[list[Word]]:
    """Each page's words as drawn: text, box and size, in the px of a page ``width``
    wide, so that they compare with the HTML's."""
    fitz = _fitz()
    pages: list[list[Word]] = []
    with fitz.open(stream=pdf, filetype="pdf") as document:
        for page in document:
            zoom = width / page.rect.width
            words: list[Word] = []
            for block in page.get_text("rawdict")["blocks"]:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        groups: list[list[dict]] = [[]]
                        for char in span["chars"]:
                            if char["c"].isspace():
                                groups.append([])
                            else:
                                groups[-1].append(char)
                        words.extend(
                            Word(
                                "".join(c["c"] for c in group),
                                min(c["bbox"][0] for c in group) * zoom,
                                min(c["bbox"][1] for c in group) * zoom,
                                max(c["bbox"][2] for c in group) * zoom,
                                max(c["bbox"][3] for c in group) * zoom,
                                float(span["size"]) * zoom,
                            )
                            for group in groups
                            if group
                        )
            pages.append(words)
    return pages


def pdf_fonts(pdf: bytes) -> list[list[tuple[str, str]]]:
    """Each page's text by the face that draws it: (font, text) per span."""
    fitz = _fitz()
    pages = []
    with fitz.open(stream=pdf, filetype="pdf") as document:
        for page in document:
            pages.append(
                [
                    (str(span["font"]).split("+", 1)[-1], str(span["text"]))
                    for block in page.get_text("dict")["blocks"]
                    for line in block.get("lines", [])
                    for span in line["spans"]
                    if str(span["text"]).strip()
                ]
            )
    return pages


def pdf_page_count(pdf: bytes) -> int:
    fitz = _fitz()
    with fitz.open(stream=pdf, filetype="pdf") as document:
        return document.page_count


__all__ = [
    "ConversionFailed",
    "LibreOfficeRenderer",
    "OfficeRendererPort",
    "OfficeUnavailable",
    "Word",
    "pdf_fonts",
    "pdf_page_count",
    "pdf_pages",
    "pdf_words",
    "soffice",
]
