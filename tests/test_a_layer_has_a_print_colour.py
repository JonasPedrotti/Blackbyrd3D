"""A layer prints in a colour of its own, black until it is given another,
whatever it shows in on screen; Properties sets it for the picked layers,
and a Rhino layer's print colour comes in with it and goes back out."""

from __future__ import annotations

import pytest
import rhino3dm as r3
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layers import PRINT_BLACK
from blackbyrd3d.core.scene import Scene


def test_a_layer_prints_in_black_until_told_otherwise():
    scene = Scene()
    walls = scene.layers.create("Walls", (0.9, 0.2, 0.1))
    assert scene.layers.get(walls.id).print_color == PRINT_BLACK
    obj = scene.add(g.make_box((0, 0, 0), 1, 1, 1), layer_id=walls.id)
    assert scene.print_color_of(obj) == PRINT_BLACK


def test_the_print_colour_survives_a_byrd(tmp_path):
    from blackbyrd3d.fileio import native
    scene = Scene()
    walls = scene.layers.create("Walls")
    scene.layers.set_print_color(walls.id, (0.0, 0.5, 1.0))
    path = str(tmp_path / "print.byrd")
    native.save_scene(scene, path)
    again = Scene()
    native.load_scene(again, path)
    assert again.layers.find_by_path("Walls").print_color == \
        pytest.approx((0.0, 0.5, 1.0))
    assert native.read_meta(path)["version"] == 11, \
        "a release that would drop it asks for one that keeps it"


def test_properties_sets_the_picked_layers_print_colour(monkeypatch):
    from tests.test_the_layer_page_edits_the_picked_layers import (
        _pick, _setup)
    from blackbyrd3d.ui import color_picker
    scene, _sel, history, props, panel, (walls, roof) = _setup(
        "Walls", "Roof")
    _pick(panel, walls.id, roof.id)
    assert props.layer_print_color.isVisibleTo(props)
    monkeypatch.setattr(color_picker, "get_color",
                        lambda *a, **k: QColor.fromRgbF(1.0, 0.0, 0.0))
    props.layer_print_color.click()
    QApplication.processEvents()
    for layer in (walls, roof):
        assert scene.layers.get(layer.id).print_color == \
            pytest.approx((1.0, 0.0, 0.0))
    history.undo()
    assert scene.layers.get(walls.id).print_color == PRINT_BLACK


def _rhino_file(path):
    model = r3.File3dm()
    layer = r3.Layer()
    layer.Name = "Plan"
    layer.Color = (200, 200, 200, 255)
    layer.PlotColor = (0, 127, 255, 255)
    index = model.Layers.Add(layer)
    attrs = r3.ObjectAttributes()
    attrs.LayerIndex = index
    model.Objects.AddSphere(r3.Sphere(r3.Point3d(0, 0, 0), 2.0), attrs)
    assert model.Write(path, 8)


def test_a_rhino_layers_print_colour_comes_in_and_goes_back_out(tmp_path):
    src = str(tmp_path / "plot.3dm")
    _rhino_file(src)
    scene = Scene()
    fileio.import_file(scene, src, replace=True)
    plan = scene.layers.find_by_path("Plan")
    assert plan.print_color == pytest.approx((0.0, 127 / 255, 1.0))
    out = str(tmp_path / "back.3dm")
    fileio.export_file(scene, out)
    model = r3.File3dm.Read(out)
    written = next(la for la in model.Layers if la.Name == "Plan")
    assert tuple(written.PlotColor[:3]) == (0, 127, 255)


