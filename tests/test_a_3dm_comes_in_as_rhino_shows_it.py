"""A .3dm arrives as Rhino shows it (Petersbergkirche).

Three things went missing on the way in. Layers were made only as objects
named them, so empty ones were lost and the list came in the order objects
happened to sit in the file. The parallel import's helpers started Qt
offscreen, which on Windows has no fonts, so every letter of every text
became a filled box. And a fine plus-hatch Rhino draws without complaint was
refused as a mistake and dropped.
"""

import sys
from pathlib import Path

import pytest
import rhino3dm as r3

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import text
from blackbyrd3d.core.hatch import HatchShape
from blackbyrd3d.core.hatch_patterns import BUILTIN
from blackbyrd3d.core.layers import DEFAULT_LAYER_ID
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import rhino_parallel as rp
from blackbyrd3d.fileio.progress import Progress


def _layered_file(path: str) -> list[str]:
    """Layers whose order no object follows, one of them empty, and a
    Default of the file's own colour in the middle."""
    model = r3.File3dm()

    def layer(name, parent=None, colour=(0, 0, 0, 255)):
        made = r3.Layer()
        made.Name = name
        made.Color = colour
        if parent is not None:
            made.ParentLayerId = model.Layers[parent].Id
        return model.Layers.Add(made)

    ortho = layer("ORTHO", colour=(255, 0, 0, 255))
    layer("Default", colour=(255, 0, 255, 255))
    two_d = layer("2D")
    layer("Empty", two_d)
    lines = layer("Lines", two_d)
    roof = layer("Roof")
    for x, on in ((0, roof), (20, lines), (40, ortho)):
        attrs = r3.ObjectAttributes()
        attrs.LayerIndex = on
        model.Objects.AddSphere(r3.Sphere(r3.Point3d(x, 0, 0), 2.0), attrs)
    assert model.Write(path, 8)
    return [model.Layers[i].FullPath for i in range(len(model.Layers))]


def test_every_layer_comes_in_in_the_files_order(tmp_path):
    path = str(tmp_path / "layers.3dm")
    want = _layered_file(path)
    scene = Scene()
    fileio.import_file(scene, path, replace=True)
    got = [scene.layers.full_path(la.id) for la in scene.layers.all()]
    assert got == want


def test_the_drawings_default_takes_the_files_place_and_colour(tmp_path):
    path = str(tmp_path / "layers.3dm")
    _layered_file(path)
    scene = Scene()
    fileio.import_file(scene, path, replace=True)
    default = scene.layers.get(DEFAULT_LAYER_ID)
    assert scene.layers.all()[1].id == DEFAULT_LAYER_ID
    assert default.color == pytest.approx((1.0, 0.0, 1.0))


def test_importing_into_a_drawing_leaves_its_layers_where_they_were(
        tmp_path):
    path = str(tmp_path / "layers.3dm")
    _layered_file(path)
    scene = Scene()
    mine = scene.layers.create("Mine")
    scene.add(g.make_box((0, 0, 0), 1, 1, 1), name="box", layer_id=mine.id)
    before = [la.id for la in scene.layers.all()]
    fileio.import_file(scene, path)
    after = [la.id for la in scene.layers.all()]
    assert after[:len(before)] == before


