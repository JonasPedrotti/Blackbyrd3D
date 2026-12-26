"""Pulling a polysurface up with the gumball makes one closed solid, without
walls inside where its faces meet. A single surface leaves its far end held,
so the next pull goes on from there."""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport


@pytest.fixture
def pane():
    QApplication.instance() or QApplication([])
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(800, 600)
    vp.grid_snap = False
    vp.camera.target = np.array([5.0, 0.0, 0.0])
    vp.camera.distance = 60.0
    return vp


def _pull(vp, height):
    from PySide6.QtCore import Qt
    anchor, _axes = vp.gumball.anchor_and_axes()
    px, py = vp.camera.project(np.asarray([anchor], float),
                               vp.width(), vp.height())[0][:2]
    assert vp.gumball.begin_drag(("ext", 2), float(px), float(py),
                                 Qt.KeyboardModifier.NoModifier)
    vp.gumball.apply_scalar(height)
    vp.gumball.end_drag()


def _sheet(profile, depth=10.0):
    """A polysurface: a profile in XZ swept along Y."""
    return g.extrude(g.make_polyline([(x, 0.0, z) for x, z in profile]),
                     (0, 1, 0), depth)


def _solids(shape):
    return occ.map_shapes(shape, occ.SOLID).Extent()


def _assert_one_solid(shape, volume, faces):
    assert g.shape_kind(shape) == "solid" and g.is_valid(shape)
    assert _solids(shape) == 1
    assert len(g.faces_of(shape)) == faces
    assert g.volume(shape) == pytest.approx(volume, rel=1e-6)


ROOF = [(0, 0), (5, 3), (10, 0)]
STEP = [(0, 0), (5, 0), (5, 4), (10, 4)]


@pytest.mark.parametrize("height", [1.0, 8.0, -8.0])
def test_a_roof_becomes_one_solid(height):
    solid = g.extrude(_sheet(ROOF), (0, 0, 1), height)
    _assert_one_solid(solid, 100.0 * abs(height), 10)


@pytest.mark.parametrize("height", [6.0, 20.0, -6.0])
def test_a_step_with_a_standing_face_becomes_one_solid(height):
    """The standing face sweeps nothing of its own."""
    solid = g.extrude(_sheet(STEP), (0, 0, 1), height)
    assert g.is_valid(solid) and _solids(solid) == 1
    assert g.volume(solid) == pytest.approx(100.0 * abs(height), rel=1e-6)
    inside = [f for f in g.faces_of(solid)
              if abs(g.centroid(f)[0] - 5.0) < 1e-6
              and abs(g.face_normal(f)[0]) > 0.9]
    assert len(inside) == 2                  # the step below and above


@pytest.mark.parametrize("height", [100.0, 600.0, 3000.0, -300.0])
def test_two_vaults_beside_each_other_become_one_solid(height):
    """Vaults of different width meet at a standing face. Uniting them fails
    where the curves run into the walls at a tangent."""
    def arch(r, y0, y1):
        arc = g.make_arc_3pt((-r, y0, 0.0), (0.0, y0, r), (r, y0, 0.0))
        return g.extrude(arc, (0, 1, 0), y1 - y0)
    big, small = arch(540.0, 0.0, 300.0), arch(465.0, 300.0, 600.0)
    ring = g.planar_face(g.join_curves([
        g.make_arc_3pt((-540.0, 300.0, 0.0), (0.0, 300.0, 540.0),
                       (540.0, 300.0, 0.0)),
        g.make_line((540.0, 300.0, 0.0), (465.0, 300.0, 0.0)),
        g.make_arc_3pt((465.0, 300.0, 0.0), (0.0, 300.0, 465.0),
                       (-465.0, 300.0, 0.0)),
        g.make_line((-465.0, 300.0, 0.0), (-540.0, 300.0, 0.0))]))
    vault = g.join_surfaces([big, small, ring])
    assert len(g.joined_pieces(vault)) == 1
    solid = g.extrude(vault, (0, 0, 1), height)
    assert g.is_valid(solid) and _solids(solid) == 1
    assert g.volume(solid) == pytest.approx(
        (1080.0 + 930.0) * 300.0 * abs(height), rel=1e-4)


@pytest.mark.parametrize("height", [8.0, -8.0])
def test_the_gumball_makes_one_solid_and_holds_its_far_end(pane, height):
    obj = pane.scene.add(_sheet(ROOF))
    heights = sorted(g.centroid(f)[2] for f in g.faces_of(obj.shape))
    pane.selection.set([obj.id])
    _pull(pane, height)
    _assert_one_solid(pane.scene.get(obj.id).shape, 800.0, 10)
    assert pane.selection.ids == []
    assert sorted(_held_heights(pane)) == pytest.approx(
        [h + height for h in heights])


