"""A drawing opens on the view it was saved with: no glimpse of the origin
first, and undoview does not lead back there."""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.fileio.native import save_scene


@pytest.fixture
def window():
    w = MainWindow()
    w.resize(1200, 800)
    yield w
    w.mark_saved()
    w.close()


def _saved_away_from_the_origin(w, tmp_path) -> tuple[str, dict]:
    w.scene.add(g.make_box((500, 500, 0), 10, 10, 10))
    w.viewport.zoom_extents()
    w.viewport.camera.azimuth += 0.4
    w.store_view_settings()
    path = str(tmp_path / "away.byrd")
    save_scene(w.scene, path)
    return path, w.viewport.camera.state()


def test_undoview_after_opening_does_not_go_to_the_origin(window, tmp_path):
    path, saved = _saved_away_from_the_origin(window, tmp_path)
    window.viewport.camera.set_standard_view("top")
    window.viewport.note_view_change(now=0.0)
    window._open_path(path)
    window.viewport.note_view_change(now=100.0)
    assert window.viewport.camera.state() == saved
    assert not window.viewport.undo_view()


def test_the_panes_draw_nothing_but_background_while_it_opens(
        window, tmp_path, monkeypatch):
    path, _ = _saved_away_from_the_origin(window, tmp_path)
    seen = []
    real = window._import_showing_progress

    def spy(*a, **kw):
        seen.append([vp.paint_held for vp in window.all_viewports()])
        return real(*a, **kw)

    monkeypatch.setattr(window, "_import_showing_progress", spy)
    window._open_path(path)
    assert seen and all(all(held) for held in seen)
    assert not any(vp.paint_held for vp in window.all_viewports())


def test_the_card_stays_until_the_view_is_drawn(window, tmp_path,
                                                monkeypatch):
    """Otherwise the card went and the panes sat empty for a second or two
    while the drawing's first frame was built."""
    from blackbyrd3d.ui.progress_card import ProgressCard
    path, _ = _saved_away_from_the_origin(window, tmp_path)
    held_at_finish = []
    real = ProgressCard.finish

    def finish(card):
        held_at_finish.append(
            any(vp.paint_held for vp in window.all_viewports()))
        real(card)

    monkeypatch.setattr(ProgressCard, "finish", finish)
    window._open_path(path)
    assert held_at_finish == [False]
