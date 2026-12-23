"""Write the files generated from the layout specs, or check they are up to date.

    python -m naas_abi.apps.nexus.slides.generate           # write
    python -m naas_abi.apps.nexus.slides.generate --check   # exit 1 when one is stale

- ``generated/deck.schema.json``: the JSON Schema of ``deck.json``;
- ``generated/structure_shapes.ttl``: the SHACL structure shapes;
- ``generated/render_shapes.ttl``: the SHACL render shapes (``render_check.py``);
- ``generated/layouts.ttl``: the layouts as individuals of the presentation ontology;
- ``export/base.pptx``: the PPTX master, its slide layouts and placeholders
  (``export/master.py``), on the default theme.

They carry the specs' own capacities. ``generate_test.py`` fails, in CI too, when a
committed file differs from what the specs give.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from naas_abi.apps.nexus.slides.capacities import resolve_capacities
from naas_abi.apps.nexus.slides.deck import deck_json_schema
from naas_abi.apps.nexus.slides.export.master import (
    BASE_PPTX,
    base_is_current,
    write_base,
)
from naas_abi.apps.nexus.slides.render_check import render_shapes
from naas_abi.apps.nexus.slides.shapes import layout_individuals, structure_shapes
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR, load_catalog

GENERATED_DIR = Path(__file__).resolve().parent / "generated"


def render_generated(layouts_dir: Path = LAYOUTS_DIR) -> dict[str, str]:
    """Each generated file's name and content."""
    catalog = load_catalog(layouts_dir)
    capacities = resolve_capacities(catalog)
    schema = deck_json_schema(catalog, capacities)
    return {
        "deck.schema.json": json.dumps(schema, indent=2, ensure_ascii=False) + "\n",
        "structure_shapes.ttl": structure_shapes(catalog, capacities),
        "render_shapes.ttl": render_shapes(),
        "layouts.ttl": layout_individuals(catalog, capacities),
    }


def stale_files(directory: Path = GENERATED_DIR) -> list[str]:
    """The generated files that differ from what the specs give."""
    return [
        name
        for name, content in render_generated().items()
        if not (directory / name).is_file()
        or (directory / name).read_text(encoding="utf-8") != content
    ]


def main(argv: Sequence[str] | None = None, directory: Path = GENERATED_DIR) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    stale = stale_files(directory)
    master_stale = not base_is_current()
    if "--check" in args:
        for name in stale:
            print(f"{directory / name} is stale")
        if master_stale:
            print(f"{BASE_PPTX} is stale")
        if not stale and not master_stale:
            print("The generated slides contract files are up to date")
        return 1 if stale or master_stale else 0
    directory.mkdir(exist_ok=True)
    for name, content in render_generated().items():
        if name in stale:
            (directory / name).write_text(content, encoding="utf-8")
            print(f"Wrote {directory / name}")
    if master_stale:
        write_base()
        print(f"Wrote {BASE_PPTX}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
