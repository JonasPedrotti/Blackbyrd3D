"""A move held to a line offers the point where that line passes through
a face as `int`: a part moved down through a slab can land on its top."""

import numpy as np

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SNAP_TYPES, SnapIndex

from tests.test_apparent_intersections import _look, _px, _vp


def _index(scene):
    idx = SnapIndex(scene)
    for t in SNAP_TYPES:
        idx.types[t] = t == "int"
    return idx


def _slab_and_line():
    scene = Scene()
    scene.add(g.make_box((-5.0, -5.0, 0.0), 10.0, 10.0, 1.0))
    base, axis = np.array([1.0, 2.0, 6.0]), np.array([0.0, 0.0, -1.0])
    return scene, base, axis


def test_the_line_snaps_where_it_meets_the_slab_top():
    scene, base, axis = _slab_and_line()
    vp = _vp(scene)
    _look(vp, "perspective")
    idx = _index(scene)
    px, py = _px(vp, (1.0, 2.0, 1.0))
    snap = idx.find(vp.camera, px, py, vp.width(), vp.height(),
                    along=(base, axis))
    assert snap is not None and snap[1] == "int"
    assert np.allclose(snap[0], (1.0, 2.0, 1.0), atol=1e-6)


def test_a_free_pick_offers_no_such_point():
    scene, _base, _axis = _slab_and_line()
    vp = _vp(scene)
    _look(vp, "perspective")
    idx = _index(scene)
    px, py = _px(vp, (1.0, 2.0, 1.0))
    assert idx.find(vp.camera, px, py, vp.width(), vp.height()) is None


def test_the_line_meets_both_faces_it_passes():
    from blackbyrd3d.core.snaps import _line_pierces
    scene = Scene()
    obj = scene.add(g.make_box((-5.0, -5.0, 0.0), 10.0, 10.0, 1.0))
    hits = _line_pierces(obj, np.array([1.0, 2.0, 6.0]),
                         np.array([0.0, 0.0, -1.0]))
    assert any(np.allclose(p, (1.0, 2.0, 1.0)) for p in hits)
    assert any(np.allclose(p, (1.0, 2.0, 0.0)) for p in hits)