def test_a_headless_helper_on_windows_starts_qt_where_there_are_fonts(
        monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert text.headless_platform() == "windows"
    monkeypatch.setattr(sys, "platform", "linux")
    assert text.headless_platform() == "offscreen"


def test_a_fine_hatch_from_a_file_is_drawn_rather_than_dropped():
    """Petersbergkirche's gravel: plus signs a quarter metre apart across
    fifty metres, an estimate of 97,231 segments."""
    (face,) = g.planar_regions([g.make_polyline(
        [(0, 0, 0), (55, 0, 0), (55, 55, 0), (0, 55, 0)], closed=True)])
    hatch = HatchShape(face, "plus", spacing=0.25, definition=BUILTIN["plus"])
    assert hatch is not None


def test_a_reader_that_stops_without_saying_it_is_done_raises():
    """Only the reader's own word ends an import: a pipe that simply
    closes after some batches is a reader that died part way."""
    with pytest.raises(RuntimeError, match="before it finished"):
        rp._assemble([("total", 4), ("batch", 2, 4, [])], Progress())


def test_a_pipe_windows_calls_broken_ends_the_messages():
    class Closed:
        def poll(self, _interval):
            raise BrokenPipeError(109, "The pipe has been ended")

    assert list(rp._messages(Closed())) == []


def test_text_is_set_in_the_font_its_letters_use_not_the_first_listed():
    from blackbyrd3d.fileio.rhino import rtf_font_family
    rich = (r"{\rtf1\deff0{\fonttbl{\f0 Arial;}{\f1 Segoe UI;}}"
            r"\f0 \fs23{\f1 +1394.47}}")
    assert rtf_font_family(rich) == "Segoe UI"
    assert rtf_font_family(r"{\rtf1\deff0{\fonttbl{\f0 Arial;}} DOK}") \
        == "Arial"
    assert rtf_font_family("") == ""


def test_a_detail_rhino_aimed_far_below_the_model_still_shows_it():
    """Rhino's top detail of Petersbergkirche targets 670 m with the
    model at 1340 m to 1424 m; a detail stands its viewer a fixed way
    back from the target, which left the model behind it."""
    import itertools

    import numpy as np

    from blackbyrd3d.core.layout import DetailView, Layout
    from blackbyrd3d.fileio import _aim_details_at_model
    from blackbyrd3d.ui.layout_view import LayoutView

    scene = Scene()
    scene.add(g.make_box((0, 0, 1340), 60, 50, 84), name="church")
    sheet = Layout(name="Page 1")
    det = DetailView(x=0, y=0, w=300, h=270, azimuth=-np.pi / 2,
                     elevation=np.radians(89.9), target=[30, 25, 670],
                     perspective=False, scale_denom=0.2)
    sheet.details.append(det)
    _aim_details_at_model(scene, [sheet])
    assert det.target[:2] == pytest.approx([30, 25])
    proj, view = LayoutView.detail_matrices(None, det, det.w, det.h)
    lo, hi = scene.bbox()
    corners = np.array([[*c, 1.0] for c in itertools.product(*zip(lo, hi))])
    clip = (proj @ view @ corners.T).T
    assert (abs(clip[:, 2] / clip[:, 3]) <= 1).all()


RHINO_TEXT = Path(__file__).parent / "data" / "rhino_model_text_v7.3dm"


def _imported_text(monkeypatch, overrides):
    from blackbyrd3d.core.text_object import TextShape
    from blackbyrd3d.fileio import rhino
    monkeypatch.setattr(rhino, "text_overrides", lambda path: overrides)
    scene = Scene()
    fileio.import_file(scene, str(RHINO_TEXT))
    return next(o.shape for o in scene.all() if isinstance(o.shape, TextShape))


def test_a_text_with_a_height_of_its_own_comes_in_at_that_height(
        monkeypatch):
    """Rhino's Properties set Petersbergkirche's levels to 0.12 m over a
    1 m style; rhino3dm reads and measures them at the style's 1 m."""
    model = r3.File3dm.Read(str(RHINO_TEXT))
    index = next(i for i, o in enumerate(model.Objects)
                 if isinstance(o.Geometry, r3.Text))
    own = {"text_height": 0.12, "font_family": "Segoe UI", "bold": False,
           "italic": False, "mask": False}
    text = _imported_text(monkeypatch, {index: own})
    assert text.height == pytest.approx(120.0)       # metres, read into mm
    # The font the letters name in the text itself wins, as in Rhino. This
    # file stores no rich text, rhino3dm writes it, and names a font on
    # Windows but none on Linux, so the font is whichever rhino3dm gave.
    from blackbyrd3d.fileio.rhino import rtf_font_family
    geo = model.Objects[index].Geometry
    geo.PlainText                    # rhino3dm writes RichText on this read
    named = rtf_font_family(str(geo.RichText or ""))
    assert text.font_family == (named or "Segoe UI")


def test_a_file_without_heights_of_its_own_has_no_overrides():
    from blackbyrd3d.fileio import rhino
    assert rhino._read_text_overrides(str(RHINO_TEXT)) == {}


def test_a_rhino_hatch_is_drawn_in_its_colour_not_in_ink():
    """Petersbergkirche's paving: a pale grey Grid that came out near black
    on a sheet, drawn in the drawing's ink as a section's hatch is."""
    from blackbyrd3d.fileio import _add_items
    (face,) = g.planar_regions([g.make_polyline(
        [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)], closed=True)])
    chain = ({"name": "PFLASTER", "path": "PFLASTER",
              "color": (0.87, 0.86, 0.86)},)
    scene = Scene()
    _add_items(scene, [
        ("by layer", HatchShape(face, "cross"), {"layer_chain": chain}),
        ("own", HatchShape(face, "cross"),
         {"layer_chain": chain, "color": (1.0, 0.0, 0.0)}),
    ], Progress(), hatches_in_colour=True)
    by_layer, own = scene.all()
    assert scene.hatch_look_of(by_layer)[0] == pytest.approx(
        (0.87, 0.86, 0.86))
    assert scene.hatch_look_of(own)[0] == pytest.approx((1.0, 0.0, 0.0))
