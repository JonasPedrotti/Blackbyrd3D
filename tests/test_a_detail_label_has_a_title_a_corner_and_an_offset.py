"""A detail's label: its scale can be left out, a line of text can stand
over it, and both stand in any of the frame's four corners, set in from it
by an offset, on the sheet, in the PDF and in the DXF alike. Each change in
Properties is one undo step."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDoubleSpinBox, QLineEdit

from blackbyrd3d.core.layout import (LABEL_HEIGHT, LABEL_PITCH, DetailView,
                                     detail_label_placed, layouts_from_json,
                                     layouts_to_json, Layout)
from tests.test_a_detail_is_set_up_in_properties import (_box, _pick,  # noqa: F401
                                                         sheet)

PITCH = LABEL_HEIGHT * LABEL_PITCH


def _detail(**extra):
    return DetailView(x=10, y=20, w=100, h=80, scale_denom=1.0, **extra)


def test_bottom_left_as_it_always_was():
    (line,) = detail_label_placed(_detail(), "m")
    assert line == ("1:1.000", 11.5, 21.5, "left")


def test_the_title_stands_on_the_line_over_the_scale():
    lines = detail_label_placed(_detail(label_title="Lageplan"), "m")
    assert [t for t, *_ in lines] == ["Lageplan", "1:1.000"]
    assert lines[0][2] == pytest.approx(lines[1][2] + PITCH)


@pytest.mark.parametrize("corner, x, first_y, align", [
    ("bottom-right", 110 - 4, 20 + 4 + PITCH, "right"),
    ("top-left", 10 + 4, 100 - 4 - LABEL_HEIGHT, "left"),
    ("top-right", 110 - 4, 100 - 4 - LABEL_HEIGHT, "right"),
])
def test_every_corner_and_its_offset(corner, x, first_y, align):
    lines = detail_label_placed(
        _detail(label_title="Plan", label_corner=corner, label_offset=4.0),
        "m")
    assert [(lx, a) for _t, lx, _y, a in lines] == [(x, align)] * 2
    assert lines[0][2] == pytest.approx(first_y)
    assert lines[1][2] == pytest.approx(first_y - PITCH)


def test_the_scale_can_go_and_the_title_stay():
    lines = detail_label_placed(
        _detail(label_title="Plan", show_label=False), "m")
    assert [t for t, *_ in lines] == ["Plan"]
    assert detail_label_placed(_detail(show_label=False), "m") == []


def test_a_saved_drawing_keeps_the_label():
    lay = Layout(name="S")
    lay.details.append(_detail(label_title="Plan", label_corner="top-right",
                               label_offset=3.0))
    (back,) = layouts_from_json(layouts_to_json([lay]))[0].details
    assert (back.label_title, back.label_corner, back.label_offset) == (
        "Plan", "top-right", 3.0)


def test_properties_set_text_corner_and_offset(sheet):
    w, lay = sheet
    det = lay.details[0]
    _pick(w, det)
    title = w.properties.findChild(QLineEdit, "detail_title")
    corner = w.properties.detail_corner
    offset = w.properties.findChild(QDoubleSpinBox, "detail_offset")
    assert not title.isHidden() and not corner.isHidden()
    title.setText("Lageplan")
    title.editingFinished.emit()
    assert det.label_title == "Lageplan"
    QTest.mouseClick(corner, Qt.MouseButton.LeftButton,
                     pos=QPoint(corner.width() - 2, 2))
    assert det.label_corner == "top-right"
    assert corner.corner() == "top-right"
    offset.setValue(5.0)
    assert det.label_offset == 5.0
    w.history.undo()
    det = w.scene.layouts[0].details[0]
    assert det.label_offset == 1.5 and det.label_corner == "top-right"


def test_the_scale_box_hides_the_scale(sheet):
    w, lay = sheet
    _pick(w, lay.details[0])
    _box(w, "detail_label").click()
    det = w.scene.layouts[0].details[0]
    assert not det.show_label


def test_the_dxf_writes_title_and_scale_right_aligned(sheet, tmp_path):
    import ezdxf
    from blackbyrd3d.fileio.dxf import export_layout_dxf
    w, lay = sheet
    det = lay.details[0]
    det.label_title, det.label_corner = "Lageplan", "bottom-right"
    del lay.details[1:]       # a shaded one renders through GL, not here
    export_layout_dxf(w, lay, str(tmp_path / "s.dxf"))
    texts = {t.dxf.text: t for t in
             ezdxf.readfile(str(tmp_path / "s.dxf")).modelspace()
             .query("TEXT")}
    assert "Lageplan" in texts
    assert texts["Lageplan"].dxf.halign == 2          # right
    assert texts["Lageplan"].dxf.align_point[0] == pytest.approx(
        det.x + det.w - det.label_offset)


def test_the_size_sets_the_lettering_and_the_line_spacing():
    lines = detail_label_placed(
        _detail(label_title="Plan", label_corner="top-left",
                label_offset=2.0, label_height=5.0), "m")
    assert lines[0][2] == pytest.approx(100 - 2.0 - 5.0)
    assert lines[1][2] == pytest.approx(lines[0][2] - 5.0 * LABEL_PITCH)


def _white_pixels(background: bool) -> int:
    from PySide6.QtGui import QColor, QImage, QPainter
    from blackbyrd3d.ui.annot_paint import draw_detail_label
    k = 10.0
    img = QImage(1200, 1100, QImage.Format.Format_RGB32)
    img.fill(QColor(0, 0, 0))
    painter = QPainter(img)
    draw_detail_label(painter, lambda x, y: (x * k, (110 - y) * k), k,
                      _detail(label_title="Plan",
                              label_background=background), "m")
    painter.end()
    return sum(img.pixelColor(x, y).red() == 255
               for x in range(100, 400, 3) for y in range(700, 1100, 3))


def test_a_white_background_is_painted_behind_the_label(_qapp):
    assert _white_pixels(False) == 0
    assert _white_pixels(True) > 100


def test_properties_set_size_and_background(sheet):
    w, lay = sheet
    _pick(w, lay.details[0])
    size = w.properties.findChild(QDoubleSpinBox, "detail_label_size")
    assert size is not None and not size.isHidden()
    assert size.value() == pytest.approx(LABEL_HEIGHT)
    size.setValue(4.0)
    det = w.scene.layouts[0].details[0]
    assert det.label_height == 4.0
    _box(w, "detail_label_background").click()
    assert det.label_background
