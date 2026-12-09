"""A superposed layer is off screen, cannot be picked, and still snaps.

It is the third state of a layer's eye, beside visible and hidden: a
Ctrl+click on the eye of a layer that is not the current one. Reference
geometry can be drawn to without being in the way.
"""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layers import LayerManager
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex
from blackbyrd3d.fileio import native
from blackbyrd3d.ui.camera import Camera


def _camera():
    cam = Camera()
    cam.set_standard_view("top")
    cam.target = np.zeros(3)
    cam.distance = 60.
    return cam


def _hit(index, cam, point, size=(900, 700)):
    px, py = cam.project(np.asarray([point], float), *size)[0, :2]
    return index.find(cam, px, py, *size)


def _scene_with_reference():
    scene = Scene()
    ref = scene.layers.create("Reference")
    line = scene.add(g.make_line((-12, -8, 0), (-5, -8, 0)),
                     layer_id=ref.id)
    return scene, ref, line


def test_a_superposed_layer_is_not_drawn_or_picked():
    scene, ref, line = _scene_with_reference()
    assert scene.layers.set_superposed(ref.id)
    assert line not in scene.visible_objects()
    assert line not in scene.selectable_objects()
    assert not scene.is_selectable(line.id)


def test_a_superposed_layer_still_snaps():
    scene, ref, _ = _scene_with_reference()
    cam = _camera()
    index = SnapIndex(scene)
    scene.layers.set_superposed(ref.id)
    found = _hit(index, cam, (-12, -8, 0))
    assert found is not None and found[1] == "end"
    assert found[0] == pytest.approx((-12, -8, 0))


def test_a_hidden_layer_does_not_snap():
    scene, ref, _ = _scene_with_reference()
    cam = _camera()
    index = SnapIndex(scene)
    scene.layers.set_visible(ref.id, False)
    assert _hit(index, cam, (-12, -8, 0)) is None


def test_showing_or_hiding_ends_the_superposition():
    layers = LayerManager()
    ref = layers.create("Reference")
    layers.set_superposed(ref.id)
    assert layers.get(ref.id).superposed and not layers.get(ref.id).visible
    layers.set_visible(ref.id, True)
    assert not layers.get(ref.id).superposed and layers.get(ref.id).visible
    layers.set_superposed(ref.id)
    layers.set_visible(ref.id, False)
    assert not layers.get(ref.id).superposed
    assert not layers.is_superposed(ref.id)


def test_the_current_layer_cannot_be_superposed():
    layers = LayerManager()
    parent = layers.create("Parent")
    child = layers.create("Child", parent=parent.id)
    layers.current_id = child.id
    assert layers.set_superposed(child.id) is False
    assert layers.set_superposed(parent.id) is False
    assert layers.get(child.id).visible


def test_making_a_superposed_layer_current_shows_it():
    layers = LayerManager()
    ref = layers.create("Reference")
    layers.set_superposed(ref.id)
    layers.current_id = ref.id
    assert layers.get(ref.id).visible
    assert not layers.get(ref.id).superposed


def test_a_layer_under_a_superposed_one_snaps_too():
    layers = LayerManager()
    parent = layers.create("Parent")
    child = layers.create("Child", parent=parent.id)
    layers.set_superposed(parent.id)
    assert layers.is_superposed(child.id)
    layers.set_visible(child.id, False)
    assert not layers.is_superposed(child.id)


def test_superposition_survives_a_file(tmp_path):
    scene, ref, _ = _scene_with_reference()
    scene.layers.set_superposed(ref.id)
    path = str(tmp_path / "doc.byrd3d")
    native.save_scene(scene, path)
    out = Scene()
    native.load_scene(out, path)
    layer = out.layers.find_by_name("Reference")
    assert layer.superposed and not layer.visible


def _panel_click(panel, layer_id, modifier):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    tree = panel.tree
    item = next(it for it in panel._all_rows().values()
                if panel._layer_id(it) == layer_id)
    index = tree.indexFromItem(item, 1)
    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, modifier,
                     tree.visualRect(index).center())
    QTest.qWait(50)


def test_ctrl_click_on_the_eye_superposes_and_a_click_shows_again():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.core.history import History
    from blackbyrd3d.ui.layers_panel import LayersPanel
    scene = Scene()
    panel = LayersPanel(scene, History(scene))
    panel.resize(400, 300)
    panel.show()
    ref = scene.layers.create("Reference")
    scene.notify()
    QApplication.processEvents()
    _panel_click(panel, ref.id, Qt.KeyboardModifier.ControlModifier)
    assert scene.layers.get(ref.id).superposed
    _panel_click(panel, ref.id, Qt.KeyboardModifier.NoModifier)
    assert scene.layers.get(ref.id).visible
    assert not scene.layers.get(ref.id).superposed
    # the current layer offers no eye to click
    _panel_click(panel, "default", Qt.KeyboardModifier.ControlModifier)
    assert scene.layers.get("default").visible
    assert not scene.layers.get("default").superposed
    panel.close()