def test_a_polysurface_with_a_step_holds_only_its_tops(pane):
    obj = pane.scene.add(_sheet(STEP))
    pane.selection.set([obj.id])
    _pull(pane, 4.0)                    # as far as the step is high
    assert sorted(_held_heights(pane)) == pytest.approx([4.0, 8.0])


def _held_heights(pane):
    out = []
    for oid, kind, i in pane.selection.subobjects:
        assert kind == "face"
        out.append(g.centroid(g.faces_of(pane.scene.get(oid).shape)[i])[2])
    return out


def test_a_single_surface_leaves_its_top_held(pane):
    obj = pane.scene.add(g.planar_face(g.make_rectangle((0, 0, 0),
                                                        (10, 6, 0))))
    pane.selection.set([obj.id])
    _pull(pane, 5.0)
    assert pane.selection.ids == []
    assert _held_heights(pane) == [pytest.approx(5.0)]


def test_every_single_surface_held_leaves_its_top_held(pane):
    ids = [pane.scene.add(g.planar_face(g.make_rectangle(
        (x, 0, 0), (x + 5, 6, 0)))).id for x in (0, 10)]
    pane.selection.set(ids)
    _pull(pane, 5.0)
    assert [o for o, _k, _i in pane.selection.subobjects] == ids
    assert _held_heights(pane) == [pytest.approx(5.0)] * 2


def test_a_curved_surface_leaves_its_top_held(pane):
    arc = g.make_arc_3pt((0, 0, 0), (5, 0, 2), (10, 0, 0))
    obj = pane.scene.add(g.extrude(arc, (0, 1, 0), 6.0))
    was = g.centroid(obj.shape)[2]
    pane.selection.set([obj.id])
    _pull(pane, 5.0)
    assert _held_heights(pane) == [pytest.approx(was + 5.0)]


def test_a_flat_face_picked_on_a_polysurface_stays_held(pane, monkeypatch):
    monkeypatch.setattr("blackbyrd3d.ui.gumball._ctrl_down", lambda: True)
    obj = pane.scene.add(_sheet(STEP))
    top = next(i for i, f in enumerate(g.faces_of(obj.shape))
               if g.centroid(f)[2] == pytest.approx(4.0))
    pane.selection.set([])
    pane.selection.set_subobjects([(obj.id, "face", top)])
    _pull(pane, 5.0)
    # five out of the face, whichever way it looks
    (height,) = _held_heights(pane)
    assert abs(height - 4.0) == pytest.approx(5.0)


