"""Trim cuts with a face held as a sub-object, and a polysurface it cuts
comes apart into the parts the cut made, not into its single faces."""

import pytest

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


@pytest.fixture
def env():
    scene = Scene()
    selection = SelectionManager(scene)
    history = History(scene)
    ctx = CommandContext(scene, selection, history)
    proc = CommandProcessor(ctx)
    return scene, ctx, proc


def _slab_and_column(scene):
    slab = scene.add(g.make_box((0, 0, 9), 10, 10, 1), name="Slab")
    box = g.make_box((4, 4, 0), 2, 2, 20)
    bottom = min(range(6), key=lambda i: g.bbox(g.faces_of(box)[i])[1][2])
    column = scene.add(g.remove_faces(box, [bottom]), name="Column")
    return slab, column


def _top_face(slab):
    faces = g.faces_of(slab.shape)
    return max(range(len(faces)),
               key=lambda i: g.bbox(faces[i])[0][2])


def _kept(scene, slab):
    return [o for o in scene.all() if o.id != slab.id]


def test_a_held_face_cuts_and_the_part_clicked_goes(env):
    scene, ctx, proc = env
    slab, column = _slab_and_column(scene)
    ctx.selection.set_subobjects([(slab.id, "face", _top_face(slab))])
    proc.run("trim")
    proc.click_object(column.id, at=(4, 5, 15))
    proc.finish_selection()
    assert not proc.busy
    kept = _kept(scene, slab)
    assert len(kept) == 1, "the column above the face is gone in one piece"
    assert g.bbox(kept[0].shape)[1][2] == pytest.approx(10)
    assert len(g.faces_of(kept[0].shape)) == 4, "its walls stay one object"
    assert scene.get(slab.id) is not None


def test_a_polysurface_cut_by_a_solid_stays_in_whole_parts(env):
    scene, _ctx, _proc = env
    slab, column = _slab_and_column(scene)
    pieces = g.split_shape(column.shape, [slab.shape])
    assert len(pieces) == 3, "below, inside and above the slab"


def test_a_crossing_band_takes_away_every_part_it_touches(env):
    scene, _ctx, proc = env
    slab, column = _slab_and_column(scene)
    proc.run("trim")
    proc.click_object(slab.id)
    proc.finish_selection()
    # a band over the top of the column, the slab outside it
    proc.band_objects([column.id], lambda s: g.bbox(s)[1][2] > 15)
    assert proc.busy, "trim carries on until Enter"
    proc.finish_selection()
    kept = _kept(scene, slab)
    assert len(kept) == 2, "below and inside the slab stay"
    assert max(g.bbox(o.shape)[1][2] for o in kept) == pytest.approx(10)


def test_intersection_curves_cut_the_polysurface_they_lie_on(env):
    scene, _ctx, proc = env
    slab, column = _slab_and_column(scene)
    loops = [scene.add(c) for c in g.intersect_shapes(slab.shape,
                                                      column.shape)]
    assert len(loops) == 2
    proc.run("trim")
    for loop in loops:
        proc.click_object(loop.id)
    proc.finish_selection()
    proc.click_object(column.id, at=(4, 5, 9.5))
    proc.finish_selection()
    assert scene.get(slab.id) is not None
    parts = [o for o in scene.all()
             if o.kind == "surface" and o.id != slab.id]
    assert len(parts) == 2, "the part between the loops is gone"
    assert sorted(round(g.bbox(o.shape)[0][2], 3) for o in parts) == [0, 10]


def test_intersection_loops_punch_the_slab_where_clicked_inside(env):
    scene, _ctx, proc = env
    slab, column = _slab_and_column(scene)
    loops = [scene.add(c) for c in g.intersect_shapes(slab.shape,
                                                      column.shape)]
    proc.run("trim")
    for loop in loops:
        proc.click_object(loop.id)
    proc.finish_selection()
    proc.click_object(slab.id, at=(5, 5, 10))
    proc.finish_selection()
    (rest,) = [o for o in scene.all() if o.kind == "solid"]
    assert g.volume(rest.shape) == pytest.approx(96)
