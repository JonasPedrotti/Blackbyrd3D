"""A column trimmed flush with a slab's top is clicked by the outline it
leaves there: its walls are hidden inside the slab, the outline is not."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import viewport as vp_mod


@pytest.fixture
def view():
    scene = Scene()
    v = vp_mod.Viewport(scene, SelectionManager(scene))
    v.resize(800, 600)
    v.set_view("perspective")
    return v


def _pixel(view, point):
    x, y, _ = view._eye().project(np.array([point], float),
                                  view.width(), view.height())[0]
    return x, y


def test_the_outline_on_the_slab_picks_the_column(view):
    scene = view.scene
    slab = scene.add(g.make_box((0, 0, 9), 10, 10, 1), name="Slab")
    box = g.make_box((4, 4, 0), 2, 2, 10)
    caps = [i for i, f in enumerate(g.faces_of(box))
            if g.bbox(f)[1][2] - g.bbox(f)[0][2] < 1e-6]
    column = scene.add(g.remove_faces(box, caps), name="Column")
    view.zoom_extents()
    assert view.pick_objects(*_pixel(view, (5, 4, 10)))[0] == column.id
    assert view.pick_objects(*_pixel(view, (2, 2, 10)))[0] == slab.id
