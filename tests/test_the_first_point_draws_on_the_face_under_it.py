"""The first point of a drawing command, picked over a flat face, lands on
that face, and the rest of the command draws on the face's plane."""

from __future__ import annotations

import json

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g


@pytest.fixture
def window(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({}))
    monkeypatch.setenv("BYRD3D_CONFIG", str(cfg))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "autosave"))
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.scene.add(g.make_box((0, 0, 0), 10, 10, 5))
    vp = w.ctx.viewport
    vp.resize(800, 600)
    vp.camera.set_standard_view("perspective")
    vp.zoom_extents()
    vp.grid_snap = False
    yield w
    w._saved_revision = w.scene.revision
    w.close()


def _click(window, at):
    vp = window.ctx.viewport
    x, y, _ = vp.camera.project(np.array([at], float), vp.width(),
                                vp.height())[0]
    pt = vp.world_point_at(float(x), float(y))
    window._on_point_picked(pt)
    return pt


def _newest(window, before):
    made = [o for o in window.scene.all() if o.id not in before]
    assert len(made) == 1
    return made[0]


def test_a_rectangle_begun_on_the_top_lies_on_it(window):
    before = {o.id for o in window.scene.all()}
    window.processor.run("rectangle")
    first = _click(window, (3.0, 3.0, 5.0))
    assert first == pytest.approx((3.0, 3.0, 5.0), abs=1e-6)
    assert window.ctx.cplane.name == "Face"
    _click(window, (8.0, 7.0, 5.0))
    lo, hi = _newest(window, before).bbox()
    assert lo == pytest.approx((3, 3, 5), abs=1e-6)
    assert hi == pytest.approx((8, 7, 5), abs=1e-6)


def test_a_circle_begun_on_a_side_stands_on_it(window):
    before = {o.id for o in window.scene.all()}
    window.processor.run("circle")
    _click(window, (5.0, 0.0, 2.5))
    normal = window.ctx.cplane.normal
    assert normal == pytest.approx((0, -1, 0), abs=1e-9)
    window._on_point_picked((7.0, 0.0, 2.5))
    lo, hi = _newest(window, before).bbox()
    assert hi[1] - lo[1] == pytest.approx(0, abs=1e-6)
    assert hi[2] - lo[2] == pytest.approx(4, abs=1e-3)


def test_the_plane_goes_back_when_the_command_ends(window):
    vp = window.ctx.viewport
    was = vp.cplane
    window.processor.run("line")
    _click(window, (2.0, 2.0, 5.0))
    assert vp.cplane is not was
    window.processor.cancel()
    assert vp.cplane is was


def test_a_base_point_after_a_selection_keeps_the_cplane(window):
    box = next(iter(window.scene.all()))
    window.selection.set([box.id])
    vp = window.ctx.viewport
    was = vp.cplane
    window.processor.run("move")
    assert not window.processor.first_drawn_point()
    _click(window, (2.0, 2.0, 5.0))
    assert vp.cplane is was
    window.processor.cancel()


@pytest.mark.parametrize("command", ["move vertical", "copy vertical"])
def test_a_base_point_for_held_points_keeps_the_cplane(window, command):
    line = window.scene.add(g.make_line((2, 0, 1), (8, 0, 4)))
    window.selection.toggle_subobject(line.id, "cv", 0)
    vp = window.ctx.viewport
    was = vp.cplane
    window.processor.run(command)
    assert not window.processor.first_drawn_point()
    _click(window, (2.0, 0.0, 1.0))
    assert vp.cplane is was
    window.processor.cancel()


def test_move_vertical_lifts_a_held_point_on_a_face(window):
    line = window.scene.add(g.make_line((2, 0, 1), (8, 0, 4)))
    window.selection.toggle_subobject(line.id, "cv", 0)
    window.processor.run("move vertical")
    _click(window, (2.0, 0.0, 1.0))
    window._on_point_picked((5.0, -3.0, 3.0))
    assert not window.processor.busy
    start = g.curve_endpoints(window.scene.get(line.id).shape)[0]
    assert start == pytest.approx((2, 0, 3), abs=1e-6), (
        "Vertical goes up the CPlane, not out of the face clicked on")


def test_a_point_off_the_box_stays_on_the_cplane(window):
    vp = window.ctx.viewport
    was = vp.cplane
    window.processor.run("line")
    first = _click(window, (-20.0, -20.0, 0.0))
    assert first[2] == pytest.approx(0, abs=1e-6)
    assert vp.cplane is was
    window.processor.cancel()


def test_a_corner_where_faces_meet_keeps_the_cplane(window):
    vp = window.ctx.viewport
    vp.snaps.types["end"] = True
    was = vp.cplane
    window.processor.run("line")
    first = _click(window, (10.0, 0.0, 5.0))
    assert first == pytest.approx((10.0, 0.0, 5.0), abs=1e-6)
    assert vp.cplane is was


def test_an_edge_where_faces_meet_keeps_the_cplane(window):
    vp = window.ctx.viewport
    vp.snaps.types["mid"] = True
    was = vp.cplane
    window.processor.run("line")
    first = _click(window, (5.0, 0.0, 5.0))
    assert first == pytest.approx((5.0, 0.0, 5.0), abs=1e-6)
    assert vp.cplane is was


def test_the_free_corner_of_a_surface_draws_on_it(window):
    window.scene.add(g.corner_surface(
        [(20, 0, 0), (30, 0, 8), (30, 10, 8), (20, 10, 0)]))
    vp = window.ctx.viewport
    vp.zoom_extents()
    vp.snaps.types["end"] = True
    window.processor.run("line")
    first = _click(window, (30.0, 0.0, 8.0))
    assert first == pytest.approx((30.0, 0.0, 8.0), abs=1e-6)
    assert window.ctx.cplane.name == "Face"
