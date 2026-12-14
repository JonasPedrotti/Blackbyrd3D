"""On a sheet the pane's menu sets a detail's display mode, not the pane's.

Each detail draws in its own mode, so Shaded, Zebra and the rest of the
pane's modes changed nothing you could see on a sheet. There the menu offers
the modes a detail has, for the same detail the views turn, and the title
no longer names a mode the sheet does not show.
"""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DETAIL_MODES, DetailView, Layout


@pytest.fixture
def sheet():
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((0.0, 0.0, 0.0), 40.0, 30.0, 20.0))
    lay = Layout(name="Sheet1")
    for x in (20.0, 200.0):
        lay.details.append(DetailView(x=x, y=30.0, w=160.0, h=120.0,
                                      scale_denom=2.0,
                                      target=[20.0, 15.0, 10.0]))
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    lv = w.viewport.layout_view
    lv.entered_detail = None
    return w, lv, lay


def _actions(w, vp) -> dict:
    return {a.text(): a for a in w._viewport_menu(vp).actions()}


def test_the_menu_offers_the_detail_modes_on_a_sheet(sheet):
    w, _lv, _lay = sheet
    names = _actions(w, w.viewport)
    assert all(m in names for m in DETAIL_MODES)
    assert "Zebra" not in names and "Rendered" not in names


def test_with_no_detail_the_modes_have_nothing_to_set(sheet):
    w, _lv, _lay = sheet
    acts = _actions(w, w.viewport)
    assert not any(acts[m].isEnabled() for m in DETAIL_MODES)


def test_a_mode_picked_sets_the_detail_and_is_ticked(sheet):
    w, lv, lay = sheet
    det, other = lay.details
    lv.selected = [("detail", det)]
    pane_mode = w.viewport.display_mode
    _actions(w, w.viewport)["Shaded"].trigger()
    assert det.display_mode == "shaded"
    assert other.display_mode == "wireframe"
    assert w.viewport.display_mode == pane_mode
    acts = _actions(w, w.viewport)
    assert acts["Shaded"].isChecked()
    assert not acts["Technical"].isCheckable()


def test_the_detail_you_are_in_is_the_one_set(sheet):
    w, lv, lay = sheet
    det = lay.details[1]
    lv.entered_detail = det.id
    _actions(w, w.viewport)["Technical"].trigger()
    assert det.display_mode == "technical"


def test_setting_a_mode_is_one_undo_step(sheet):
    w, lv, lay = sheet
    det = lay.details[0]
    lv.entered_detail = det.id
    _actions(w, w.viewport)["Plaster"].trigger()
    w.history.undo()
    assert w.scene.layouts[0].details[0].display_mode == "wireframe"
    w.history.redo()
    assert w.scene.layouts[0].details[0].display_mode == "plaster"


def test_the_same_mode_adds_no_undo_step(sheet):
    w, lv, lay = sheet
    lv.entered_detail = lay.details[0].id
    steps = len(w.history._undo)
    _actions(w, w.viewport)["Wireframe"].trigger()
    assert len(w.history._undo) == steps


def test_hidden_lines_switch_in_technical_only(sheet):
    w, lv, lay = sheet
    det = lay.details[0]
    lv.entered_detail = det.id
    assert not _actions(w, w.viewport)["Hidden lines"].isEnabled()
    _actions(w, w.viewport)["Technical"].trigger()
    act = _actions(w, w.viewport)["Hidden lines"]
    assert act.isEnabled() and not act.isChecked()
    act.trigger()
    assert det.show_hidden
    assert _actions(w, w.viewport)["Hidden lines"].isChecked()
    _actions(w, w.viewport)["Hidden lines"].trigger()
    assert not det.show_hidden


def test_the_model_pane_still_offers_its_own_modes(sheet):
    w, _lv, _lay = sheet
    w.switch_space("model")
    acts = _actions(w, w.viewport)
    assert "Zebra" in acts and "Hidden" not in acts
    acts["Ghosted"].trigger()
    assert w.viewport.display_mode == "ghosted"


def test_a_sheet_title_names_no_display_mode(sheet):
    w, _lv, _lay = sheet
    assert w._viewport_title(w.viewport) == "Sheet1"


def test_display_settings_hide_the_pane_mode_on_a_sheet(sheet):
    from blackbyrd3d.ui.display_panel import DisplayPanel
    w, _lv, _lay = sheet
    panel = DisplayPanel(lambda: w.viewport)
    assert not panel.form.isRowVisible(panel.mode_box)
    w.switch_space("model")
    panel.refresh()
    assert panel.form.isRowVisible(panel.mode_box)
