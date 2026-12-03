"""Right-click a layer and copy what is selected onto it.

The sibling of "Move to Layer": the same target (the row under the
pointer), greyed in the same cases. The copies sit in
place on the new layer, keep name and attributes, the originals stay where
they were and stay selected, and the whole thing is one undo step.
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
    history = History(scene)
    panel = LayersPanel(scene, history, selection=selection)
    walls = scene.layers.create("Walls")
    roof = scene.layers.create("Roof")
    a = scene.add(g.make_box((0, 0, 0), 1, 1, 1), name="A", layer_id=walls.id)
    b = scene.add(g.make_box((5, 0, 0), 1, 1, 1), name="B", layer_id=walls.id)
    scene.update(a.id, color=(255, 0, 0))
    scene.notify()
    QApplication.processEvents()
    try:
        yield scene, selection, history, panel, walls, roof, a, b
    finally:
        panel.deleteLater()
        QApplication.processEvents()


def _entry(menu):
    hits = [x for x in menu.actions() if x.text() == "Copy to Layer"]
    assert len(hits) == 1, [x.text() for x in menu.actions()]
    return hits[0]


def _on(scene, layer_id):
    return [o for o in scene.objects.values() if o.layer_id == layer_id]


def test_with_a_selection_it_is_enabled(env):
    _s, sel, _h, panel, _w, roof, a, b = env
    sel.set([a.id, b.id])

    assert _entry(panel._menu_for(roof.id)).isEnabled()


def test_triggering_it_copies_and_leaves_the_originals(env):
    scene, sel, _h, panel, walls, roof, a, b = env
    sel.set([a.id, b.id])

    _entry(panel._menu_for(roof.id)).trigger()

    assert scene.get(a.id).layer_id == walls.id
    assert scene.get(b.id).layer_id == walls.id
    copies = _on(scene, roof.id)
    assert sorted(o.name for o in copies) == ["A", "B"]
    red = next(o for o in copies if o.name == "A")
    assert red.color == (255, 0, 0)
    assert sel.ids == [a.id, b.id]


def test_it_is_one_undo_step(env):
    scene, sel, history, panel, _w, roof, a, b = env
    sel.set([a.id, b.id])
    _entry(panel._menu_for(roof.id)).trigger()

    history.undo()

    assert _on(scene, roof.id) == []
    assert len(scene.objects) == 2


def test_with_nothing_selected_it_is_there_but_greyed(env):
    _s, sel, _h, panel, _w, roof, _a, _b = env
    sel.clear()

    entry = _entry(panel._menu_for(roof.id))

    assert not entry.isEnabled()


def test_copying_onto_their_own_layer_is_greyed(env):
    _s, sel, _h, panel, walls, _r, a, b = env
    sel.set([a.id, b.id])

    assert not _entry(panel._menu_for(walls.id)).isEnabled()
