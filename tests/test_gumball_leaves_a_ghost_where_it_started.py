"""A gumball drag leaves the outlines of what it carries where it began,
until the drag ends."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from tests.test_gumball import _begin, _vp


def test_outlines_stay_at_the_start_while_dragging():
    vp, scene, sel = _vp()
    box = scene.add(g.make_box((-2, -2, -2), 4, 4, 4))
    sel.set([box.id])
    _begin(vp, "move", 2)
    assert vp._origin_segments() is None        # nothing moved yet
    vp.gumball.apply_scalar(10.0)
    segs = vp._origin_segments()
    assert segs is not None and len(segs)
    assert segs[:, 2].min() == pytest.approx(-2)
    assert segs[:, 2].max() == pytest.approx(2)
    vp.gumball.end_drag()
    assert vp._origin_segments() is None


def test_no_ghost_after_a_cancelled_drag():
    vp, scene, sel = _vp()
    box = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    sel.set([box.id])
    _begin(vp, "move", 0)
    vp.gumball.apply_scalar(5.0)
    assert vp._origin_segments() is not None
    vp.gumball.cancel_drag()
    assert vp._origin_segments() is None
    assert np.allclose(g.bbox(scene.get(box.id).shape)[0], (0, 0, 0), atol=1e-6)
