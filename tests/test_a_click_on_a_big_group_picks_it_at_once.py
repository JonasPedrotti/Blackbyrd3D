"""A click on one curve of a floor plan grouped as one picks all sixteen
thousand of its objects. Growing the pick to the group looked each object
up in the list it was growing, which took three seconds; and the
Properties panel read the whole pick before the view could show it."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import _joined, _without
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import GROUP_SEP, Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import properties as props_mod
from blackbyrd3d.ui.properties import PropertiesPanel


def _plan(count=30):
    scene = Scene()
    ids = []
    for k in range(count):
        obj = scene.add(g.make_box((k * 2.0, 0, 0), 1, 1, 1))
        inner = "A" + (GROUP_SEP + "B" if k % 3 == 0 else "")
        scene.update(obj.id, group_id=inner)
        ids.append(obj.id)
    loose = scene.add(g.make_box((0, 9, 0), 1, 1, 1))
    return scene, ids, loose


def test_a_click_takes_the_whole_group_each_object_once():
    scene, ids, loose = _plan()
    grown = scene.expand_group_ids([ids[7]])
    assert grown[0] == ids[7]
    assert sorted(grown) == sorted(ids)
    assert loose.id not in grown


def test_a_loose_object_stays_alone():
    scene, _ids, loose = _plan()
    assert scene.expand_group_ids([loose.id]) == [loose.id]


def test_adding_and_taking_away_keep_the_order():
    assert _joined(["a", "b"], ["c", "a", "d"]) == ["a", "b", "c", "d"]
    assert _without(["a", "b", "c", "d"], ["d", "b"]) == ["a", "c"]


def _panel(scene):
    QApplication.instance() or QApplication([])
    selection = SelectionManager(scene)
    panel = PropertiesPanel(scene, selection, History(scene))
    panel.show()
    return panel, selection


def test_a_big_pick_shows_in_the_view_before_the_panel_reads_it(
        monkeypatch):
    scene, ids, _loose = _plan()
    panel, selection = _panel(scene)
    monkeypatch.setattr(props_mod, "LATE_REFRESH_PICKS", 10)
    calls = []
    real = panel.refresh
    monkeypatch.setattr(panel, "refresh",
                        lambda: calls.append(1) or real())
    panel._late.timeout.disconnect()
    panel._late.timeout.connect(panel.refresh)
    selection.set(ids)
    assert calls == []
    QApplication.processEvents()
    assert calls == [1]
    assert panel.measure_label.text() == f"{len(ids)} objects"


def test_a_small_pick_shows_in_the_panel_straight_away(monkeypatch):
    scene, ids, _loose = _plan()
    panel, selection = _panel(scene)
    selection.set(ids[:2])
    assert panel.measure_label.text() == "2 objects"