def test_a_plot_draws_each_layer_in_its_print_colour():
    from blackbyrd3d.fileio.pdf import _PLOT_INK, _print_groups
    scene = Scene()
    blue = scene.layers.create("Blue")
    scene.layers.set_print_color(blue.id, (0.0, 0.0, 1.0))
    plain = scene.layers.create("Plain")
    a = scene.add(g.make_line((0, 0, 0), (1, 0, 0)), layer_id=blue.id)
    b = scene.add(g.make_line((0, 1, 0), (1, 1, 0)), layer_id=plain.id)

    class View:
        class vp:
            pass
    View.vp.scene = scene
    data = {"visible_by_obj": [(a.id, "Continuous", [["a"]]),
                               (b.id, "Continuous", [["b"]])]}
    groups = {color: polys for _w, _n, color, polys
              in _print_groups(View, data)}
    assert groups[(0.0, 0.0, 1.0)] == [["a"]]
    assert groups[_PLOT_INK] == [["b"]], "black plots as it always has"


def test_a_hidden_line_detail_shows_each_layer_in_its_print_colour():
    import numpy as np
    from blackbyrd3d.ui.layout_view import LINE_VISIBLE, hlr_visible_segments
    poly = np.array([[0.0, 0.0], [1.0, 0.0]])
    inks = {"red": (1.0, 0.0, 0.0, 1.0), "plain": LINE_VISIBLE}
    out = hlr_visible_segments(
        [("red", "Continuous", [poly]), ("plain", "Continuous", [poly])],
        lambda p: p, lambda oid: False, ink_of=inks.get)
    assert {ink for ink, _segs in out} == {(1.0, 0.0, 0.0, 1.0),
                                          LINE_VISIBLE}


def test_on_a_sheet_every_hatch_shows_its_layers_print_colour():
    from blackbyrd3d.core.hatch import HatchShape
    from blackbyrd3d.core.selection import SelectionManager
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    paving = scene.layers.create("Paving", (0.87, 0.86, 0.86))
    scene.layers.set_print_color(paving.id, (0.0, 0.5, 0.0))
    (face,) = g.planar_regions([g.make_polyline(
        [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)], closed=True)])
    hatch = scene.add(HatchShape(face, "cross"), layer_id=paving.id)
    scene.update(hatch.id, hatch_style={"color": "layer"})
    view = Viewport(scene, SelectionManager(scene))
    data = {"hatches": [(hatch.id,)]}
    lv = view.layout_view
    assert lv.hatch_looks(data)[0][0] == pytest.approx((0.87, 0.86, 0.86))
    assert lv.hatch_looks(data, printing=True)[0][0] == \
        pytest.approx((0.0, 0.5, 0.0))


def test_an_object_prints_as_rhino_says_it_does():
    """From its layer, itself, its display colour or the block placing it,
    for the colour; from its layer, itself or its block, for the width."""
    from blackbyrd3d.fileio.rhino import _plot_pen
    layer = {"color": (0.5, 0.5, 0.5), "print_color": (0.0, 0.0, 1.0),
             "print_width": 0.35}
    attrs = r3.ObjectAttributes()
    assert _plot_pen(attrs, layer, None, None) == ((0.0, 0.0, 1.0), 0.35)
    attrs.PlotColorSource = r3.ObjectPlotColorSource.PlotColorFromObject
    attrs.PlotColor = (255, 0, 0, 255)
    attrs.PlotWeightSource = r3.ObjectPlotWeightSource.PlotWeightFromObject
    attrs.PlotWeight = 0.5
    assert _plot_pen(attrs, layer, None, None) == ((1.0, 0.0, 0.0), 0.5)
    attrs.PlotColorSource = r3.ObjectPlotColorSource.PlotColorFromDisplay
    assert _plot_pen(attrs, layer, (0.0, 1.0, 0.0), None)[0] == \
        (0.0, 1.0, 0.0)
    attrs.PlotColorSource = r3.ObjectPlotColorSource.PlotColorFromParent
    attrs.PlotWeightSource = r3.ObjectPlotWeightSource.PlotWeightFromParent
    parent = {"print_color": (0.2, 0.2, 0.2), "print_width": 0.18}
    assert _plot_pen(attrs, layer, None, parent) == ((0.2, 0.2, 0.2), 0.18)
