"""On a sheet a dimension's figures are filled as in the model, where they
are seen; traced as linework they clogged at any small size."""

from __future__ import annotations

import ezdxf
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.dimension import DimensionShape
from blackbyrd3d.core.layout import DetailView, Layout
from blackbyrd3d.core.level import LevelShape
from blackbyrd3d.core.text_object import TextShape
from blackbyrd3d.fileio.dxf import export_layout_dxf


@pytest.fixture(scope="module")
def _qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(_qapp):
    w = MainWindow()
    lay = Layout(name="Plan")
    lay.details.append(DetailView(x=10, y=10, w=200, h=150, scale_denom=.1,
                                  target=[5, 0, 0], show_label=False,
                                  display_mode="technical"))
    w.scene.layouts.append(lay)
    yield w
    w.mark_saved()
    w.close()


def _dim(z=0.0):
    return DimensionShape((0, 0, z), (10, 0, z), (5, 2, z), text_height=1,
                          arrow="tick", arrow_size=.5)


def _drawn(win, obj):
    det = win.scene.layouts[0].details[0]
    data = win.viewport.layout_view._detail_hlr(det)
    filled = [t for t in data["texts"] if t[0] == obj.id]
    lines = [p for i, _lt, polys in data["visible_by_obj"] if i == obj.id
             for p in polys]
    return filled, lines


def test_a_dimension_has_its_figures_filled_and_its_lines_drawn(win):
    obj = win.scene.add(_dim())
    filled, lines = _drawn(win, obj)
    assert len(filled) == 1 and len(filled[0][1]) > 0
    # two extension lines, the dimension line and two ticks, no outlines
    assert len(lines) == 5


def test_a_level_mark_too(win):
    obj = win.scene.add(LevelShape((3, 0, 0), up=(0, 1, 0), text_height=1))
    filled, _lines = _drawn(win, obj)
    assert len(filled) == 1


def test_figures_behind_a_solid_stay_hidden(win):
    obj = win.scene.add(_dim())
    win.scene.add(g.make_box((-5, -5, 1), 20, 20, 1))
    assert _drawn(win, obj) == ([], [])


def test_figures_a_plane_cuts_away_are_gone(win):
    from blackbyrd3d.core import clipping
    obj = win.scene.add(_dim(z=5))
    det = win.scene.layouts[0].details[0]
    plane = win.scene.add(g.planar_face(g.make_polyline(
        [(-9, -9, 1), (19, -9, 1), (19, 9, 1), (-9, 9, 1)], closed=True)))
    assert len(_drawn(win, obj)[0]) == 1
    win.scene.update(plane.id, clip_plane=clipping.drawn_in(det.id))
    assert _drawn(win, obj) == ([], [])


def test_the_dxf_keeps_figures_and_text(win, tmp_path):
    win.scene.add(_dim())
    lay = win.scene.layouts[0]

    def count(name):
        export_layout_dxf(win, lay, str(tmp_path / name))
        found = [e for e in ezdxf.readfile(tmp_path / name).modelspace()
                 if e.dxf.layer == "VISIBLE"]
        assert all(np.isfinite(p[:2]).all() for e in found
                   for p in e.get_points())
        return len(found)
    first = count("a.dxf")
    assert first > 5
    win.scene.add(TextShape("Text", 1.0))
    win.scene.notify()
    assert count("b.dxf") > first
