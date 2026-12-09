"""The layer you draw on is always on screen and never locked.

Making a hidden layer current switches it on, and its parents with it, and
the current layer, or a layer above it, cannot be switched off. Locking
works the same way. Otherwise whatever is drawn next lands somewhere nobody
can see or pick it.
"""

from __future__ import annotations

from blackbyrd3d.core.layers import LayerManager
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native


def test_making_a_hidden_layer_current_shows_it_and_its_parents():
    layers = LayerManager()
    parent = layers.create("Parent")
    child = layers.create("Child", parent=parent.id)
    layers.set_visible(parent.id, False)
    layers.set_visible(child.id, False)
    layers.current_id = child.id
    assert layers.get(child.id).visible
    assert layers.get(parent.id).visible
    assert layers.is_visible(child.id)


def test_the_current_layer_and_its_parents_cannot_be_hidden():
    layers = LayerManager()
    parent = layers.create("Parent")
    child = layers.create("Child", parent=parent.id)
    other = layers.create("Other")
    layers.current_id = child.id
    assert layers.set_visible(child.id, False) is False
    assert layers.set_visible(parent.id, False) is False
    assert layers.is_visible(child.id)
    assert layers.set_visible(other.id, False) is True
    assert not layers.get(other.id).visible


def test_a_file_keeps_its_hidden_default_when_another_layer_is_current(
        tmp_path):
    scene = Scene()
    work = scene.layers.create("Work")
    scene.layers.current_id = work.id
    scene.layers.set_visible("default", False)
    path = str(tmp_path / "doc.byrd3d")
    native.save_scene(scene, path)
    out = Scene()
    native.load_scene(out, path)
    assert not out.layers.get("default").visible
    assert out.layers.current.name == "Work"
    assert out.layers.current.visible


def test_making_a_locked_layer_current_unlocks_it_and_its_parents():
    layers = LayerManager()
    parent = layers.create("Parent")
    child = layers.create("Child", parent=parent.id)
    layers.set_locked(parent.id, True)
    layers.set_locked(child.id, True)
    layers.current_id = child.id
    assert not layers.get(child.id).locked
    assert not layers.get(parent.id).locked
    assert not layers.is_locked(child.id)


def test_the_current_layer_and_its_parents_cannot_be_locked():
    layers = LayerManager()
    parent = layers.create("Parent")
    child = layers.create("Child", parent=parent.id)
    other = layers.create("Other")
    layers.current_id = child.id
    assert layers.set_locked(child.id, True) is False
    assert layers.set_locked(parent.id, True) is False
    assert not layers.is_locked(child.id)
    assert layers.set_locked(other.id, True) is True
    assert layers.get(other.id).locked


def test_a_file_keeps_its_locked_default_when_another_layer_is_current(
        tmp_path):
    scene = Scene()
    work = scene.layers.create("Work")
    scene.layers.current_id = work.id
    scene.layers.set_locked("default", True)
    path = str(tmp_path / "doc.byrd3d")
    native.save_scene(scene, path)
    out = Scene()
    native.load_scene(out, path)
    assert out.layers.get("default").locked
    assert not out.layers.current.locked
