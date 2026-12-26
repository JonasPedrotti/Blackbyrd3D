"""Zoomed in on a long edge, with one end of it behind the camera, the face
beside it took every click. Once held, an edge from a Rhino file whose
curve stopped a hair short of its corners could not be moved."""

import numpy as np
import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.core.snaps import SnapIndex
from blackbyrd3d.ui.gumball import Gumball
from blackbyrd3d.ui.viewport import Viewport


@pytest.fixture
def close_up():
    """Standing beside a long beam, looking along it at its top edge."""
    scene = Scene()
    beam = scene.add(g.make_box((0, 0, 0), 100, 2, 2))
    view = Viewport(scene, SelectionManager(scene))
    view.resize(800, 600)
    view.camera.set_standard_view("perspective")
    view.camera.target = np.array([50.0, 0.0, 2.0])
    view.camera.distance = 5.0
    view.camera.azimuth, view.camera.elevation = -0.6, 0.5
    edge = next(i for i, e in enumerate(g.edges_of(beam.shape))
                if g.centroid(e) == pytest.approx((50, 0, 2)))
    ends = view.camera.project(
        np.array([[0, 0, 2], [100, 0, 2]], float), 800, 600)
    assert (ends[:, 2] > 0).sum() == 1          # one end behind the eye
    at = view.camera.project(np.array([[50.0, 0, 2]]), 800, 600)[0]
    return view, beam, edge, float(at[0]), float(at[1])


def test_the_edge_under_the_cursor_is_picked(close_up):
    view, beam, edge, x, y = close_up
    assert view.pick_subobject(x, y) == (beam.id, "edge", edge)
    assert view.edge_point_at(beam.id, edge, x, y) == pytest.approx(
        (50, 0, 2), abs=0.05)


def test_a_crossing_band_over_it_takes_it(close_up):
    view, beam, edge, x, y = close_up
    caught = view._box_pick_subobjects(x - 5, y - 5, x + 5, y + 5, True)
    assert (beam.id, "edge", edge) in caught


def test_near_snaps_to_it(close_up):
    view, beam, _edge, x, y = close_up
    hit = SnapIndex(view.scene)._near([beam], view.camera, x, y, 800, 600, 10)
    assert hit == pytest.approx((50, 0, 2), abs=0.05)


def _box_with_loose_corners():
    """A NURBS box, each corner a hair off where its edges stop."""
    box = BRepBuilderAPI_NurbsConvert(
        g.make_box((0, 0, 0), 4, 4, 4), True).Shape()
    builder = BRep_Builder()
    for corner in g.vertices_of(box):
        vertex = occ.to_vertex(corner)
        x, y, z = BRep_Tool.Pnt_s(vertex).Coord()
        builder.UpdateVertex(vertex, occ.gp_Pnt(x + 1.4e-7, y, z), 3e-7)
    return box


def test_an_edge_stopping_short_of_its_corners_moves():
    box = _box_with_loose_corners()
    edge = next(i for i, e in enumerate(g.edges_of(box))
                if g.centroid(e) == pytest.approx((4, 2, 4), abs=1e-6))
    move = np.column_stack([np.eye(3), (0, 0, 1.0)])
    out = g.deform_parts(box, [], [edge], [], move)
    assert g.is_valid(out)
    assert g.volume(out) == pytest.approx(72, rel=1e-5)


def test_the_gumball_moves_an_edge_beside_a_curved_face():
    arc = g.make_arc_3pt((0, 0, 4), (2, 0, 5), (4, 0, 4))
    walls = g.make_polyline([(4, 0, 4), (4, 0, 0), (0, 0, 0), (0, 0, 4)])
    vault = g.extrude(g.join_curves([arc, walls]), (0, 1, 0), 6, cap=True)
    edge = next(i for i, e in enumerate(g.edges_of(vault))
                if g.centroid(e) == pytest.approx((4, 3, 4), abs=1e-6))
    out = Gumball._parts_moved(vault, [], [edge], [], (0.5, 0, 0))
    assert g.is_valid(out) and g.shape_kind(out) == "solid"
    assert any(g.centroid(e) == pytest.approx((4.5, 3, 4), abs=1e-6)
               for e in g.edges_of(out))
