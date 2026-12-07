"""The first snap after opening a file, and an Alt-drag copy, are quick.

The first snap worked out the middle of every face in the drawing by
integrating it, ten seconds on a farmhouse with a few detailed blocks. The
middles now come off the display mesh, and only for objects the cursor is
near. An Alt-drag copied a block instance's geometry and meshed it again;
the copy is now another instance of the block, as in Rhino.
"""

import os

import numpy as np
import pytest
from PySide6.QtCore import Qt

from blackbyrd3d import fileio
from blackbyrd3d.commands.organize import _instances
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ
from blackbyrd3d.core import snaps as snaps_mod
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.core.snaps import SnapIndex, _area_centers
from blackbyrd3d.core.tessellate import tessellate

FIXTURE = os.path.join(os.path.dirname(__file__), "data", "blocks.3dm")


def _exact(shape):
    return [g.pnt_tuple(occ.surface_properties(f).CentreOfMass())
            for f in g.faces_of(shape)]


def test_a_flat_faces_middle_off_the_mesh_is_exact():
    box = g.make_box((1, 2, 3), 4, 5, 6)
    assert np.allclose(_area_centers(box, tessellate(box)), _exact(box),
                       atol=1e-6)


def test_a_curved_faces_middle_off_the_mesh_is_close():
    cyl = g.make_cylinder((0, 0, 0), 5.0, 10.0)
    got = _area_centers(cyl, tessellate(cyl))
    want = _exact(cyl)
    assert len(got) == len(want)
    assert np.allclose(got, want, atol=0.05)


def test_far_off_solids_are_not_asked_for_their_points(_qapp, monkeypatch):
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(900, 700)
    vp.set_view("top")
    vp.camera.target = np.zeros(3)
    vp.camera.distance = 60.0
    near = scene.add(g.make_box((-2, -2, 0), 4, 4, 4))
    far = scene.add(g.make_box((500, 500, 0), 4, 4, 4))
    asked = []
    real = snaps_mod._static_snap_points
    monkeypatch.setattr(snaps_mod, "_static_snap_points",
                        lambda shape, mesh=None: (asked.append(shape),
                                                  real(shape, mesh))[1])
    px, py = vp._eye().project(np.array([[2.0, 2.0, 4.0]]), 900, 700)[0, :2]
    hit = vp.snaps.find(vp._eye(), px, py, 900, 700)
    assert hit is not None and hit[1] == "end"
    assert any(s is near.shape for s in asked)
    assert not any(s is far.shape for s in asked)


def test_an_alt_copy_of_an_instance_is_another_instance(_qapp):
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    fileio.import_file(scene, FIXTURE, replace=True)
    vp = Viewport(scene, SelectionManager(scene))
    vp.resize(900, 700)
    vp.grid_snap = False
    pieces = [o for o in scene.all() if o.name.startswith("widget 1")]
    assert pieces and all(scene.instance_base(o) for o in pieces)
    block = pieces[0].block_id
    before = _instances(scene.all())[block]
    vp.selection.set([o.id for o in pieces])
    axis = np.asarray(vp.gumball.anchor_and_axes()[1][0], float)
    assert vp.gumball.begin_drag(("move", 0), 450, 350,
                                 Qt.KeyboardModifier.AltModifier)
    vp.gumball.apply_scalar(25.0)
    vp.gumball.end_drag()
    copies = [scene.get(i) for i in vp.selection.ids]
    assert len(copies) == len(pieces)
    assert {c.id for c in copies}.isdisjoint(o.id for o in pieces)
    for copy, piece in zip(sorted(copies, key=lambda o: o.block_member),
                           sorted(pieces, key=lambda o: o.block_member)):
        assert scene.instance_base(copy) is not None
        assert copy.shape.IsPartner(piece.shape)
        lo, lo0 = np.asarray(g.bbox(copy.shape)[0]), np.asarray(
            g.bbox(piece.shape)[0])
        assert np.allclose(lo - lo0, axis * 25.0, atol=1e-6)
    assert _instances(scene.all())[block] == before + 1
