"""Scale, Mirror, Orient and Copy show and change whole objects by one
matrix, their meshes carried along: a plan of sixteen thousand curves was
ghosted anew on every mouse move and meshed again at the end."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import replay
from blackbyrd3d.core import scene as scene_mod
from blackbyrd3d.core.tessellate import DisplayMesh, tessellate


@pytest.fixture
def picked(env):
    scene, selection, _history, _ctx, proc = env
    objs = [scene.add(g.make_line((1, 0, 0), (3, 1, 0))),
            scene.add(g.make_circle((5, 5, 0), 2.0)),
            scene.add(g.make_box((8, 0, 0), 2, 3, 4))]
    for o in objs:
        scene.update(o.id, group_id="plan")
        scene.get(o.id).mesh
    selection.set([o.id for o in objs])
    return scene, selection, proc, [o.id for o in objs]


@pytest.fixture
def meshed(monkeypatch):
    done = []
    real = scene_mod.tessellate
    monkeypatch.setattr(scene_mod, "tessellate",
                        lambda shape: done.append(shape) or real(shape))
    return done


def _corners(mesh):
    """The mesh's triangles as (corners, facing by winding), sorted."""
    tri = mesh.vertices[mesh.triangles].astype(float)
    facing = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    along = np.einsum("ij,ij->i", facing,
                      mesh.normals[mesh.triangles[:, 0]].astype(float))
    return along


def _like_fresh(obj):
    fresh = tessellate(obj.shape)
    assert np.allclose(obj.mesh.bounds(), fresh.bounds(), atol=1e-2)
    assert len(obj.mesh.local_edges) == len(fresh.local_edges)
    if fresh.has_faces:
        assert (_corners(fresh) > 0).all()
        assert (_corners(obj.mesh) > 0).all()


def test_scale_carries_the_objects_and_their_meshes(picked, meshed):
    scene, selection, proc, ids = picked
    assert proc.run("scale")
    proc.provide((0.0, 0.0, 0.0))
    assert proc.preview_for(2.0) is None
    assert np.allclose(selection.live_preview[ids[0]],
                       np.diag([2.0, 2.0, 2.0, 1.0]))
    proc.provide(2.0)
    assert selection.live_preview is None
    for i in ids:
        assert scene.get(i).mesh_ready
        _like_fresh(scene.get(i))
    assert meshed == []


def test_a_number_taken_back_puts_the_objects_back(picked):
    _scene, selection, proc, _ids = picked
    assert proc.run("scale")
    proc.provide((0.0, 0.0, 0.0))
    proc.preview_for(2.0)
    proc.preview_for((4.0, 0.0, 0.0))
    assert not selection.live_preview


def test_a_mirrored_mesh_still_faces_outward(picked, meshed):
    scene, _selection, proc, ids = picked
    assert proc.run("mirror Copy=No")
    proc.provide((0.0, 0.0, 0.0))
    proc.provide((0.0, 5.0, 0.0))
    for i in ids:
        _like_fresh(scene.get(i))
    assert g.bbox(scene.get(ids[2]).shape)[0][0] == pytest.approx(-10, abs=.01)
    assert meshed == []


def test_a_stretch_carries_a_curve_until_its_chords_would_show(picked, meshed):
    scene, _selection, _proc, ids = picked
    line, circle = ids[0], ids[1]
    scene.move([line, circle], np.diag([2.0, 1.0, 1.0, 1.0]))
    assert scene.get(circle).mesh_ready
    scene.move([line, circle], np.diag([3.0, 1.0, 1.0, 1.0]))
    assert scene.get(line).mesh_ready           # straight stays exact
    assert not scene.get(circle).mesh_ready
    _like_fresh(scene.get(circle))


def test_copy_shows_the_meshes_and_makes_a_group_of_its_own(picked, meshed):
    scene, selection, proc, ids = picked
    assert proc.run("copy")
    proc.provide((0.0, 0.0, 0.0))
    ghost = proc.preview_for((20.0, 0.0, 0.0))
    assert isinstance(ghost, DisplayMesh)
    assert ghost.bounds()[0][0] == pytest.approx(21.0, abs=1e-3)
    assert not selection.live_preview
    proc.provide((20.0, 0.0, 0.0))
    proc.provide(None)
    made = [o for o in scene.all() if o.id not in ids]
    assert len(made) == 3
    assert len({o.group_id for o in made}) == 1
    assert made[0].group_id not in (None, "plan")
    for o in made:
        assert o.mesh_ready
        _like_fresh(o)
    assert meshed == []


def test_a_mesh_mapped_far_from_home_keeps_its_digits(picked):
    scene, _selection, _proc, ids = picked
    far = np.eye(4)
    far[:3, :3] *= 1.5
    far[:3, 3] = (3e6, 0, 0)
    scene.move(ids, far)
    circle = scene.get(ids[1])
    assert circle.mesh.far
    r = np.linalg.norm(circle.mesh.edge_segments.reshape(-1, 3)
                       - (3e6 + 7.5, 7.5, 0), axis=1)
    assert np.allclose(r, 3.0, atol=1e-3)


def test_what_cannot_be_moved_changes_nothing(picked, monkeypatch):
    scene, _selection, _proc, ids = picked
    before = [scene.get(i).shape for i in ids]
    real = g.mover

    def failing(matrix):
        move = real(matrix)

        def one(shape):
            if shape is before[2]:
                raise g.GeometryError("no")
            return move(shape)
        return one
    monkeypatch.setattr(g, "mover", failing)
    with pytest.raises(g.GeometryError):
        scene.move(ids, np.diag([2.0, 1.0, 1.0, 1.0]))
    assert all(scene.get(i).shape is s for i, s in zip(ids, before))


def test_a_journal_replays_a_scale_as_its_matrix():
    m = np.diag([2.0, 2.0, 2.0, 1.0])
    out = replay._moved(g.make_line((1, 0, 0), (3, 0, 0)),
                        m[:3].ravel().tolist())
    assert np.allclose(g.bbox(out), ((2, 0, 0), (6, 0, 0)), atol=1e-5)


def test_a_turned_gumball_spans_a_plan_by_what_is_drawn(monkeypatch):
    """Measuring each B-rep turned held up every pick and release."""
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    try:
        objs = [w.scene.add(g.make_line((k, 0, 0), (k + 1, 1, 0)))
                for k in range(5)]
        for o in objs:
            o.mesh
        w.scene.move([objs[0].id], (3e6, 0, 0))
        w.scene.move([objs[0].id], (-3e6, 0, 0))
        w.selection.set([o.id for o in objs])
        r = np.sqrt(0.5)
        axes = np.array([[r, r, 0], [-r, r, 0], [0, 0, 1]])
        with monkeypatch.context() as m:
            m.setattr(g, "bbox", lambda shape: pytest.fail("measured"))
            ((lo, hi),) = w.viewport.gumball._objects_span(axes)
        assert np.allclose(lo, (0, -4 * r, 0), atol=1e-3)
        assert np.allclose(hi, (6 * r, 0, 0), atol=1e-3)
    finally:
        w.mark_saved()
        w.close()
