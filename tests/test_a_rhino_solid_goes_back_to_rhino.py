"""A solid that came from Rhino, its faces NURBS already, saved as a .3dm.

With a display mesh on them such faces lost their surface on the way out
and the program crashed. And Rhino joins edges across a gap at a corner:
those solids were written as meshes, and read back open or mistrimmed."""

from __future__ import annotations

import numpy as np
import pytest
import rhino3dm as r3

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.tessellate import tessellate
from blackbyrd3d.fileio import export_file, import_file
from blackbyrd3d.fileio import rhino


def _nurbs(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def _arch():
    """A block with a round arch cut out at its foot: the rest of its front
    is as wide as the front itself."""
    block = g.make_box((0.0, 0.0, 0.0), 1000.0, 200.0, 1500.0)
    return g.boolean_difference(
        block, g.make_cylinder((500.0, -10.0, 0.0), 400.0, 220.0, (0, 1, 0)))


def _saved(tmp_path, shape):
    scene = Scene()
    scene.add(shape, name="Arch")
    path = str(tmp_path / "arch.3dm")
    note = export_file(scene, path)
    return path, note


def _only_geometry(path):
    objects = r3.File3dm.Read(path).Objects
    assert len(objects) == 1
    return objects[0].Geometry


def _read(path):
    scene = Scene()
    import_file(scene, path)
    (obj,) = scene.all()
    return obj


@pytest.mark.parametrize("far", [(0.0, 0.0, 0.0), (6.8e8, 5.1e9, 1.4e6)])
def test_a_displayed_nurbs_solid_is_written_as_a_solid(tmp_path, far):
    shape = _nurbs(g.translate(_arch(), far))
    tessellate(shape)
    path, note = _saved(tmp_path, shape)
    geo = _only_geometry(path)
    assert isinstance(geo, r3.Brep) and geo.IsValid and geo.IsSolid
    assert note is None
    back = _read(path)
    assert back.kind == "solid"
    assert len(g.faces_of(back.shape)) == len(g.faces_of(shape))
    if not any(far):
        assert g.volume(back.shape) == pytest.approx(g.volume(_arch()),
                                                     rel=1e-5)


def _box_edges(gap):
    """The four sides of a square in loop order, each starting `gap` beside
    where the last one ended."""
    corners = [(0, 0), (100, 0), (100, 100), (0, 100)]
    edges = []
    for i, a in enumerate(corners):
        b = corners[(i + 1) % 4]
        along = np.sign(np.subtract(b, a)) * gap
        start = np.add(a, along)
        edges.append(g.edges_of(g.make_line((*start, 0.0), (*b, 0.0)))[0])
    return edges


def test_a_loop_is_closed_across_a_small_gap():
    wire = rhino._wire_across_gaps(_box_edges(0.05))
    assert wire is not None and g.is_closed_curve(wire)
    assert len(g.edges_of(wire)) == 4


def test_a_loop_with_a_wide_gap_stays_open():
    assert rhino._wire_across_gaps(_box_edges(5.0)) is None


def _with_a_gap(gap):
    """The box's front made by hand, one of its corners off by `gap`."""
    shape = _nurbs(g.make_box((0.0, 0.0, 0.0), 100.0, 100.0, 100.0))
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.TopExp import TopExp
    # a vertex that says it covers the gap, an edge that stops short of it
    edge = occ.to_edge(occ.map_shapes(shape, occ.EDGE).FindKey(1))
    first, last = BRep_Tool.Range_s(edge)
    builder = BRep_Builder()
    builder.UpdateVertex(TopExp.LastVertex_s(edge), 2 * gap)
    builder.Range(edge, first, last - gap)
    return shape


def test_a_gap_at_a_corner_is_written_and_read_closed(tmp_path):
    shape = _with_a_gap(0.05)
    path, _note = _saved(tmp_path, shape)
    geo = _only_geometry(path)
    assert isinstance(geo, r3.Brep) and geo.IsValid and geo.IsSolid
    back = _read(path)
    assert back.kind == "solid"
    assert g.volume(back.shape) == pytest.approx(1e6, rel=1e-3)
