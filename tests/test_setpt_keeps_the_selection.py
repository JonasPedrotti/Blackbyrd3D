"""After SetPt, what was picked or held is still picked or held."""

import pytest

from blackbyrd3d.core import geometry as g
from tests.test_setpt_reaches_held_solid_parts import (
    TOP, _edge_between, _face_with, _setpt)


def test_whole_objects_stay_selected(env):
    scene, selection, _history, _ctx, proc = env
    curve = scene.add(g.make_polyline([(0, 0, 1), (10, 5, 3), (20, 8, 7)]))
    selection.set([curve.id])

    assert proc.run("setpt")
    proc.provide((0.0, 0.0, 15.0))

    assert not proc.busy
    assert list(selection.ids) == [curve.id]


@pytest.mark.parametrize("held", ["face", "rim"])
def test_held_parts_stay_held_where_they_went(env, held):
    scene, selection, _history, _ctx, proc = env
    obj = scene.add(g.make_box((0, 0, 0), 10, 6, 10), name="Box")
    if held == "face":
        selection.toggle_subobject(obj.id, "face", _face_with(obj.shape, TOP))
    else:
        for i in range(4):
            selection.toggle_subobject(
                obj.id, "edge", _edge_between(obj.shape, TOP[i], TOP[(i + 1) % 4]))

    _setpt(proc, target=(0.0, 0.0, 15.0))

    shape = scene.get(obj.id).shape
    new_top = [(x, y, 15) for x, y, _z in TOP]
    if held == "face":
        expected = [(obj.id, "face", _face_with(shape, new_top))]
    else:
        expected = [(obj.id, "edge", _edge_between(shape, new_top[i],
                                                   new_top[(i + 1) % 4]))
                    for i in range(4)]
    assert sorted(selection.subobjects) == sorted(expected)
