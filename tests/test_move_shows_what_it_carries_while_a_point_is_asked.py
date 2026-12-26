"""While a command waits for a point, a pane keeps the model's last frame
and only draws the rubber band over it. Move and Rotate carry the objects
themselves by a matrix rather than by a ghost, so a kept frame showed
them standing still until the click."""

import numpy as np
import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g


@pytest.fixture
def window():
    w = MainWindow()
    w.resize(900, 600)
    yield w
    w.mark_saved()
    w.close()


def _key(vp):
    return vp._scene_cache_key(np.eye(4), np.eye(4), 100, 100)


def test_a_carried_object_draws_afresh_each_frame(window):
    box = window.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    window.selection.set([box.id])
    window.processor.run("move")
    window.processor.provide((0.0, 0.0, 0.0))
    vp = window.viewport
    vp.point_mode = True
    vp._scene_cache_ok = True
    assert _key(vp) is not None
    window._on_mouse_world((5.0, 2.0, 0.0))
    assert window.selection.live_preview
    assert _key(vp) is None
    window.processor.cancel()


def test_where_it_was_picked_up_stays_as_grey_lines(window, monkeypatch):
    from types import SimpleNamespace

    from blackbyrd3d.ui import viewport as vp_mod
    vp = window.viewport
    vp.point_mode = True
    window.selection.live_preview = {"a": np.eye(4), "b": np.eye(4)}
    monkeypatch.setattr(vp, "_gpu", {
        "a": SimpleNamespace(line_count=12, thick_count=0, anchor=None),
        "b": SimpleNamespace(line_count=0, thick_count=0, anchor=None)})
    vp._carried_items = [SimpleNamespace(id="a"), SimpleNamespace(id="b")]
    drawn = []
    monkeypatch.setattr(vp, "_draw_edges", lambda gpu, mvp, color, width,
                        **kw: drawn.append((gpu, color)))
    vp._draw_carried_origins(np.eye(4), [])
    assert drawn == [(vp._gpu["a"], vp_mod.CARRIED_ORIGIN_COLOR)]
    vp.point_mode = False
    drawn.clear()
    vp._draw_carried_origins(np.eye(4), [])
    assert drawn == []
    window.selection.live_preview = None
