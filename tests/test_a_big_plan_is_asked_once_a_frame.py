"""What every pane worked out again on every frame over a plan of sixteen
thousand curves, and now looks up."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.core.tessellate import span_along
from blackbyrd3d.ui.gumball import DASH0, DASH_PERIOD, Gumball


@pytest.fixture
def scene():
    s = Scene()
    for i in range(4):
        s.add(g.make_line((i, -2 * i, 3), (i + 10, 5, 7 + i)), name=f"L{i}")
    return s


def _names(objs):
    return [o.name for o in objs]


def test_only_what_carries_text_is_named(scene):
    assert scene.shown_with_text() == []
    one = scene.all()[2]
    scene.update(one.id, user_text={"CAM": "Path"})
    assert _names(scene.shown_with_text()) == ["L2"]
    scene.update(one.id, visible=False)
    assert scene.shown_with_text() == []
    scene.update(one.id, visible=True, user_text=None)
    assert scene.shown_with_text() == []


def test_it_follows_a_delete_and_a_new_object(scene):
    ids = [o.id for o in scene.all()]
    scene.update(ids[0], user_text={"a": "b"})
    assert _names(scene.shown_with_text()) == ["L0"]
    scene.remove(ids[0])
    assert scene.shown_with_text() == []
    new = scene.add(g.make_line((0, 0, 0), (1, 0, 0)), name="New")
    scene.update(new.id, user_text={"a": "b"})
    assert _names(scene.shown_with_text()) == ["New"]


def test_drawable_objects_follow_layers_and_offers(scene):
    a, b, c, d = scene.all()
    layer = scene.layers.create("Off", (1, 0, 0))
    scene.update(a.id, layer_id=layer.id)
    scene.update(b.id, visible=False)
    scene.layers.set_visible(layer.id, False)
    assert _names(scene.drawable_objects()) == ["L2", "L3"]
    scene.showing_only = frozenset({b.id})
    assert _names(scene.drawable_objects()) == ["L1", "L2", "L3"]


class _Pane:
    def __init__(self, scene):
        self.scene, self.selection = scene, SelectionManager(scene)


@pytest.mark.parametrize("axes", (
    np.eye(3)[[0, 2, 1]], np.eye(3)[[1, 2, 0]],
    -np.eye(3)[[2, 0, 1]], np.diag([1.0, -1.0, 1.0])))
def test_the_side_views_measure_as_the_meshes_do(scene, axes):
    pane = _Pane(scene)
    pane.selection.set([o.id for o in scene.all()])
    bar = Gumball.__new__(Gumball)
    bar.vp, bar._spans = pane, {}
    ((lo, hi),) = bar._objects_span(axes)
    want = span_along([o.mesh for o in scene.all()], axes)
    assert np.allclose(lo, want[0], atol=1e-4)
    assert np.allclose(hi, want[1], atol=1e-4)


def test_the_dashes_back_to_the_scale_box_stand_where_they_did():
    drawn = []
    bar = Gumball.__new__(Gumball)
    bar._lines = lambda _mvp, pts, _color, _w: drawn.append(pts)
    anchor, axis, s, reach = np.array([5.0, 6.0, 7.0]), np.array([0, 1.0, 0]), 2.0, 3.0
    bar._leader(None, anchor, axis, s, reach, None)
    run = reach - DASH0 - 0.06
    n = round(run / DASH_PERIOD)
    want = []
    for k in range(n):
        t0 = DASH0 + run * (k / n)
        want += [anchor - axis * t0 * s,
                 anchor - axis * (t0 + run * 0.55 / n) * s]
    assert np.allclose(drawn[0], want)
