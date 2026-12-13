"""Move and Rotate show the objects themselves carried by a matrix while
the cursor moves, as a gumball drag does, and let go of them as one
Scene.move: a ghost of a plan of thousands was built on every mouse move,
and a turned plan was meshed again object by object."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.tessellate import tessellate


def _lines(scene, count=6):
    return [scene.add(g.make_line((k * 3.0, 0, 0), (k * 3.0 + 2, 1, 0)))
            for k in range(count)]


def _picked(env):
    scene, selection, _history, _ctx, proc = env
    objs = _lines(scene)
    for o in objs:
        o.mesh
    selection.set([o.id for o in objs])
    return scene, selection, proc, objs


def test_move_carries_the_objects_and_shows_no_ghost(env):
    scene, selection, proc, objs = _picked(env)
    assert proc.run("move")
    proc.provide((0.0, 0.0, 0.0))
    assert proc.preview_for((5.0, 2.0, 0.0)) is None
    carried = selection.live_preview
    assert set(carried) == {o.id for o in objs}
    assert np.allclose(carried[objs[0].id][:3, 3], (5.0, 2.0, 0.0))
    proc.provide((5.0, 2.0, 0.0))
    assert selection.live_preview is None
    lo, _hi = g.bbox(scene.get(objs[0].id).shape)
    assert lo[0] == pytest.approx(5.0, abs=1e-6)


def test_a_cancelled_move_lets_go_of_what_it_carried(env):
    _scene, selection, proc, _objs = _picked(env)
    assert proc.run("move")
    proc.provide((0.0, 0.0, 0.0))
    proc.preview_for((5.0, 2.0, 0.0))
    proc.cancel()
    assert selection.live_preview is None


def test_rotate_carries_the_objects_turned(env):
    scene, selection, proc, objs = _picked(env)
    assert proc.run("rotate")
    proc.provide((0.0, 0.0, 0.0))
    assert proc.preview_for(90.0) is None
    turn = selection.live_preview[objs[1].id]
    assert np.allclose(turn[:3, :3] @ (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
                       atol=1e-9)
    proc.provide(90.0)
    assert selection.live_preview is None


def test_a_turned_object_keeps_a_turned_mesh_rather_than_a_new_one(env):
    scene, selection, proc, objs = _picked(env)
    meshed = []
    import blackbyrd3d.core.scene as scene_mod
    real = scene_mod.tessellate
    scene_mod.tessellate = lambda shape: meshed.append(1) or real(shape)
    try:
        assert proc.run("rotate")
        proc.provide((0.0, 0.0, 0.0))
        proc.provide(90.0)
        for o in objs:
            turned = scene.get(o.id)
            assert turned.mesh_ready
            assert np.allclose(np.sort(turned.mesh.vertices, axis=0),
                               np.sort(tessellate(turned.shape).vertices,
                                       axis=0), atol=1e-5)
    finally:
        scene_mod.tessellate = real
    assert meshed == []


def test_a_turn_is_undone_whole(env):
    scene, _selection, proc, objs = _picked(env)
    history = env[2]
    before = [g.bbox(o.shape) for o in objs]
    assert proc.run("rotate")
    proc.provide((0.0, 0.0, 0.0))
    proc.provide(45.0)
    history.undo()
    after = [g.bbox(scene.get(o.id).shape) for o in objs]
    assert np.allclose(np.asarray(after), np.asarray(before), atol=1e-9)


def test_a_turned_object_is_framed_by_its_mesh_not_measured_again(env, monkeypatch):
    """The clip planes and the gumball take the turned mesh's box: measuring
    the B-reps of a turned plan of thousands again took over a second."""
    from blackbyrd3d.core import scene as scene_mod
    scene, _selection, proc, objs = _picked(env)
    assert proc.run("rotate")
    proc.provide((0.0, 0.0, 0.0))
    proc.provide(30.0)
    measured = []
    monkeypatch.setattr(g, "bbox", lambda shape: measured.append(1))
    for o in objs:
        turned = scene.get(o.id)
        lo, hi = scene_mod.drawn_box(turned)
        mesh_lo, mesh_hi = turned.mesh.bounds()
        assert np.allclose(lo, mesh_lo) and np.allclose(hi, mesh_hi)
    assert measured == []
