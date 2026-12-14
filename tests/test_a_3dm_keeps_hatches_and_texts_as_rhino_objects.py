"""A drawing written to .3dm opens in Rhino with its hatches as hatches
and its texts as texts.

Asked for: plan.byrd exported to 3dm must arrive in Rhino with every type
as it was, texts as texts, hatches as hatches. Until now a text left as
the outlines of its letters and a solid hatch as a mesh, since rhino3dm
can make neither. They are written as the bytes openNURBS keeps them in
now: a hatch on Rhino's own pattern where it has one and on a pattern of
the file's table where not, a text on Rhino's Default style with its
height, font and justification as its own, the way Rhino keeps a text
set apart from its style.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
import rhino3dm as r3

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.hatch import HatchShape
from blackbyrd3d.core.hatch_patterns import BUILTIN, same_pattern
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import rhino
from blackbyrd3d.fileio.rhino_hatch import read_hatch_patterns


@pytest.fixture(autouse=True)
def qt_app():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])


def _face(size=10.0, hole=None):
    curves = [g.make_polyline([(0, 0, 0), (size, 0, 0), (size, size, 0),
                               (0, size, 0)], closed=True)]
    if hole:
        curves.append(g.make_circle((size / 2, size / 2, 0), hole))
    (face,) = g.planar_regions(curves)
    return face


def _written(tmp_path, scene, version=8):
    path = str(tmp_path / "out.3dm")
    rhino.export_3dm(scene, path, version=version)
    return path, r3.File3dm.Read(path)


def _of(model, kind):
    return [o for o in model.Objects if isinstance(o.Geometry, kind)]


def _back(path, kind):
    return [shape for _name, shape, _meta in rhino.import_3dm(path)
            if isinstance(shape, kind)]


# --- hatches ----------------------------------------------------------------

def test_a_solid_hatch_is_a_rhino_hatch_with_its_hole(tmp_path):
    scene = Scene()
    scene.add(HatchShape(_face(10.0, hole=2.0), "solid"))

    path, model = _written(tmp_path, scene)

    (hatch,) = _of(model, r3.Hatch)
    assert not _of(model, r3.Mesh)
    assert hatch.Geometry.PatternIndex == -1, "Rhino's own Solid"
    (face,) = r3.Brep.TryConvertBrep(hatch.Geometry).Faces
    assert len(face.Loops) == 2
    (back,) = _back(path, HatchShape)
    assert back.solid
    assert g.surface_area(back.region) == pytest.approx(100 - math.pi * 4, rel=1e-6)


@pytest.mark.parametrize("pattern, index", [("lines", -2), ("cross", -6),
                                            ("plus", -8), ("squares", -9),
                                            ("triangles", -7), ("dash", -5)])
def test_a_pattern_rhino_has_is_rhinos_own(tmp_path, pattern, index):
    scene = Scene()
    scene.add(HatchShape(_face(), pattern, angle=30.0, spacing=2.0))

    path, model = _written(tmp_path, scene)

    (hatch,) = _of(model, r3.Hatch)
    assert hatch.Geometry.PatternIndex == index
    assert math.degrees(hatch.Geometry.PatternRotation) == pytest.approx(30)
    assert read_hatch_patterns(path) == {}, "no table needed"
    (back,) = _back(path, HatchShape)
    # Lines and Cross come back as Rhino's Hatch1 and Grid, as from any
    # Rhino file: the same lines
    assert same_pattern(back.definition or BUILTIN[back.pattern],
                        BUILTIN[pattern])
    assert back.angle == pytest.approx(30.0)
    assert back.spacing == pytest.approx(2.0)


def test_a_pattern_rhino_lacks_goes_into_the_files_table(tmp_path):
    scene = Scene()
    scene.add(HatchShape(_face(), "brick", angle=0.0, spacing=3.0))
    scene.add(HatchShape(_face(), "dots", angle=0.0, spacing=1.0))
    scene.add(HatchShape(_face(), "brick", angle=45.0, spacing=1.0))

    path, model = _written(tmp_path, scene)

    table = read_hatch_patterns(path)
    assert [p.name for p in table.values()] == ["brick", "dots"]
    assert table[0].lines == BUILTIN["brick"].lines
    indexes = [o.Geometry.PatternIndex for o in _of(model, r3.Hatch)]
    assert indexes == [0, 1, 0]
    back = _back(path, HatchShape)
    assert [(h.pattern, round(h.spacing, 9)) for h in back] == \
        [("brick", 3.0), ("dots", 1.0), ("brick", 1.0)]


def test_a_hatch_is_filled_in_its_own_colour(tmp_path):
    scene = Scene()
    obj = scene.add(HatchShape(_face(), "solid"))
    obj.hatch_style = {"color": "#e0ffe0"}

    _path, model = _written(tmp_path, scene)

    (hatch,) = _of(model, r3.Hatch)
    assert hatch.Attributes.ColorSource == r3.ObjectColorSource.ColorFromObject
    assert tuple(hatch.Attributes.ObjectColor)[:3] == (224, 255, 224)


def test_a_hatch_off_the_world_plane_stays_on_its_plane(tmp_path):
    scene = Scene()
    turn = np.eye(4)
    turn[:3, :3] = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
    turn[:3, 3] = (5, 6, 7)
    scene.add(HatchShape(_face(), "lines", angle=0.0,
                         spacing=1.0).transformed(turn))

    path, _model = _written(tmp_path, scene)

    (back,) = _back(path, HatchShape)
    lo, hi = g.bbox(back.region)
    assert lo == pytest.approx((5, 6, 7), abs=1e-6)
    assert hi == pytest.approx((15, 6, 17), abs=1e-6)


def test_rhino_5_gets_a_line_hatch_as_its_curves(tmp_path):
    """Rhino 5 knows no system patterns, so a line hatch leaves as the
    lines it is drawn with, as before."""
    scene = Scene()
    scene.add(HatchShape(_face(10.0), "lines", angle=0.0, spacing=1.0))

    _path, model = _written(tmp_path, scene, version=5)

    assert not _of(model, r3.Hatch)
    assert len(_of(model, r3.Curve)) >= 10


# --- texts ------------------------------------------------------------------

def _text(*args, **kwargs):
    from blackbyrd3d.core.text_object import TextShape
    return TextShape(*args, **kwargs)


@pytest.mark.parametrize("words, look", [
    ("WD 46/68", dict(alignment="left", vertical="bottom")),
    ("Größe {a}\\b", dict(alignment="center", vertical="top")),
    ("zwei\nZeilen", dict(alignment="right", vertical="middle")),
    ("Erste Grundlinie", dict()),
])
def test_a_text_is_a_rhino_text(tmp_path, words, look):
    from blackbyrd3d.core.text_object import TextShape
    scene = Scene()
    turn = np.eye(4)
    turn[:2, :2] = [[0, -1], [1, 0]]
    turn[:3, 3] = (120.5, 77.25, 0)
    shape = _text(words, 7.5, "Arial", **look).transformed(turn)
    scene.add(shape)

    path, model = _written(tmp_path, scene)

    (text,) = _of(model, r3.Text)
    assert not _of(model, r3.Curve), "no letters drawn as curves"
    assert text.Geometry.PlainText.replace("\r\n", "\n") == words
    (back,) = _back(path, TextShape)
    assert back.text == words
    assert back.height == pytest.approx(7.5)
    assert back.font_family == "Arial"
    assert back.alignment == shape.alignment
    assert back.vertical == shape.vertical
    assert back.frame == pytest.approx(shape.frame, abs=1e-9)


def test_a_bold_text_with_a_background_keeps_both(tmp_path):
    from blackbyrd3d.core.text_object import TextShape
    scene = Scene()
    scene.add(_text("Titel", 5.0, "Arial", font_style="Bold")
              .with_background(True))

    path, model = _written(tmp_path, scene)

    (text,) = _of(model, r3.Text)
    assert "\\b" in text.Geometry.RichText
    (back,) = _back(path, TextShape)
    assert back.background
    assert "bold" in back.font_style.lower()


def test_texts_ride_on_rhinos_default_style(tmp_path):
    """Their height and font are their own, not a style each."""
    scene = Scene()
    scene.add(_text("a", 5.0, "Arial"))
    scene.add(_text("b", 9.0, "Calibri"))

    _path, model = _written(tmp_path, scene)

    ids = {str(t.Geometry.DimensionStyleId) for t in _of(model, r3.Text)}
    assert ids == {"25b90869-0022-4e04-b498-98b4175f65fd"}


def test_a_font_not_installed_here_keeps_its_bold_and_italic(_qapp):
    from blackbyrd3d.fileio.rhino import _font_style
    missing = "No Such Font Blackbyrd"
    assert _font_style(missing, True, False) == "Bold"
    assert _font_style(missing, True, True) == "Bold Italic"
    assert _font_style(missing, False, False) == ""
