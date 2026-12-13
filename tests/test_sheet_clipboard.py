"""Ctrl+C and Ctrl+V on a sheet.

Copy and paste only knew about model objects, so on bare paper Ctrl+C either
did nothing or quietly took a model selection left over from before, and there
was no way to carry a title block from one sheet to the next.

The two halves ask different questions, and that is deliberate. Copy asks
where you are, because a sheet has two things on it that could be meant.
Paste asks the clipboard, because what it is holding is not in doubt — only
where to put it, and there is one answer to that.
"""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import (DetailView, Layout, PaperObject,
                                      TextNote, paper_object_bounds)

DET = {"x": 20.0, "y": 30.0, "w": 160.0, "h": 120.0,
       "scale_denom": 2.0, "target": [0.0, 0.0, 0.0]}


def _layout(name: str) -> Layout:
    lay = Layout(name=name)
    lay.details.append(DetailView(**DET))
    lay.objects.append(PaperObject(
        shape=g.make_line((10.0, 10.0, 0.0), (90.0, 10.0, 0.0)), name="Rule"))
    lay.notes.append(TextNote(x=50.0, y=200.0, text="SECTION A-A"))
    return lay


@pytest.fixture
def sheets():
    """Two sheets, so that pasting somewhere else can be asked about."""
    w = MainWindow()
    w.resize(1200, 800)
    box = w.scene.add(g.make_box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0))
    one, two = _layout("Sheet1"), _layout("Sheet2")
    two.objects.clear()
    two.notes.clear()
    two.details.clear()
    w.scene.layouts += [one, two]
    w.switch_space(one.id)
    lv = w.viewport.layout_view
    lv.fit()
    lv._fitted_for = one.id
    lv.entered_detail = None
    said: list = []
    w.ctx.add_echo_listener(said.append)
    return w, lv, one, two, box, said


# -- copying what is on the sheet ----------------------------------------------

def test_copy_takes_the_sheet_pick_not_the_model_one(sheets):
    w, lv, one, _two, box, _said = sheets
    w.selection.set([box.id])            # left over from the model window
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    w._paste()
    assert len(one.objects) == 2
    assert len(w.scene.all()) == 1


def test_pasting_puts_the_item_back_on_the_sheet(sheets):
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    w._paste()
    first, second = one.objects
    assert second.id != first.id
    assert second.name == first.name
    assert paper_object_bounds(second) == pytest.approx(
        paper_object_bounds(first))


def test_pasting_twice_makes_two_of_it(sheets):
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    w._paste()
    w._paste()
    assert len(one.objects) == 3
    assert len({o.id for o in one.objects}) == 3


def test_what_is_pasted_is_what_is_picked_afterwards(sheets):
    """So it can be moved into place at once, and so you can see it landed
    on top of what it was copied from."""
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    w._paste()
    assert lv.selected == [("object", one.objects[1])]


def test_everything_picked_travels_together(sheets):
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0]), ("note", one.notes[0]),
                   ("detail", one.details[0])]
    w._copy_selected()
    w._paste()
    assert (len(one.objects), len(one.notes), len(one.details)) == (2, 2, 2)


# -- and onto another sheet ----------------------------------------------------

def test_a_title_block_can_be_carried_to_the_next_sheet(sheets):
    w, lv, one, two, _box, _said = sheets
    lv.selected = [("object", one.objects[0]), ("note", one.notes[0])]
    w._copy_selected()
    w.switch_space(two.id)
    w.viewport.layout_view.entered_detail = None
    w._paste()
    assert len(two.objects) == 1
    assert len(two.notes) == 1
    assert len(one.objects) == 1         # the sheet it came from is untouched


def test_a_pasted_frame_keeps_its_scale_and_looks_where_it_looked(sheets):
    w, lv, one, two, _box, _said = sheets
    lv.selected = [("detail", one.details[0])]
    w._copy_selected()
    w.switch_space(two.id)
    w.viewport.layout_view.entered_detail = None
    w._paste()
    src, dup = one.details[0], two.details[0]
    assert dup.scale_denom == src.scale_denom
    assert dup.target == src.target
    assert dup.target is not src.target  # a shared list would swing both
    assert dup.id != src.id


def test_the_clipboard_survives_the_original_being_deleted(sheets):
    """It holds a copy, not a way back to the thing copied."""
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    lv.selected = [("object", one.objects[0])]
    lv.delete_selected()
    assert one.objects == []
    w._paste()
    assert len(one.objects) == 1
    assert one.objects[0].name == "Rule"