def _standing_nurbs():
    """A standing flat face kept as NURBS, the way Rhino hands it over."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    face = g.planar_face(g.make_polyline(
        [(0, 0, 0), (9, 2, 0), (9, 2, 4), (0, 0, 4)], closed=True))
    return g.faces_of(BRepBuilderAPI_NurbsConvert(face, True).Shape())[0]


def _tube_wall():
    return next(f for f in g.faces_of(g.make_cylinder((0, 0, 0), 5, 20))
                if g.flat_normal(f) is None)


def test_a_flat_nurbs_face_is_not_swept_within_itself():
    face = _standing_nurbs()
    assert g.sweep_adds_nothing(face, (0, 0, 1))
    with pytest.raises(g.GeometryError):
        g.extrude(face, (0, 0, 1), 5.0)
    assert g.volume(g.extrude(face, (0, 1, 0), 5.0)) == pytest.approx(180.0)


def test_a_line_is_not_swept_along_itself():
    with pytest.raises(g.GeometryError):
        g.extrude(g.make_line((0, 0, 0), (0, 0, 5)), (0, 0, 1), 5.0)


def test_no_distance_is_refused():
    face = g.planar_face(g.make_rectangle((0, 0, 0), (10, 6, 0)))
    with pytest.raises(g.GeometryError):
        g.extrude(face, (0, 0, 1), 0.0)


@pytest.mark.parametrize("way", [(1, 0, 0), (0, 0, 1), (1, 0, 1)])
def test_a_tube_wall_makes_no_solid_that_runs_through_itself(way):
    with pytest.raises(g.GeometryError):
        g.extrude(_tube_wall(), way, 3.0)


def test_a_standing_surface_is_left_alone_by_the_gumball(pane):
    flat = pane.scene.add(g.planar_face(g.make_rectangle((0, 0, 0),
                                                         (10, 6, 0))))
    wall = pane.scene.add(_standing_nurbs())
    pane.selection.set([flat.id, wall.id])
    _pull(pane, 5.0)
    assert pane.scene.get(wall.id).shape.IsSame(wall.shape)
    assert pane.scene.get(flat.id).kind == "solid"
    assert [o for o, _k, _i in pane.selection.subobjects] == [flat.id]


def test_a_refused_pull_says_why_and_leaves_the_surface(pane, monkeypatch):
    said = []
    monkeypatch.setattr(pane.gumball, "_echo", said.append)
    half = g.make_arc_3pt((0, 0, 0), (9, 0, 5), (0, 0, 10))
    obj = pane.scene.add(g.extrude(half, (0, 1, 0), 6.0))
    pane.selection.set([obj.id])
    _pull(pane, 5.0)
    assert pane.scene.get(obj.id).shape.IsSame(obj.shape)
    assert pane.selection.ids == [obj.id]
    assert said and "curves back on itself" in said[0]


def test_the_command_leaves_out_what_lies_along_the_direction(pane):
    from blackbyrd3d.commands.base import CommandContext, CommandProcessor
    from blackbyrd3d.core.history import History
    scene = pane.scene
    proc = CommandProcessor(CommandContext(scene, pane.selection,
                                           History(scene)))
    flat = scene.add(g.planar_face(g.make_rectangle((0, 0, 0), (10, 6, 0))))
    wall = scene.add(_standing_nurbs())
    pane.selection.set([flat.id, wall.id])
    proc.run("extrude")
    proc.provide_text("5", prefer_number=True)
    made = [o for o in scene.all() if o.id not in (flat.id, wall.id)]
    assert [o.kind for o in made] == ["solid"]
    assert g.volume(made[0].shape) == pytest.approx(300.0)


def _pulled_step(pane, height):
    ids = [pane.scene.add(f).id for f in g.faces_of(_sheet(STEP))]
    pane.selection.set(ids)
    _pull(pane, height)
    return pane.scene.all()


def test_a_standing_surface_the_solids_close_in_on_goes(pane):
    objs = _pulled_step(pane, 10.0)
    assert [o.kind for o in objs] == ["solid", "solid"]
    assert len(pane.selection.subobjects) == 2


def test_a_standing_surface_still_open_to_one_side_stays(pane):
    kinds = [o.kind for o in _pulled_step(pane, 1.0)]
    assert sorted(kinds) == ["solid", "solid", "surface"]


def test_a_wall_beside_a_thin_floor_stays(pane):
    wall = pane.scene.add(g.planar_face(g.make_polyline(
        [(0, 0, 0), (9, 0, 0), (9, 0, 8), (0, 0, 8)], closed=True)))
    floor = pane.scene.add(g.planar_face(g.make_rectangle((0, 0, 0),
                                                          (9, 6, 0))))
    pane.selection.set([wall.id, floor.id])
    _pull(pane, 2.0)
    assert pane.scene.get(wall.id) is not None
    assert pane.scene.get(floor.id).kind == "solid"


def _box(x, size=10.0):
    return g.make_box((x, 0, 0), size, size, size)


def test_a_union_that_lost_a_piece_is_not_taken(monkeypatch):
    monkeypatch.setattr(g, "boolean_union", lambda a, b, reach=0.0: g.make_box(
        (0, 0, 0), 1, 1, 1))
    joined = g.union_all([_box(0.0), _box(10.0)])
    assert g.volume(joined) == pytest.approx(2000.0)
    assert g.is_valid(joined) and _solids(joined) == 1
    # sharing more than a wall: refused rather than given back wrong
    with pytest.raises(g.GeometryError):
        g.union_all([_box(0.0), _box(5.0)])


def test_a_union_leaves_its_operands_as_they_were():
    a, b = _box(0.0), _box(5.0)
    g.union_all([a, b])
    assert g.volume(a) == pytest.approx(1000.0)
    assert g.volume(g.union_all([a, b])) == pytest.approx(1500.0)


@pytest.mark.parametrize("height", [1.0, 5.0, 10.0, 60.0, -10.0])
def test_vaults_pulled_one_by_one_unite(height):
    parts = []
    for r, y0, y1 in ((10.0, 0.0, 8.0), (8.0, 8.0, 20.0)):
        arc = g.make_arc_3pt((-r, y0, 0), (0, y0, r), (r, y0, 0))
        parts.append(g.extrude(g.extrude(arc, (0, 1, 0), y1 - y0),
                               (0, 0, 1), height))
    whole = g.union_all(parts)
    assert g.is_valid(whole)
    assert g.volume(whole) == pytest.approx(sum(map(g.volume, parts)),
                                            rel=1e-4)


def _upper(shape, level):
    """What a window round the end above `level` holds."""
    def above(subs):
        return [i for i, s in enumerate(subs) if g.bbox(s)[0][2] > level]
    return (above(g.faces_of(shape)), above(g.edges_of(shape)),
            [i for i, p in enumerate(g.vertex_points(shape)) if p[2] > level])


def _vaults(height):
    parts = []
    for r, y0, y1 in ((540.0, 0.0, 300.0), (465.0, 300.0, 600.0)):
        arc = g.make_arc_3pt((-r, y0, 0), (0, y0, r), (r, y0, 0))
        parts.append(g.extrude(g.extrude(arc, (0, 1, 0), y1 - y0),
                               (0, 0, 1), height))
    return g.merge_coplanar_faces(g.union_all(parts))


@pytest.mark.parametrize("level", [700.0, 1800.0, 2600.0, 9000.0])
def test_setpt_levels_a_vaulted_end_with_a_step(level):
    shape = _vaults(2000.0)
    faces, edges, corners = _upper(shape, 1900.0)
    flat = g.set_part_points(shape, faces, edges, (0.0, 0.0, level),
                             vertices=corners)
    under = sum(np.pi / 2 * r * r * 300.0 for r in (540.0, 465.0))
    assert g.is_valid(flat) and _solids(flat) == 1
    assert g.volume(flat) == pytest.approx(
        (1080.0 + 930.0) * 300.0 * level - under, rel=1e-4)
    tops = [f for f in g.faces_of(flat)
            if g.centroid(f)[2] == pytest.approx(level, abs=1e-3)]
    assert len(tops) == 1


def test_setpt_levels_steps_between_flat_tops():
    shape = g.extrude(_sheet(STEP), (0, 0, 1), 20.0)
    faces, edges, corners = _upper(shape, 19.0)
    for held in ((faces, edges, corners), (faces, [], [])):
        flat = g.set_part_points(shape, held[0], held[1], (0.0, 0.0, 30.0),
                                 vertices=held[2])
        assert g.is_valid(flat) and _solids(flat) == 1
        assert g.volume(flat) == pytest.approx(5 * 10 * 30 + 5 * 10 * 26)


def test_setpt_levels_a_lower_end_too():
    shape = g.extrude(_sheet(STEP), (0, 0, 1), 20.0)
    faces = [i for i, f in enumerate(g.faces_of(shape))
             if g.bbox(f)[1][2] < 5.0]
    flat = g.set_part_points(shape, faces, [], (0.0, 0.0, -3.0))
    assert g.is_valid(flat) and _solids(flat) == 1
    assert g.volume(flat) == pytest.approx(5 * 10 * 23 + 5 * 10 * 27)


def test_setpt_does_not_push_an_end_through_the_other():
    shape = _vaults(2000.0)
    faces, edges, corners = _upper(shape, 1900.0)
    with pytest.raises(g.GeometryError, match="through the other"):
        g.set_part_points(shape, faces, edges, (0.0, 0.0, 400.0),
                          vertices=corners)


def test_a_union_is_not_held_together_by_tolerance():
    from blackbyrd3d.core.geometry import _widest_tolerance
    assert _widest_tolerance(_vaults(2000.0)) < 1.0


def _levelled(level):
    shape = _vaults(2000.0)
    faces, edges, corners = _upper(shape, 1900.0)
    flat = g.set_part_points(shape, faces, edges, (0.0, 0.0, level),
                             vertices=corners)
    top = next(i for i, f in enumerate(g.faces_of(flat))
               if g.bbox(f)[0][2] > level - 1.0)
    return flat, top


@pytest.mark.parametrize("by", [0.5, 300.0, -900.0, 8000.0])
def test_a_levelled_end_can_be_moved_again(by):
    flat, top = _levelled(1800.0)
    area = (1080.0 + 930.0) * 300.0
    for moved in (g.move_parts(flat, [top], [], (0.0, 0.0, by)),
                  g.offset_face(flat, top, by)):
        assert g.is_valid(moved) and _solids(moved) == 1
        assert len(g.faces_of(moved)) == len(g.faces_of(flat))
        assert g.centroid(g.faces_of(moved)[top])[2] == pytest.approx(
            1800.0 + by)
        assert g.volume(moved) - g.volume(flat) == pytest.approx(
            area * by, rel=1e-3)


def test_a_vaulted_end_can_be_moved_as_it_is():
    shape = _vaults(2000.0)
    faces, edges, corners = _upper(shape, 1900.0)
    moved = g.move_parts(shape, faces, edges, (0.0, 0.0, 250.0),
                         vertices=corners)
    assert g.is_valid(moved)
    assert g.volume(moved) - g.volume(shape) == pytest.approx(
        (1080.0 + 930.0) * 300.0 * 250.0, rel=1e-3)


def test_a_levelled_end_is_not_moved_into_the_vault():
    flat, top = _levelled(1800.0)
    with pytest.raises(g.GeometryError):
        g.move_parts(flat, [top], [], (0.0, 0.0, -1400.0))


def test_the_gumball_moves_a_levelled_end(pane):
    from PySide6.QtCore import Qt
    flat, top = _levelled(1800.0)
    obj = pane.scene.add(flat)
    pane.camera.distance = 6000.0
    pane.selection.set([])
    pane.selection.set_subobjects([(obj.id, "face", top)])
    anchor, _axes = pane.gumball.anchor_and_axes()
    px, py = pane.camera.project(np.asarray([anchor], float),
                                 pane.width(), pane.height())[0][:2]
    assert pane.gumball.begin_drag(("move", 2), float(px), float(py),
                                   Qt.KeyboardModifier.NoModifier)
    pane.gumball.apply_scalar(300.0)
    pane.gumball.end_drag()
    moved = pane.scene.get(obj.id).shape
    assert g.bbox(moved)[1][2] == pytest.approx(2100.0, abs=0.1)
    assert g.is_valid(moved)
    assert pane.selection.subobjects == [(obj.id, "face", top)]


def test_vaults_levelled_one_by_one_unite_by_command(pane):
    from blackbyrd3d.commands.base import CommandContext, CommandProcessor
    from blackbyrd3d.core.geometry import _widest_tolerance
    from blackbyrd3d.core.history import History
    scene, ids = pane.scene, []
    for r, y0, y1 in ((540.0, 0.0, 300.0), (465.0, 300.0, 600.0)):
        arc = g.make_arc_3pt((-r, y0, 0), (0, y0, r), (r, y0, 0))
        part = g.extrude(g.extrude(arc, (0, 1, 0), y1 - y0),
                         (0, 0, 1), 2000.0)
        top = [i for i, f in enumerate(g.faces_of(part))
               if g.bbox(f)[0][2] > 1999.0]
        ids.append(scene.add(g.set_part_points(
            part, top, [], (0.0, 0.0, 3000.0))).id)
    want = sum(g.volume(scene.get(i).shape) for i in ids)
    proc = CommandProcessor(CommandContext(scene, pane.selection,
                                           History(scene)))
    pane.selection.set(ids)
    proc.run("booleanunionmerge")
    (made,) = scene.all()
    assert g.is_valid(made.shape) and _solids(made.shape) == 1
    assert g.volume(made.shape) == pytest.approx(want, rel=1e-4)
    assert _widest_tolerance(made.shape) < 0.1


def test_an_offset_never_turns_a_solid_inside_out():
    flat, top = _levelled(1800.0)
    flat = g.flat_faces_as_planes(flat)
    try:
        out = g.offset_faces(flat, {top: -1400.0})
    except g.GeometryError:
        return
    assert g.volume(out) > 0


def _vault_sheet():
    """Two vaults and the standing face between them, as one polysurface."""
    def arc(r, y):
        return g.make_arc_3pt((-r, y, 0.0), (0.0, y, r), (r, y, 0.0))
    ring = g.planar_face(g.join_curves([
        arc(540.0, 300.0), g.make_line((540.0, 300.0, 0.0), (465.0, 300.0, 0.0)),
        arc(465.0, 300.0),
        g.make_line((-465.0, 300.0, 0.0), (-540.0, 300.0, 0.0))]))
    return g.join_surfaces([g.extrude(arc(540.0, 0.0), (0, 1, 0), 300.0),
                            g.extrude(arc(465.0, 300.0), (0, 1, 0), 300.0),
                            ring])


@pytest.mark.parametrize("height", [5.0, 100.0, 250.0, 2000.0])
def test_setpt_follows_a_pull_of_any_height(height):
    sheet = _vault_sheet()
    solid = g.extrude(sheet, (0, 0, 1), height)
    tops = g.far_faces(solid, sheet, (0.0, 0.0, height))
    assert len(tops) == 2
    flat = g.set_part_points(solid, tops, [], (0.0, 0.0, 3000.0))
    under = sum(np.pi / 2 * r * r * 300.0 for r in (540.0, 465.0))
    assert g.is_valid(flat) and _solids(flat) == 1
    assert g.volume(flat) == pytest.approx(
        (1080.0 + 930.0) * 300.0 * 3000.0 - under, rel=1e-4)
