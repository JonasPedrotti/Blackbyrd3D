"""A .byrd carries what was on screen, so opening it shows the drawing
without meshing every object again. A mesh it cannot vouch for, made by
another release or unreadable, is made afresh as it always was."""

from __future__ import annotations

import json
import zipfile

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import tessellate
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native


def _saved(tmp_path, meshed=True):
    scene = Scene()
    scene.add(g.make_sphere((0, 0, 0), 5), name="Ball")
    scene.add(g.make_line((0, 0, 0), (10, 0, 0)), name="Line")
    if meshed:
        for obj in scene.all():
            obj.mesh
    path = str(tmp_path / "drawing.byrd")
    native.save_scene(scene, path)
    return path


def _opened(path):
    scene = Scene()
    native.load_scene(scene, path)
    return scene


def _rewritten(path, change_doc=None, change_member=None):
    with zipfile.ZipFile(path) as z:
        members = {n: z.read(n) for n in z.namelist()}
    doc = json.loads(members["document.json"])
    if change_doc:
        change_doc(doc)
    members["document.json"] = json.dumps(doc).encode()
    if change_member:
        change_member(members)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)


def test_the_meshes_come_back_as_they_were_drawn(tmp_path):
    scene = _opened(_saved(tmp_path))
    for obj in scene.all():
        assert obj.mesh_ready
        fresh = tessellate.tessellate(obj.shape)
        for name in tessellate._STORED:
            assert np.array_equal(getattr(obj.mesh, name),
                                  getattr(fresh, name))


def test_what_was_never_meshed_is_not_carried(tmp_path):
    scene = _opened(_saved(tmp_path, meshed=False))
    assert not any(obj.mesh_ready for obj in scene.all())


def test_meshes_made_another_way_are_made_afresh(tmp_path):
    path = _saved(tmp_path)
    _rewritten(path, change_doc=lambda doc: doc.update(
        display_meshes="0.0.1/1"))
    assert not any(obj.mesh_ready for obj in _opened(path).all())


def test_meshes_from_another_release_drawn_the_same_are_kept(tmp_path):
    path = _saved(tmp_path)
    key = tessellate.mesh_cache_key()
    _rewritten(path, change_doc=lambda doc: doc.update(
        display_meshes=f"0.16.1/{key}"))
    assert all(obj.mesh_ready for obj in _opened(path).all())


def test_a_measured_object_opens_knowing_its_box(tmp_path, monkeypatch):
    """A big solid took half a second to measure, and the snaps measured
    every object again after each open: one measured comes back with its
    box, unmeasured. One never measured carries none."""
    scene = Scene()
    ball = scene.add(g.make_sphere((0, 0, 0), 5), name="Ball")
    line = scene.add(g.make_line((0, 0, 0), (10, 0, 0)), name="Line")
    scene.add(g.make_line((0, 5, 0), (10, 5, 0)), name="Unmeasured")
    boxes = {"Ball": ball.bbox(), "Line": line.bbox()}
    path = str(tmp_path / "drawing.byrd")
    native.save_scene(scene, path)
    with zipfile.ZipFile(path) as z:
        doc = json.loads(z.read("document.json"))
    kept = {od["name"]: od.get("bbox") for od in doc["objects"]}
    assert kept == {name: [*lo, *hi] for name, (lo, hi) in boxes.items()} \
        | {"Unmeasured": None}
    opened = _opened(path)
    monkeypatch.setattr(g, "bbox", lambda shape: (_ for _ in ()).throw(
        AssertionError("measured again")))
    for obj in opened.all():
        if obj.name in boxes:
            assert obj.bbox() == boxes[obj.name]


def test_an_unreadable_mesh_is_made_afresh(tmp_path):
    path = _saved(tmp_path)

    def spoil(members):
        members[native.MESH_PACK] = b"not a mesh"
    _rewritten(path, change_member=spoil)
    scene = _opened(path)
    assert not any(obj.mesh_ready for obj in scene.all())
    assert all(obj.mesh.has_faces or len(obj.mesh.local_edges)
               for obj in scene.all())


def test_every_mesh_goes_into_one_member(tmp_path):
    """Sixteen thousand npz members were a third of a floor plan's file
    and three seconds of opening it."""
    with zipfile.ZipFile(_saved(tmp_path)) as z:
        names = z.namelist()
    assert native.MESH_PACK in names
    assert not [n for n in names if n.startswith(("meshes/", "blocks/"))]


def test_a_file_with_a_member_per_mesh_still_opens_with_them(tmp_path):
    """What 0.17.0 wrote: every mesh an npz of its own, named by the
    object."""
    path = _saved(tmp_path)

    def unpack(members):
        meshes = tessellate.unpack_meshes(members.pop(native.MESH_PACK))
        for n, mesh in enumerate(meshes):
            members[f"meshes/{n}.npz"] = tessellate.mesh_to_bytes(mesh)

    def name(doc):
        for od in doc["objects"]:
            od["display"] = f"meshes/{od['display']}.npz"
        doc["display_meshes"] = "0.17.0/" + tessellate.mesh_cache_key()
    _rewritten(path, change_doc=name, change_member=unpack)
    scene = _opened(path)
    for obj in scene.all():
        assert obj.mesh_ready
        fresh = tessellate.tessellate(obj.shape)
        for field in tessellate._STORED:
            assert np.array_equal(getattr(obj.mesh, field),
                                  getattr(fresh, field))


def test_a_packed_mesh_comes_back_whole():
    """Shapes, kinds of number, an origin far out, a box and curvature:
    what one mesh carried, each of many in a pack carries."""
    ball = tessellate.tessellate(g.make_sphere((0, 0, 0), 5))
    line = tessellate.tessellate(g.make_line((0, 0, 0), (10, 0, 0)))
    far = tessellate.tessellate(g.make_box((4e6, 5e6, 0), 1, 1, 1))
    meshes = [ball, line, far, tessellate.DisplayMesh()]
    back = tessellate.unpack_meshes(tessellate.pack_meshes(meshes))
    assert len(back) == len(meshes)
    for got, want in zip(back, meshes):
        for name in (*tessellate._STORED, "curvature"):
            a, b = getattr(got, name), getattr(want, name)
            assert a.dtype == b.dtype and np.array_equal(
                a.reshape(-1), b.reshape(-1)), name
        assert got.far == want.far
        assert got.has_curvature == want.has_curvature
        assert np.allclose(got.origin, want.origin)
        assert (got.bounds() is None) == (want.bounds() is None)
        if want.bounds() is not None:
            assert np.allclose(got.bounds(), want.bounds())


def test_without_qt_no_meshes_are_kept(tmp_path, monkeypatch):
    """Lettering meshed with no fonts to hand is boxes, not figures."""
    from PySide6.QtGui import QGuiApplication
    monkeypatch.setattr(QGuiApplication, "instance", staticmethod(lambda: None))
    path = _saved(tmp_path)
    assert not any(obj.mesh_ready for obj in _opened(path).all())


def test_the_shapes_leave_their_triangles_to_the_meshes(tmp_path):
    import base64

    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location

    path = _saved(tmp_path)
    with zipfile.ZipFile(path) as z:
        doc = json.loads(z.read("document.json"))
    ball = next(od for od in doc["objects"] if od["name"] == "Ball")
    shape = g.shape_from_bytes(base64.b64decode(ball["brep"]))
    faces = g.faces_of(shape)
    assert faces
    assert all(BRep_Tool.Triangulation_s(f, TopLoc_Location()) is None
               for f in faces)
    assert all(obj.mesh_ready for obj in _opened(path).all())
