"""A detail picked on the sheet is set up in Properties.

How it draws the model (what detailmode sets), whether its border and its
scale label show (detailborder and a switch no command had), each in one
undo step. Only for one detail: with several picked the rows go away.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QCheckBox, QComboBox

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DETAIL_MODES, DetailView, Layout

FRAME = {"x": 10.0, "y": 10.0, "w": 150.0, "h": 100.0,
         "scale_denom": 2.0, "target": [20.0, 15.0, 0.0]}


@pytest.fixture
def sheet():
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((0.0, 0.0, 0.0), 40.0, 30.0, 20.0))
    lay = Layout(name="Sheet1")
    lay.details.append(DetailView(**FRAME, display_mode="hidden"))
    lay.details.append(DetailView(**{**FRAME, "x": 200.0},
                                  display_mode="shaded", show_border=False))
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    yield w, lay
    w.mark_saved()
    w.close()


def _pick(w, *details):
    w.viewport.layout_view.selected = [("detail", d) for d in details]
    w.viewport.layoutSelectionChanged.emit()


def _mode(w) -> QComboBox:
    combo = w.properties.findChild(QComboBox, "detail_mode")
    assert combo is not None, "no display box on Properties"
    return combo


def _box(w, name) -> QCheckBox:
    box = w.properties.findChild(QCheckBox, name)
    assert box is not None, f"no {name} box on Properties"
    return box


def test_the_rows_show_what_the_picked_detail_has(sheet):
    w, lay = sheet
    _pick(w, lay.details[0])
    assert not _mode(w).isHidden()
    assert _mode(w).currentText() == "Technical"
    assert _box(w, "detail_hidden_lines").isChecked()
    assert _box(w, "detail_border").isChecked()
    assert _box(w, "detail_label").isChecked()
    _pick(w, lay.details[1])
    assert _mode(w).currentText() == "Shaded"
    assert not _box(w, "detail_border").isChecked()


def test_the_rows_go_away_for_several_details(sheet):
    w, lay = sheet
    _pick(w, *lay.details)
    assert _mode(w).isHidden()
    assert w.properties.detail_show_row.isHidden()
    assert w.properties.detail_head_label.isHidden()


def test_every_mode_detailmode_knows_is_offered(sheet):
    w, lay = sheet
    _pick(w, lay.details[0])
    combo = _mode(w)
    assert [combo.itemText(i) for i in range(combo.count())] == \
        list(DETAIL_MODES)


def test_picking_a_mode_draws_it_so_in_one_undo_step(sheet):
    w, lay = sheet
    det = lay.details[0]
    _pick(w, det)
    _mode(w).setCurrentText("Technical")
    assert det.display_mode == "technical"
    _mode(w).setCurrentText("PlasterColor")
    assert det.display_mode == "plastercolor"
    w.history.undo()
    assert w.scene.layouts[0].details[0].display_mode == "technical"


def test_border_and_label_switch_in_one_undo_step_each(sheet):
    w, lay = sheet
    det = lay.details[0]
    _pick(w, det)
    _box(w, "detail_border").click()
    assert det.show_border is False
    _box(w, "detail_label").click()
    assert det.show_label is False
    w.history.undo()
    det = w.scene.layouts[0].details[0]
    assert det.show_label is True and det.show_border is False


def test_hidden_is_no_mode_but_a_switch_of_technical(sheet):
    w, lay = sheet
    det = lay.details[0]
    assert (det.display_mode, det.show_hidden) == ("technical", True)
    assert "Hidden" not in DETAIL_MODES
    _pick(w, det)
    box = _box(w, "detail_hidden_lines")
    assert box.isEnabled()
    box.click()
    assert det.show_hidden is False and not det.dashes_hidden
    w.history.undo()
    det = w.scene.layouts[0].details[0]
    assert det.show_hidden is True and det.dashes_hidden
    _pick(w, det)
    _mode(w).setCurrentText("Wireframe")
    assert not _box(w, "detail_hidden_lines").isEnabled()
    assert det.show_hidden and not det.dashes_hidden


def test_a_saved_hidden_detail_opens_as_technical_with_hidden_lines():
    from blackbyrd3d.core.layout import layouts_from_json, layouts_to_json
    lay = Layout(name="Sheet1")
    lay.details.append(DetailView(**FRAME))
    data = layouts_to_json([lay])
    data[0]["details"][0]["display_mode"] = "hidden"
    del data[0]["details"][0]["show_hidden"]
    det = layouts_from_json(data)[0].details[0]
    assert (det.display_mode, det.show_hidden) == ("technical", True)


def test_the_detail_rows_stand_in_three_sections(sheet):
    w, lay = sheet
    panel = w.properties
    _pick(w, lay.details[0])
    for head in (panel.detail_head_view, panel.detail_head_label,
                 panel.detail_head_visibility):
        assert not head.isHidden()
    assert panel.measure_label.isHidden(), "the header has the frame size"


def test_a_detail_offers_no_name_or_colour(sheet):
    """Neither does anything to a detail, which shows the model in the
    model's own colours."""
    w, lay = sheet
    panel = w.properties
    for picks in ([lay.details[0]], lay.details):
        _pick(w, *picks)
        assert panel.name_edit.isHidden() and panel.color_widget.isHidden()
    w.switch_space("model")
    panel.refresh()
    assert not panel.name_edit.isHidden()
