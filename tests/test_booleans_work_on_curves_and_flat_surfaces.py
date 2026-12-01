"""BooleanUnion, BooleanDifference and BooleanIntersection take closed
planar curves and flat surfaces as well as solids. Everything on one
plane is booleaned in that plane: curves come back as curves, and as soon
as a surface is among them the result is a surface."""

from __future__ import annotations

import pytest

from blackbyrd3d.commands import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


def _square(x, y, size=10.0, z=0.0):
    return g.make_polyline([(x, y, z), (x + size, y, z),
                            (x + size, y + size, z), (x, y + size, z)],
                           closed=True)


def _setup():
    scene = Scene()
    selection = SelectionManager(scene)
    proc = CommandProcessor(CommandContext(scene, selection, History(scene)))
    return scene, proc


def _run(proc, name, *groups):
    proc.run(name)
    for group in groups:
        for obj in group:
            proc.click_object(obj.id)
        proc.provide_text("")


def _area(objs):
    return sum(g.surface_area(o.shape if o.kind == "surface"
                              else g.planar_face(o.shape)) for o in objs)


def test_two_overlapping_curves_union_into_one_outline():
    scene, proc = _setup()
    a = scene.add(_square(0, 0), name="A")
    b = scene.add(_square(5, 5), name="B")
    _run(proc, "booleanunion", [a, b])
    objs = scene.all()
    assert len(objs) == 1
    assert objs[0].kind == "curve"
    assert objs[0].id == a.id
    assert _area(objs) == pytest.approx(175.0)


def test_a_circle_cuts_a_hole_in_a_flat_surface():
    scene, proc = _setup()
    plate = scene.add(g.planar_face(_square(0, 0)), name="Plate")
    hole = scene.add(g.make_circle((5, 5, 0), 2.0), name="Hole")
    _run(proc, "booleandifference", [plate], [hole])
    cut = scene.get(plate.id)
    assert cut.kind == "surface"
    assert g.surface_area(cut.shape) == pytest.approx(100 - 3.14159265 * 4,
                                                      rel=1e-4)
    assert scene.get(hole.id) is not None, "the cutter is kept by default"


def test_a_curve_cut_by_a_curve_stays_curves_holes_included():
    scene, proc = _setup()
    outer = scene.add(_square(0, 0), name="Outer")
    inner = scene.add(_square(3, 3, size=2), name="Inner")
    _run(proc, "booleandifference", [outer], [inner])
    curves = [o for o in scene.all() if o.id != inner.id]
    assert len(curves) == 2
    assert all(o.kind == "curve" for o in curves)
    assert scene.get(outer.id) is not None


def test_a_curve_and_a_surface_intersect_into_a_surface():
    scene, proc = _setup()
    a = scene.add(_square(0, 0), name="Curve")
    b = scene.add(g.planar_face(_square(5, 5)), name="Surface")
    _run(proc, "booleanintersection", [a, b])
    objs = scene.all()
    assert len(objs) == 1
    assert objs[0].kind == "surface"
    assert objs[0].id == b.id
    assert g.surface_area(objs[0].shape) == pytest.approx(25.0)


def test_curves_that_do_not_overlap_have_nothing_to_intersect():
    scene, proc = _setup()
    a = scene.add(_square(0, 0), name="A")
    b = scene.add(_square(20, 0), name="B")
    _run(proc, "booleanintersection", [a, b])
    assert {o.id for o in scene.all()} == {a.id, b.id}


def test_a_curve_off_the_plane_is_skipped():
    scene, proc = _setup()
    a = scene.add(_square(0, 0), name="A")
    b = scene.add(_square(5, 5), name="B")
    up = scene.add(_square(5, 5, z=3.0), name="Up")
    _run(proc, "booleanunion", [a, b, up])
    assert scene.get(up.id) is not None
    assert scene.get(b.id) is None
    assert _area([scene.get(a.id)]) == pytest.approx(175.0)


def test_flat_surfaces_on_two_planes_still_join_in_space():
    scene, proc = _setup()
    a = scene.add(g.planar_face(_square(0, 0)), name="Floor")
    wall = g.planar_face(g.make_polyline(
        [(0, 0, 0), (10, 0, 0), (10, 0, 10), (0, 0, 10)], closed=True))
    b = scene.add(wall, name="Wall")
    _run(proc, "booleanunion", [a, b])
    assert len(scene.all()) == 1
    assert g.surface_area(scene.all()[0].shape) == pytest.approx(200.0)


def test_a_curve_picked_with_solids_is_left_out():
    scene, proc = _setup()
    a = scene.add(g.make_box((0, 0, 0), 10, 10, 10), name="A")
    b = scene.add(g.make_box((5, 5, 5), 10, 10, 10), name="B")
    c = scene.add(_square(0, 0), name="C")
    _run(proc, "booleanunion", [a, b, c])
    assert scene.get(c.id) is not None
    assert scene.get(b.id) is None
    assert g.volume(scene.get(a.id).shape) == pytest.approx(1875.0)


def test_booleansplit_cuts_a_flat_surface_into_inside_and_outside():
    scene, proc = _setup()
    plate = scene.add(g.planar_face(_square(0, 0)), name="Plate")
    cutter = scene.add(_square(5, 5), name="Cutter")
    _run(proc, "booleansplit", [plate], [cutter])
    assert scene.get(plate.id) is None
    pieces = [o for o in scene.all() if o.id != cutter.id]
    assert sorted(round(g.surface_area(o.shape), 6) for o in pieces) == [
        25.0, 75.0]
    assert all(o.kind == "surface" for o in pieces)


def test_booleansplit_cuts_a_closed_curve_into_curves():
    scene, proc = _setup()
    outline = scene.add(_square(0, 0), name="Outline")
    cutter = scene.add(_square(5, 5), name="Cutter")
    _run(proc, "booleansplit", [outline], [cutter])
    pieces = [o for o in scene.all() if o.id != cutter.id]
    assert len(pieces) == 2
    assert all(o.kind == "curve" for o in pieces)
    assert _area(pieces) == pytest.approx(100.0)


def test_the_api_boolean_takes_curves_too(monkeypatch, tmp_path):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "autosave"))
    monkeypatch.setenv("BYRD3D_NO_RPC", "1")
    from blackbyrd3d.api import SerpApi
    from blackbyrd3d.app import MainWindow
    win = MainWindow()
    try:
        api = SerpApi(win)
        plate = win.scene.add(g.planar_face(_square(0, 0)), name="Plate")
        hole = win.scene.add(g.make_circle((5, 5, 0), 2.0), name="Hole")
        info = api.boolean("difference", [plate.id], [hole.id])
        assert info["id"] == plate.id
        cut = win.scene.get(plate.id)
        assert cut.kind == "surface"
        assert g.surface_area(cut.shape) == pytest.approx(
            100 - 3.14159265 * 4, rel=1e-4)
    finally:
        win.mark_saved()
        win.close()