def test_pasting_on_a_sheet_can_be_undone(sheets):
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    w._paste()
    assert len(one.objects) == 2
    w.history.undo()
    assert len(w.scene.layouts[0].objects) == 1


# -- the two spaces stay apart -------------------------------------------------

def test_copy_in_a_detail_takes_the_model_object(sheets):
    w, lv, one, _two, box, _said = sheets
    lv.entered_detail = one.details[0].id
    w.selection.set([box.id])
    w._copy_selected()
    w._paste()
    assert len(w.scene.all()) == 2
    assert len(one.objects) == 1         # nothing landed on the paper


def test_model_objects_pasted_from_a_sheet_go_to_the_model_and_say_so(sheets):
    """Otherwise they arrive somewhere you cannot see from bare paper, and
    the paste looks like it did nothing."""
    w, _lv, one, _two, box, said = sheets
    w.viewport.set_space("model")
    w.selection.set([box.id])
    w._copy_selected()
    w.switch_space(one.id)
    w.viewport.layout_view.entered_detail = None
    w._paste()
    assert len(w.scene.all()) == 2
    assert len(one.objects) == 1
    assert "model" in said[-1].lower()


def test_sheet_items_pasted_in_the_model_say_where_they_can_go(sheets):
    w, lv, one, _two, _box, said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    w.viewport.set_space("model")
    w._paste()
    assert len(w.scene.all()) == 1       # nothing became a model object
    assert len(one.objects) == 1
    assert "sheet" in said[-1].lower()


def test_copying_nothing_leaves_the_clipboard_alone(sheets):
    w, lv, one, _two, _box, _said = sheets
    lv.selected = [("object", one.objects[0])]
    w._copy_selected()
    lv.selected = []
    w._copy_selected()                   # nothing picked: not a way to empty it
    w._paste()
    assert len(one.objects) == 2


# -- flat model geometry pasted onto a sheet ------------------------------------

def test_flat_curves_copied_in_the_model_land_on_the_sheet(sheets):
    """At the paper's lower left corner, not wherever they lay in the
    model, which may be far off the paper."""
    w, _lv, one, _two, _box, said = sheets
    w.viewport.set_space("model")
    line = w.scene.add(g.make_line((5000.0, 3000.0, 7.0),
                                   (5040.0, 3020.0, 7.0)))
    w.selection.set([line.id])
    w._cut_selected()
    w.switch_space(one.id)
    w.viewport.layout_view.entered_detail = None
    w._paste()
    assert line.id not in w.scene.objects
    assert len(one.objects) == 2
    lo, hi = g.bbox(one.objects[-1].shape)
    assert lo == pytest.approx((0.0, 0.0, 0.0), abs=1e-6)
    assert hi == pytest.approx((40.0, 20.0, 0.0),
                               abs=1e-6)
    assert w.viewport.layout_view.selected == [("object", one.objects[-1])]
    assert one.name in said[-1]
    w.history.undo()
    assert len(w.scene.layouts[0].objects) == 1


def test_a_copy_holding_a_solid_still_goes_to_the_model(sheets):
    w, _lv, one, _two, box, _said = sheets
    w.viewport.set_space("model")
    line = w.scene.add(g.make_line((0.0, 0.0, 0.0), (10.0, 0.0, 0.0)))
    w.selection.set([box.id, line.id])
    w._copy_selected()
    w.switch_space(one.id)
    w.viewport.layout_view.entered_detail = None
    w._paste()
    assert len(w.scene.all()) == 4
    assert len(one.objects) == 1


def test_level_text_becomes_the_sheets_own_text(sheets):
    """Not the outlines of its letters: those are thousands of polylines a
    line of text, unfilled, and cannot be edited as text."""
    from blackbyrd3d.core.text_object import TextShape
    w, _lv, one, _two, _box, _said = sheets
    w.viewport.set_space("model")
    text = w.scene.add(TextShape("PLAN", 5.0, origin=(800.0, 600.0, 0.0)))
    turned = w.scene.add(g.rotate(TextShape("SIDE", 5.0), (0, 0, 0),
                                  (0, 0, 1), 90.0))
    w.selection.set([text.id, turned.id])
    w._copy_selected()
    w.switch_space(one.id)
    w.viewport.layout_view.entered_detail = None
    notes_before = len(one.notes)
    w._paste()
    note = one.notes[-1]
    assert len(one.notes) == notes_before + 1
    assert (note.text, note.height) == ("PLAN", 5.0)
    assert note.x > 0.0 and note.y > 0.0
    # turned text stays geometry, where it reads as it did
    assert len(one.objects) == 2
    assert isinstance(one.objects[-1].shape, TextShape)
