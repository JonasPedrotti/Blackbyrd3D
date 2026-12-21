"""An arch from a Rhino file could not be stretched or moved by its end
face: its flat top had sides shrunk to a point, edges without a curve,
which the rebuild tripped over. Its vault would have come out bulged, and
the gumball put a block on the end instead."""

import numpy as np
import pytest
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepTools import BRepTools_ReShape
from OCP.Geom2d import Geom2d_Line
from OCP.gp import gp_Dir2d, gp_Pnt2d
from OCP.TopAbs import TopAbs_Orientation

from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.gumball import Gumball


def _face_at(shape, point):
    return min(range(len(g.faces_of(shape))), key=lambda i: np.linalg.norm(
        np.subtract(g.centroid(g.faces_of(shape)[i]), point)))


def _arch():
    """A block 4 x 6 x 2.4 hollowed from below by a half round 2.2 high,
    its top with a point-like edge in two corners."""
    drill = g.apply_matrix(
        g.make_cylinder((0, 0, 0), 1, 10), np.array(
            [[2, 0, 0, 2], [0, 0, 1, -2], [0, 2.2, 0, 0], [0, 0, 0, 1.0]]))
    arch = g.unwrap_compound(
        g.boolean_difference(g.make_box((0, 0, 0), 4, 6, 2.4), drill))
    top = g.faces_of(arch)[_face_at(arch, (2, 3, 2.4))]
    builder, wire, swap = BRep_Builder(), occ.TopoDS_Wire(), BRepTools_ReShape()
    builder.MakeWire(wire)
    for edge in g.edges_of(top):
        builder.Add(wire, edge)
    for corner in g.vertices_of(top)[:2]:
        point = occ.TopoDS_Edge()
        builder.MakeEdge(point)
        builder.UpdateEdge(point, Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(1, 0)),
                           occ.to_face(top), 1e-7)
        builder.Degenerated(point, True)
        for way in (TopAbs_Orientation.TopAbs_FORWARD,
                    TopAbs_Orientation.TopAbs_REVERSED):
            builder.Add(point, corner.Oriented(way))
        builder.Range(point, 0, 1e-9)
        builder.Add(wire, point)
    face = occ.TopoDS_Face()
    builder.MakeFace(face, BRep_Tool.Surface_s(occ.to_face(top)), 1e-7)
    builder.Add(face, wire)
    swap.Replace(top, occ.to_face(face.Oriented(top.Orientation())))
    out = swap.Apply(arch)
    assert sum(g._pointlike(e) for e in g.edges_of(out)) == 2
    return out


def _is_the_arch_stretched(shape, factor):
    whole = g.volume(_arch()) * factor
    assert g.is_valid(shape) and g.shape_kind(shape) == "solid"
    assert len(g.faces_of(shape)) == len(g.faces_of(_arch()))
    assert g.volume(shape) == pytest.approx(whole, rel=1e-5)


def _holding_the_end():
    scene = Scene()
    selection = SelectionManager(scene)
    arch = scene.add(_arch())
    proc = CommandProcessor(CommandContext(scene, selection, History(scene)))
    selection.set_subobjects(
        [(arch.id, "face", _face_at(arch.shape, (4, 3, 1.2)))])
    return scene, arch, proc


@pytest.mark.parametrize("factor", [0.75, 1.5])
def test_scale1d_on_the_end_face(factor):
    scene, arch, proc = _holding_the_end()
    proc.run("scale1d")
    for value in ((0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0 * factor, 0.0, 0.0)):
        proc.provide(value)
    _is_the_arch_stretched(scene.get(arch.id).shape, factor)


def test_move_on_the_end_face():
    scene, arch, proc = _holding_the_end()
    proc.run("move")
    for value in ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)):
        proc.provide(value)
    _is_the_arch_stretched(scene.get(arch.id).shape, 1.25)


def test_the_gumball_stretches_it_too():
    arch = _arch()
    end = _face_at(arch, (4, 3, 1.2))
    _is_the_arch_stretched(Gumball._face_moved(arch, end, 1.0, True, False),
                           1.25)


def test_the_vault_keeps_its_crown_in_the_middle():
    scene, arch, proc = _holding_the_end()
    proc.run("scale1d")
    for value in ((0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (8.0, 0.0, 0.0)):
        proc.provide(value)
    vault = min(g.faces_of(scene.get(arch.id).shape),
                key=lambda f: g.flat_normal(f) is not None)
    assert g.centroid(vault)[0] == pytest.approx(4.0, abs=1e-4)
