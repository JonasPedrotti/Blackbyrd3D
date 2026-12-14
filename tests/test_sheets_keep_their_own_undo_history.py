"""Undo on a sheet takes back what was done on the paper, undo in a model
view what was done to the model, neither reaching into the other."""

from blackbyrd3d.core.history import History, ScopedHistory
from blackbyrd3d.core.layout import Layout
from blackbyrd3d.core.scene import Scene


def _history():
    scene = Scene()
    where = {"scope": "model"}
    return scene, where, History(scene, scope_of=lambda: where["scope"])


def test_undo_on_a_sheet_leaves_the_model_alone():
    scene, where, history = _history()
    history.checkpoint("units")
    scene.units = "cm"
    where["scope"] = "paper"
    history.checkpoint("new sheet")
    scene.layouts.append(Layout(name="A"))
    where["scope"] = "model"
    history.checkpoint("units")
    scene.units = "m"

    where["scope"] = "paper"
    assert history.undo() == "new sheet"
    assert scene.layouts == [] and scene.units == "m"
    assert history.undo() is None and scene.units == "m"

    where["scope"] = "model"
    assert history.undo() == "units"
    assert scene.units == "cm"
    history.undo()
    assert scene.units == "mm"

    where["scope"] = "paper"
    assert history.redo() == "new sheet"
    assert [lay.name for lay in scene.layouts] == ["A"]
    assert scene.units == "mm"


def test_undo_in_the_model_keeps_the_sheets():
    scene, where, history = _history()
    where["scope"] = "paper"
    history.checkpoint("new sheet")
    scene.layouts.append(Layout(name="A"))
    where["scope"] = "model"
    history.checkpoint("units")
    scene.units = "cm"
    where["scope"] = "paper"
    history.checkpoint("rename sheet")
    scene.layouts[0].name = "B"

    where["scope"] = "model"
    history.undo()
    assert scene.units == "mm"
    assert [lay.name for lay in scene.layouts] == ["B"]


def test_inside_a_detail_undo_takes_the_newest_of_either():
    scene, where, history = _history()
    where["scope"] = "model"
    history.checkpoint("units")
    scene.units = "cm"
    where["scope"] = "paper"
    history.checkpoint("new sheet")
    scene.layouts.append(Layout(name="A"))

    where["scope"] = "all"
    assert history.undo() == "new sheet"
    assert history.undo() == "units"
    assert scene.units == "mm" and scene.layouts == []


def test_new_and_open_are_one_step_on_either_side():
    scene, where, history = _history()
    scene.layouts.append(Layout(name="A"))
    history.checkpoint("open", "all")
    scene.clear()
    scene.layouts = []
    scene.units = "cm"
    where["scope"] = "paper"
    assert history.undo() == "open"
    assert [lay.name for lay in scene.layouts] == ["A"]
    assert scene.units == "mm"
    where["scope"] = "model"
    assert history.undo() is None

    history.checkpoint("open", "all")
    history.discard_checkpoint()
    assert not history.can_undo


def test_a_panel_can_hold_one_history_whatever_pane_is_active():
    scene, where, history = _history()
    layers = ScopedHistory(history, "model")
    where["scope"] = "paper"
    layers.checkpoint("units")
    scene.units = "cm"
    assert history.undo() is None
    where["scope"] = "model"
    history.undo()
    assert scene.units == "mm"


def test_a_step_for_both_goes_back_alone_once_the_other_side_moved_on():
    scene, where, history = _history()
    scene.layouts.append(Layout(name="A"))
    history.checkpoint("units", "all")
    scene.units = "cm"
    where["scope"] = "paper"
    history.checkpoint("rename sheet")
    scene.layouts[0].name = "B"
    where["scope"] = "model"
    assert history.undo() == "units"
    assert scene.units == "mm"
    assert [lay.name for lay in scene.layouts] == ["B"]


def test_nothing_is_left_to_undo_once_a_drawing_is_opened():
    scene, where, history = _history()
    history.checkpoint("units")
    scene.units = "cm"
    history.checkpoint("open", "all")
    history.clear()
    for where["scope"] in ("model", "paper", "all"):
        assert history.undo() is None
    assert scene.units == "cm"
