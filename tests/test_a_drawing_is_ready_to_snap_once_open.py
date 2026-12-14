"""The snaps' preparation is done behind the opening card: a big drawing
stuttered for seconds once it came up, while every object was measured
for the first snap. The user would rather wait for the card."""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native
from blackbyrd3d.ui import progress_card


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setenv("BYRD3D_NO_RPC", "1")
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    w = MainWindow()
    yield w
    w.mark_saved()
    w.close()


def _drawing(tmp_path):
    scene = Scene()
    scene.add(geometry.make_box((0, 0, 0), 1, 1, 1))
    scene.add(geometry.make_line((0, 0, 0), (10, 0, 0)))
    path = str(tmp_path / "drawing.byrd")
    native.save_scene(scene, path)
    return path


def test_every_object_is_measured_before_the_card_goes(window, tmp_path,
                                                       monkeypatch):
    labels = []
    real = progress_card.ProgressCard.setLabelText
    monkeypatch.setattr(progress_card.ProgressCard, "setLabelText",
                        lambda self, text: (labels.append(text),
                                            real(self, text)))
    window._open_path(_drawing(tmp_path))
    assert "Preparing snaps…" in labels
    assert labels.index("Preparing snaps…") < labels.index(
        "Drawing the view…")
    for obj in window.scene.all():
        assert obj._bounds is not None and obj._bounds[0] is obj.shape
    assert window.viewport.snaps.warm_step(0.0)


def test_cancel_while_preparing_opens_the_drawing_unprepared(
        window, tmp_path, monkeypatch):
    """The drawing is in by then: Cancel stops the waiting, not the open."""
    monkeypatch.setattr(progress_card.ProgressCard, "wasCanceled",
                        lambda self: self.labelText() == "Preparing snaps…")
    window._open_path(_drawing(tmp_path))
    assert len(window.scene.all()) == 2
    assert window.ctx.current_path == str(tmp_path / "drawing.byrd")
