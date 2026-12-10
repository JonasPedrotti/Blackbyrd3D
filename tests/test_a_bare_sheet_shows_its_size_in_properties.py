"""On a sheet with nothing picked, Properties edits the sheet itself.

Name, layer and colour belong to a model object and said nothing for an
open sheet, which has a width, a height and a margin instead, typed in the
units the sheet is read in.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.layout import DetailView, Layout
from blackbyrd3d.utils.units import parse_length


@pytest.fixture
def sheet():
    w = MainWindow()
    w.resize(1200, 800)
    lay = Layout(name="Sheet1", paper_w=420.0, paper_h=297.0, margin=10.0)
    lay.details.append(DetailView(x=10, y=10, w=100, h=80))
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    w.properties.refresh()
    yield w, lay
    w.mark_saved()
    w.close()


def _edit(w, field) -> QLineEdit:
    edit = w.properties.findChild(QLineEdit, f"sheet_{field}")
    assert edit is not None, f"no {field} on Properties"
    return edit


def _type(w, field, text):
    edit = _edit(w, field)
    edit.setText(text)
    edit.editingFinished.emit()


def test_a_bare_sheet_shows_its_size_and_no_name_layer_or_colour(sheet):
    w, _lay = sheet
    panel = w.properties
    assert panel.name_edit.isHidden()
    assert panel.layer_combo.isHidden()
    assert panel.color_widget.isHidden()
    assert panel.measure_label.isHidden()
    read = {f: parse_length(_edit(w, f).text(), "mm")
            for f in ("paper_w", "paper_h", "margin")}
    assert read == {"paper_w": 420.0, "paper_h": 297.0, "margin": 10.0}
    assert not _edit(w, "paper_w").isHidden()


def test_typing_a_size_changes_the_sheet_in_one_undo_step(sheet):
    w, lay = sheet
    _type(w, "paper_w", "594")
    _type(w, "margin", "15")
    assert (lay.paper_w, lay.margin) == pytest.approx((594.0, 15.0))
    w.history.undo()
    assert w.scene.layouts[0].margin == pytest.approx(10.0)
    assert w.scene.layouts[0].paper_w == pytest.approx(594.0)


def test_what_is_no_size_puts_back_what_was_there(sheet):
    w, lay = sheet
    for field, text in (("paper_w", "wide"), ("paper_h", "0"),
                        ("margin", "200")):
        _type(w, field, text)
    assert (lay.paper_w, lay.paper_h, lay.margin) == (420.0, 297.0, 10.0)
    assert parse_length(_edit(w, "margin").text(), "mm") == 10.0


def test_a_pick_or_the_model_leaves_the_size_out(sheet):
    w, lay = sheet
    lv = w.viewport.layout_view
    row = w.properties.sheet_size_row
    lv.selected = [("detail", lay.details[0])]
    w.viewport.layoutSelectionChanged.emit()
    assert row.isHidden() and _paper(w).isHidden()
    lv.selected = []
    w.viewport.layoutSelectionChanged.emit()
    assert not row.isHidden()
    w.switch_space("model")
    w.properties.refresh()
    assert row.isHidden()
    assert not w.properties.name_edit.isHidden()


def test_an_inch_sheet_is_typed_in_inches(sheet):
    w, lay = sheet
    w.scene.units = "in"
    w.properties.refresh()
    assert parse_length(_edit(w, "paper_h").text(), "in") \
        == pytest.approx(297.0 / 25.4, abs=1e-3)
    _type(w, "paper_h", "11")
    assert lay.paper_h == pytest.approx(279.4)


def _paper(w) -> QComboBox:
    combo = w.properties.findChild(QComboBox, "sheet_paper")
    assert combo is not None, "no paper on Properties"
    return combo


def test_the_paper_is_named_until_a_size_is_typed(sheet):
    w, lay = sheet
    assert _paper(w).currentText() == "A3"
    _type(w, "paper_w", "500")
    assert _paper(w).currentText() == "Custom"


def test_picking_a_paper_keeps_the_sheet_turned_as_it_was(sheet):
    w, lay = sheet
    combo = _paper(w)
    combo.setCurrentText("A2")
    combo.activated.emit(combo.currentIndex())
    assert (lay.paper_w, lay.paper_h) == (594.0, 420.0)
    _type(w, "paper_w", "420")
    _type(w, "paper_h", "594")
    combo.setCurrentText("A4")
    combo.activated.emit(combo.currentIndex())
    assert (lay.paper_w, lay.paper_h) == (210.0, 297.0)


def test_the_margin_is_snapped_to(sheet):
    w, lay = sheet
    snaps = w.viewport.layout_view._snaps()
    snaps.sync()
    edges = [k for k in snaps._objects if k.startswith("__margin_edge")]
    assert len(edges) == 4
    lay.margin = 0.0
    snaps.sync()
    assert not [k for k in snaps._objects if k.startswith("__margin_edge")]
