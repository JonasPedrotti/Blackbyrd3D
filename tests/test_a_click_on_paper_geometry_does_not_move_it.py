"""A click on paper geometry picks it and leaves it where it is.

From the report: the frame drawn 2.5 mm inside a sheet's edge lost its
bottom when clicked a few times over. A hand trembling a pixel or two
through the click started a drag, and the drag, snapped, carried the
frame's grabbed corner onto the nearest snap that was not its own, the
paper border's, so its bottom lay on the border and was gone.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import Layout, PaperObject

W, H, INSET = 420.0, 297.0, 2.5


def _rect(m):
    return g.make_polyline([(m, m, 0.0), (W - m, m, 0.0),
                            (W - m, H - m, 0.0), (m, H - m, 0.0),
                            (m, m, 0.0)])


@pytest.fixture
def sheet(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.set_view_layout("single")
    w.resize(1400, 900)
    w.show()
    lay = Layout(name="Sheet", paper_w=W, paper_h=H)
    lay.objects.append(PaperObject(shape=_rect(0.0), name="Border"))
    lay.objects.append(PaperObject(shape=_rect(INSET), name="Frame"))
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    QApplication.processEvents()
    vp = w.active_viewport
    lv = vp.layout_view
    lv.fit()
    vp.grid_snap = False
    vp.snaps.enabled = True
    for key in vp.snaps.types:
        vp.snaps.types[key] = key == "end"
    yield vp, lv, lay
    w.processor.cancel()
    w.mark_saved()
    w.close()


def _trembling_click(vp, at: QPoint):
    QTest.mousePress(vp, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, at)
    for step in (QPoint(2, 1), QPoint(1, 2)):
        QTest.mouseMove(vp, at + step)
        QApplication.processEvents()
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier, at + QPoint(1, 2))
    QApplication.processEvents()


def test_a_trembling_click_on_the_frame_picks_it_and_leaves_it(sheet):
    vp, lv, lay = sheet
    frame = lay.objects[1]
    before = g.bbox(frame.shape)
    sx, sy = lv.paper_to_screen(INSET + 0.3, INSET + 0.3)
    for _ in range(3):
        _trembling_click(vp, QPoint(round(sx), round(sy)))
    assert lv.selected == [("object", frame)]
    after = g.bbox(frame.shape)
    assert [*after[0], *after[1]] == pytest.approx([*before[0], *before[1]])
