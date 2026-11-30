"""`meshtobrep` turns a printed part into something editable in one step.

It made one face per triangle and left even a closed mesh an open shell,
so booleans treated a converted STL as a sheet and `mergeallcoplanarfaces`
had to follow by hand (upstream #184). Coplanar triangles now become one
face each, and a mesh that closes around a volume becomes a solid, even
one whose triangles are wound inward. MergeFaces=No keeps the triangles.
"""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import MeshShape, mesh_from_brep, solid_from_mesh
from blackbyrd3d.scripting import Document


def _plate_with_a_hole():
    plate = g.make_box((0, 0, 0), 40, 20, 5)
    return g.boolean_difference(plate, g.make_cylinder((20, 10, -1), 4, 7))


def _convert(mesh):
    doc = Document()
    o = doc.add(mesh, name="Part")
    doc.selection.set([o.id])
    doc.run("meshtobrep")
    return doc.scene.get(o.id)


def test_a_closed_mesh_becomes_a_solid_of_merged_faces():
    exact = _plate_with_a_hole()
    mesh = mesh_from_brep(exact)
    o = _convert(mesh)
    assert o.kind == "solid"
    assert g.is_valid(o.shape)
    assert len(g.faces_of(o.shape)) < len(mesh.triangles) / 3
    assert g.volume(o.shape) == pytest.approx(g.volume(exact), rel=0.02)


def test_the_solid_takes_part_in_a_boolean():
    o = _convert(mesh_from_brep(g.make_box((0, 0, 0), 10, 10, 10)))
    cut = g.boolean_difference(o.shape, g.make_box((5, -1, -1), 10, 12, 12))
    assert g.volume(cut) == pytest.approx(500.0, rel=1e-6)


def test_triangles_wound_inward_still_make_a_solid_with_a_positive_volume():
    mesh = mesh_from_brep(g.make_box((0, 0, 0), 10, 10, 10))
    inward = MeshShape(mesh.vertices, np.asarray(mesh.triangles)[:, ::-1])
    shape, _display = solid_from_mesh(inward)
    assert g.volume(shape) == pytest.approx(1000.0, rel=1e-6)


def test_an_open_mesh_stays_a_surface():
    v = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], float)
    o = _convert(MeshShape(v, np.array([[0, 1, 2], [0, 2, 3]])))
    assert o.kind == "surface"
    assert len(g.faces_of(o.shape)) == 1


def test_merge_faces_no_keeps_the_triangles():
    mesh = mesh_from_brep(g.make_box((0, 0, 0), 10, 10, 10))
    shape, _display = solid_from_mesh(mesh, merge=False)
    assert shape.ShapeType() == shape.ShapeType().TopAbs_SOLID
    assert len(g.faces_of(shape)) == len(mesh.triangles)
