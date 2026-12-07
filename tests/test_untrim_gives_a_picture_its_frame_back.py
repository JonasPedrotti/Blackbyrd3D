"""Untrim on a trimmed picture brings back the frame it was placed in.

A picture keeps its whole frame under any trim, so taking the trim off
gives back the image's full edge and size, pixels where they were.
"""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.picture import PictureShape
from blackbyrd3d.scripting import Document

FRAME = {"path": "", "origin": [0.0, 0.0, 0.0], "u": [20.0, 0.0, 0.0],
         "v": [0.0, 10.0, 0.0], "alpha": 1.0, "image_data": None}


def _square(x0, y0, x1, y1):
    return g.planar_face(g.make_polyline(
        [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)], closed=True))


def _trimmed(doc, region, name="Ortho"):
    picture = PictureShape(FRAME).with_region(region)
    return doc.add(picture, name=name)


def _picture(doc, name="Ortho"):
    return doc.get(name).shape


def test_untrim_brings_back_the_whole_frame():
    doc = Document()
    _trimmed(doc, _square(5, 2, 12, 8))
    assert _picture(doc).area() == pytest.approx(42.0)
    doc.run("untrim", ["Ortho", "", ""])
    picture = _picture(doc)
    assert not picture.trimmed
    assert picture.area() == pytest.approx(200.0)
    assert np.allclose(picture.plane["u"], (20, 0, 0))
    assert np.allclose(picture.plane["v"], (0, 10, 0))


def test_the_pixels_stay_where_they_were():
    doc = Document()
    before = PictureShape(FRAME)
    _trimmed(doc, _square(5, 2, 12, 8))
    doc.run("untrim", ["Ortho", "", ""])
    after = _picture(doc)
    assert np.allclose(after.vertices, before.vertices)
    assert np.allclose(after.uv, before.uv)


def test_untrim_is_one_undo_step():
    doc = Document()
    _trimmed(doc, _square(5, 2, 12, 8))
    doc.run("untrim", ["Ortho", "", ""])
    doc.history.undo()
    assert _picture(doc).trimmed
    assert _picture(doc).area() == pytest.approx(42.0)


def test_untrim_holes_keeps_the_cut_border():
    doc = Document()
    region = g.boolean_difference(_square(2, 1, 18, 9), _square(8, 4, 10, 6))
    _trimmed(doc, region)
    doc.run("untrimholes", ["Ortho", ""])
    assert _picture(doc).area() == pytest.approx(128.0)


def test_untrim_border_keeps_the_holes():
    doc = Document()
    region = g.boolean_difference(_square(2, 1, 18, 9), _square(8, 4, 10, 6))
    _trimmed(doc, region)
    doc.run("untrimborder", ["Ortho", ""])
    assert _picture(doc).area() == pytest.approx(196.0)


def test_untrim_all_takes_every_trim_off():
    doc = Document()
    region = g.boolean_difference(_square(2, 1, 18, 9), _square(8, 4, 10, 6))
    _trimmed(doc, region)
    doc.run("untrimall", ["Ortho", ""])
    assert not _picture(doc).trimmed
    assert _picture(doc).area() == pytest.approx(200.0)


def test_a_picture_with_no_trim_is_left_as_it_is():
    doc = Document()
    doc.add(PictureShape(FRAME), name="Ortho")
    messages = doc.run("untrim", ["Ortho", "", ""])
    assert any("not trimmed" in m for m in messages)
    assert _picture(doc).area() == pytest.approx(200.0)


# --- in the window: the ways a person picks it ------------------------------

from tests.test_pictures_can_be_split import window  # noqa: E402,F401


def _in_window(window):
    from PySide6.QtWidgets import QApplication
    obj = window.scene.add(
        PictureShape(FRAME).with_region(_square(5, 2, 12, 8)), name="Ortho")
    vp = window.viewport
    vp.resize(1000, 800)
    vp.camera.set_standard_view("top")
    vp.camera.target = np.array([10., 5., 0.])
    vp.camera.distance = 40.
    QApplication.processEvents()
    return obj


def _click(window, point):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    vp = window.viewport
    p = vp.camera.project(np.asarray([point], float), vp.width(), vp.height())[0]
    QTest.mouseClick(vp, Qt.MouseButton.LeftButton,
                     Qt.KeyboardModifier.NoModifier, QPoint(int(p[0]), int(p[1])))
    QApplication.processEvents()


def test_a_click_on_the_trim_border_untrims_at_once(window):
    obj = _in_window(window)
    window.processor.run("untrim")
    _click(window, (5, 5, 0))
    assert not window.scene.get(obj.id).shape.trimmed


def test_a_click_just_outside_the_trim_border_untrims_too(window):
    obj = _in_window(window)
    window.processor.run("untrim")
    _click(window, (4.8, 5, 0))
    assert not window.scene.get(obj.id).shape.trimmed


def test_a_picture_picked_beforehand_is_untrimmed_at_once(window):
    obj = _in_window(window)
    window.selection.set([obj.id])
    window.processor.run("untrim")
    assert not window.processor.busy
    assert not window.scene.get(obj.id).shape.trimmed
