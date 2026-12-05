"""A preview mesh lying on a point cloud is pulled forward by half a point's
slope, so tilting the view does not hand more of it to the cloud's squares."""

import numpy as np
import pytest

from blackbyrd3d.app import MainWindow


@pytest.fixture
def vp():
    win = MainWindow()
    yield win.viewport
    win.mark_saved()
    win.close()


@pytest.fixture
def offsets(monkeypatch, vp):
    from blackbyrd3d.ui import viewport as module

    calls = []
    for name in ("glBindVertexArray", "glDrawArrays", "glDepthMask",
                 "glEnable", "glDisable"):
        monkeypatch.setattr(module.GL, name, lambda *args: None)
    monkeypatch.setattr(module.GL, "glPolygonOffset",
                        lambda *args: calls.append(args))

    class Preview:
        vao = 1

        def update(self, pts):
            pass

    monkeypatch.setattr(vp, "_preview", Preview())
    monkeypatch.setattr(vp, "_set_line_uniforms", lambda *args: None)
    monkeypatch.setattr(vp, "_frame_anchor", np.zeros(3))
    monkeypatch.setattr(vp, "space", "model")
    tris = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float)

    def draw():
        calls.clear()
        vp._draw_overlay(np.eye(4, dtype=np.float32),
                         (tris, np.zeros((0, 3)), np.zeros((0, 3))),
                         (1.0, 0.0, 1.0))
        return list(calls)

    return draw


def test_without_a_cloud_the_preview_keeps_its_depth(vp, offsets):
    vp._clouds_in_frame = False
    assert offsets() == []


def test_with_a_cloud_the_preview_comes_forward_by_half_a_point(vp, offsets):
    vp._clouds_in_frame = True
    vp.point_size = 4.0
    assert offsets() == [(-2.0, -1.0)]
