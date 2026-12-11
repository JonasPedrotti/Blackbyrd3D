"""A sheet saved as DXF holds what the print shows.

The paper's edge, the title block and each detail's scale go out with the
linework, and a detail's lines stop at its frame as they do on paper. A
shaded or perspective detail, which prints as a picture, goes out as one:
a PNG beside the DXF, placed as an IMAGE over the detail.
"""

from __future__ import annotations

import os

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DetailView, Layout
from blackbyrd3d.fileio.dxf import _clip_polyline, export_layout_dxf
from blackbyrd3d.ui.camera import STANDARD_VIEWS

ezdxf = pytest.importorskip("ezdxf")


# -- clipping a polyline to a frame --------------------------------------------

def test_a_line_inside_the_frame_is_kept_whole():
    assert _clip_polyline([(1, 1), (5, 5), (9, 1)], 0, 0, 10, 10) == \
        [[(1.0, 1.0), (5.0, 5.0), (9.0, 1.0)]]


def test_a_line_wholly_outside_is_left_out():
    assert _clip_polyline([(20, 20), (30, 30)], 0, 0, 10, 10) == []


def test_a_line_through_the_frame_stops_at_its_edges():
    (piece,) = _clip_polyline([(-5, 5), (15, 5)], 0, 0, 10, 10)
    assert piece == [(0.0, 5.0), (10.0, 5.0)]


def test_a_line_leaving_and_coming_back_is_two_pieces():
    pieces = _clip_polyline([(2, 5), (20, 5), (20, 8), (2, 8)], 0, 0, 10, 10)
    assert pieces == [[(2.0, 5.0), (10.0, 5.0)], [(10.0, 8.0), (2.0, 8.0)]]


# -- the sheet -----------------------------------------------------------------

@pytest.fixture
def sheet():
    """A front view of a 40 mm box at 1:1 in a frame only 30 mm wide, so
    the box runs past it on both sides."""
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((-20.0, -20.0, 0.0), 40.0, 40.0, 40.0))
    lay = Layout(name="Sheet1")
    az, el = STANDARD_VIEWS["front"]
    det = DetailView(x=50.0, y=60.0, w=30.0, h=80.0, azimuth=az,
                     elevation=el, target=[0.0, 0.0, 20.0], scale_denom=1.0,
                     display_mode="wireframe")
    lay.details.append(det)
    lay.title_block = {"fields": {"project": "Example", "title": "Stool"}}
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    try:
        yield w, lay, det
    finally:
        w.mark_saved()
        w.close()


def _export(w, lay, tmp_path):
    path = str(tmp_path / "sheet.dxf")
    written = export_layout_dxf(w, lay, path)
    return written, ezdxf.readfile(path).modelspace()


def test_the_lines_stop_at_the_details_frame(sheet, tmp_path):
    w, lay, det = sheet
    _written, msp = _export(w, lay, tmp_path)
    xs = [float(p[0]) for e in msp.query("LWPOLYLINE")
          if e.dxf.layer == "VISIBLE" for p in e.get_points()]
    assert xs, "the DXF drew nothing, so the test proves nothing"
    assert min(xs) == pytest.approx(det.x)
    assert max(xs) == pytest.approx(det.x + det.w)


def test_the_paper_edge_goes_out(sheet, tmp_path):
    w, lay, _det = sheet
    _written, msp = _export(w, lay, tmp_path)
    boxes = [[(round(p[0], 6), round(p[1], 6)) for p in e.get_points()]
             for e in msp.query("LWPOLYLINE") if e.dxf.layer == "SHEET"]
    assert [(0.0, 0.0), (lay.paper_w, 0.0), (lay.paper_w, lay.paper_h),
            (0.0, lay.paper_h)] in boxes


def test_the_scale_and_the_title_block_are_text(sheet, tmp_path):
    w, lay, _det = sheet
    _written, msp = _export(w, lay, tmp_path)
    texts = {e.dxf.text for e in msp.query("TEXT")}
    assert {"1:1", "Example", "Stool", "scale: 1:1"} <= texts


def test_a_detail_without_its_label_writes_no_scale(sheet, tmp_path):
    w, lay, det = sheet
    det.show_label = False
    lay.title_block = {}
    _written, msp = _export(w, lay, tmp_path)
    assert "1:1" not in {e.dxf.text for e in msp.query("TEXT")}


def test_a_shaded_detail_is_a_picture_beside_the_dxf(sheet, tmp_path,
                                                      monkeypatch):
    from PySide6.QtGui import QImage
    w, lay, det = sheet
    det.display_mode = "shaded"

    def picture(_detail, px_w, px_h):
        img = QImage(px_w, px_h, QImage.Format.Format_RGB32)
        img.fill(0xFFFFFF)
        return img
    monkeypatch.setattr(w.viewport, "render_detail_image", picture)
    written, msp = _export(w, lay, tmp_path)
    assert len(written) == 2 and written[1].endswith(".png")
    assert os.path.exists(written[1])
    (image,) = msp.query("IMAGE")
    assert tuple(image.dxf.insert)[:2] == pytest.approx((det.x, det.y))
    assert not [e for e in msp.query("LWPOLYLINE") if e.dxf.layer == "VISIBLE"]


def test_leaders_and_every_kind_of_dimension_go_out(sheet, tmp_path):
    from blackbyrd3d.core.layout import (AngularDim, Leader, LinearDim,
                                         RadialDim)
    w, lay, _det = sheet
    lay.leaders.append(Leader(points=[[200.0, 200.0], [220.0, 210.0]],
                              text="oak"))
    lay.dims.append(LinearDim(x1=200.0, y1=100.0, x2=250.0, y2=100.0,
                              measures_paper=True))
    lay.rdims.append(RadialDim(cx=300.0, cy=100.0, px=310.0, py=100.0,
                               diameter=True, measures_paper=True))
    lay.adims.append(AngularDim(vx=300.0, vy=200.0, x1=320.0, y1=200.0,
                                x2=300.0, y2=220.0))
    _written, msp = _export(w, lay, tmp_path)
    texts = {e.dxf.text for e in msp.query("TEXT")}
    assert "oak" in texts
    assert "90.0°" in texts
    assert any(t.startswith("Ø") for t in texts)
    assert any(t.startswith("50") for t in texts)
    # the leader's arrow: two short strokes from its tip
    at_tip = [e for e in msp.query("LINE")
              if tuple(e.dxf.start)[:2] == pytest.approx((200.0, 200.0))]
    assert len(at_tip) >= 3


def test_a_linear_dimensions_text_is_centred_on_it(sheet, tmp_path):
    from blackbyrd3d.core.layout import LinearDim
    w, lay, det = sheet
    det.show_label = False
    lay.title_block = {}
    lay.dims.append(LinearDim(x1=200.0, y1=100.0, x2=250.0, y2=100.0,
                              measures_paper=True))
    _written, msp = _export(w, lay, tmp_path)
    (text,) = msp.query("TEXT")
    assert tuple(text.dxf.align_point)[0] == pytest.approx(225.0)
