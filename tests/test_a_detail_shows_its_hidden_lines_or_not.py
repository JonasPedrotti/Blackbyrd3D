"""A detail's hidden lines go on and off from Properties.

A detail drawn as lines is either Hidden, with the edges behind the faces
dashed, or Technical, without them, and only the detailmode command could
tell the two apart. Properties now has a box for it, for the detail picked.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QCheckBox

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DetailView, Layout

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
                                  display_mode="shaded"))
    w.scene.layouts.append(lay)
    w.switch_space(lay.id)
    yield w, lay
    w.mark_saved()
    w.close()


def _pick(w, *details):
    w.viewport.layout_view.selected = [("detail", d) for d in details]
    w.viewport.layoutSelectionChanged.emit()


def _box(w) -> QCheckBox:
    box = w.properties.findChild(QCheckBox, "detail_hidden_lines")
    assert box is not None, "no hidden lines box on Properties"
    return box


def test_the_box_shows_for_one_detail(sheet):
    w, lay = sheet
    _pick(w, lay.details[0])
    assert not _box(w).isHidden()
    assert _box(w).isChecked() and _box(w).isEnabled()
    _pick(w, *lay.details)
    assert _box(w).isHidden()


def test_unticking_draws_it_technical_in_one_undo_step(sheet):
    w, lay = sheet
    det = lay.details[0]
    _pick(w, det)
    _box(w).click()
    assert det.display_mode == "technical"
    assert not _box(w).isChecked()
    _box(w).click()
    assert det.display_mode == "hidden"
    w.history.undo()
    assert w.scene.layouts[0].details[0].display_mode == "technical"


def test_a_shaded_detail_has_no_hidden_lines_to_offer(sheet):
    w, lay = sheet
    det = lay.details[1]
    _pick(w, det)
    assert not _box(w).isEnabled()
    _box(w).setChecked(True)
    w.properties._change_detail_hidden_lines(True)
    assert det.display_mode == "shaded"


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
