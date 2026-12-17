"""A layout in a file of its own (.byrdlayout), to use in other drawings:
the sheet with everything on it, and what it is drawn with."""

from __future__ import annotations

import json
import os

from ..core.layout import (Layout, layouts_from_json, layouts_to_json,
                           unique_layout_name)
from ..core.text import cap_height_ratio
from ..utils.units import TO_MM

EXT = ".byrdlayout"
FILTER = f"Blackbyrd3D layout (*{EXT})"
_FORMAT = "blackbyrd3d-layout"
_VERSION = 1


def save_layout(scene, layout, path: str) -> None:
    """Write `layout` to `path`. The layers its details leave out go by
    name, as their ids mean nothing in another drawing."""
    sheet = layouts_to_json([layout])[0]
    for detail in sheet["details"]:
        detail["hidden_layers"] = [
            scene.layers.full_path(la.id) for la in scene.layers.all()
            if la.id in detail["hidden_layers"]]
        detail["hidden_objects"] = []
    styles = {item.style for pool in (layout.notes, layout.dims,
                                      layout.leaders, layout.rdims)
              for item in pool}
    patterns = [scene.hatch_pattern(name)
                for name in sorted({str(h.pattern) for h in layout.hatches})]
    doc = {
        "format": _FORMAT, "version": _VERSION, "units": scene.units,
        "text_height_measures": scene.text_height_measures,
        "annot_styles": {name: dict(style) for name, style
                         in scene.annot_styles.items() if name in styles},
        "hatch_patterns": [p.to_dict() for p in patterns if p is not None],
        "sheet": sheet,
    }
    # written beside it first, so a failed write leaves the old file whole
    part = f"{path}.part"
    try:
        with open(part, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def load_layout(scene, path: str) -> Layout:
    """Add the layout in `path` to the drawing, under a name of its own, and
    return it. Raises ValueError, the drawing untouched, for a file that is
    no layout."""
    wrong = f"{os.path.basename(path)} is not a Blackbyrd3D layout."
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except ValueError as exc:
        raise ValueError(wrong) from exc
    if not isinstance(doc, dict) or doc.get("format") != _FORMAT:
        raise ValueError(wrong)
    if doc.get("version", 1) > _VERSION:
        raise ValueError(f"{os.path.basename(path)} was saved by a newer "
                         "Blackbyrd3D. Update to load it.")
    from ..core.hatch_patterns import HatchPattern, lookup
    try:
        read = layouts_from_json([doc["sheet"]])[0]
        patterns = [HatchPattern.from_dict(p)
                    for p in doc.get("hatch_patterns", [])]
        factor = TO_MM[doc["units"]] / TO_MM[scene.units]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError(wrong) from exc
    if factor != 1.0:
        read.convert_units(factor, rescaled=True)
    measures = doc.get("text_height_measures", "capitals")
    if measures != scene.text_height_measures:
        # the same lettering, its height measured the way this drawing does
        ratio = cap_height_ratio()
        grow = ratio if measures == "em" else 1 / ratio
        for item in (*(n for n in read.notes if not n.font_family),
                     *read.leaders):
            item.height *= grow
    # fresh ids, as the same file may be loaded twice
    layout = read.duplicate(unique_layout_name(scene.layouts, read.name))
    layout.group = None
    for detail in layout.details:
        found = [scene.layers.find_by_path(p) for p in detail.hidden_layers]
        detail.hidden_layers = [la.id for la in found if la is not None]
    for name, style in doc.get("annot_styles", {}).items():
        scene.annot_styles.setdefault(name, dict(style))
    for pattern in patterns:
        if lookup(scene.hatch_patterns, pattern.name) is None:
            scene.hatch_patterns[pattern.name] = pattern
    scene.layouts.append(layout)
    return layout
