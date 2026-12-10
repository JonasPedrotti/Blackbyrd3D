"""Right-click a layer and select the objects on it.

"Select Objects" takes the objects on the layer itself, "Select Sublayer
Objects" those on the layer and every layer under it. Both act on all
picked rows when the right-clicked row is one of them, skip what a click
could not select (hidden or locked), and are greyed when they would
select nothing new.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.layers_panel import LayersPanel


@pytest.fixture
def env():
    if not QApplication.instance():
        QApplication([])
    scene = Scene()
    selection = SelectionManager(scene)
    panel = LayersPanel(scene, History(scene), selection=selection)
    house = scene.layers.create("House")
    walls = scene.layers.create("Walls", parent=house.id)
    roof = scene.layers.create("Roof")
    a = scene.add(g.make_box((0, 0, 0), 1, 1, 1), name="A", layer_id=house.id)
    b = scene.add(g.make_box((5, 0, 0), 1, 1, 1), name="B", layer_id=walls.id)
    c = scene.add(g.make_box((9, 0, 0), 1, 1, 1), name="C", layer_id=roof.id)
    scene.notify()
    QApplication.processEvents()
    try:
        yield scene, selection, panel, house, walls, roof, a, b, c
    finally:
        panel.deleteLater()
        QApplication.processEvents()


def _entry(menu, text):
    hits = [x for x in menu.actions() if x.text() == text]
    assert len(hits) == 1, [x.text() for x in menu.actions()]
    return hits[0]


def test_select_objects_takes_only_that_layer(env):
    _s, sel, panel, house, _w, _r, a, _b, _c = env

    _entry(panel._menu_for(house.id), "Select Objects").trigger()

    assert sel.ids == [a.id]


def test_select_sublayer_objects_takes_the_whole_branch(env):
    _s, sel, panel, house, _w, _r, a, b, _c = env

    _entry(panel._menu_for(house.id), "Select Sublayer Objects").trigger()

    assert set(sel.ids) == {a.id, b.id}


def test_it_replaces_the_selection(env):
    _s, sel, panel, _h, _w, roof, a, _b, c = env
    sel.set([a.id])

    _entry(panel._menu_for(roof.id), "Select Objects").trigger()

    assert sel.ids == [c.id]


def test_a_layer_without_sublayers_greys_the_sublayer_entry(env):
    _s, _sel, panel, _h, _w, roof, *_ = env

    assert not _entry(panel._menu_for(roof.id),
                      "Select Sublayer Objects").isEnabled()


def test_an_empty_layer_greys_select_objects(env):
    scene, _sel, panel, *_ = env
    empty = scene.layers.create("Empty")
    scene.notify()

    assert not _entry(panel._menu_for(empty.id),
                      "Select Objects").isEnabled()


def test_locked_layers_are_skipped(env):
    scene, sel, panel, house, walls, _r, a, _b, _c = env
    scene.layers.set_locked(walls.id, True)

    _entry(panel._menu_for(house.id), "Select Sublayer Objects").trigger()

    assert sel.ids == [a.id]


def test_it_acts_on_every_picked_row(env):
    _s, sel, panel, house, _w, roof, a, _b, c = env
    panel.tree.clearSelection()
    rows = panel._all_rows()
    for lid in (house.id, roof.id):
        rows[lid].setSelected(True)

    _entry(panel._menu_for(roof.id), "Select Objects").trigger()

    assert set(sel.ids) == {a.id, c.id}
