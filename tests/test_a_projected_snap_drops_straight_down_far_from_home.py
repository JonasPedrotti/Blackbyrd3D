"""With Project on, the faint line from a snap down to where the point lands
runs straight down, also at survey coordinates: rounded to float32 before
it was moved to the view's origin, its foot strayed half a metre sideways
and showed in Top as a slanted line."""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g

FAR = (683868.2817, 5140946.4857, 1404.0)


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.set_view_layout("single")
    w.resize(800, 600)
    w.show()
    vp = w.viewport
    vp.grabFramebuffer()
    if not (vp.isValid() and getattr(vp, "_mesh_prog", 0)):
        w.mark_saved()
        w.close()
        pytest.skip("no GL 3.3 to draw with here (CI runs offscreen)")
    yield w, vp
    w.mark_saved()
    w.close()


def test_the_drop_line_runs_straight_down(window):
    w, vp = window
    w.scene.units = "m"
    w.scene.add(g.make_line(FAR, (FAR[0] + 5, FAR[1] + 1, FAR[2])))
    vp.set_view("top")
    vp.zoom_extents()
    vp.snaps.project_enabled = True
    vp.snaps.project_z = 0.0
    vp.point_mode = True
    vp._marked_snap = lambda: (FAR, "end")
    drawn = []
    update = vp._preview.update
    vp._preview.update = lambda pts, *a, **k: (
        drawn.append(np.array(pts, float)), update(pts, *a, **k))[1]
    vp.grabFramebuffer()
    drops = [p for p in drawn if p.shape == (2, 3)
             and abs(p[0, 2] - p[1, 2]) > 1000]
    assert drops, "the line down to the Project height is drawn"
    for p in drops:
        assert np.abs(p[0, :2] - p[1, :2]).max() < 1e-3
