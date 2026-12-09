"""Default is a layer like any other: locked when saved, locked when opened.

Loading used to give Default a branch of its own that set its name, colour
and switches but not the lock, so a locked Default always came back unlocked.
"""

from __future__ import annotations

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layers import DEFAULT_LAYER_ID
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native


def _round_trip(scene, tmp_path):
    path = str(tmp_path / "doc.byrd3d")
    native.save_scene(scene, path)
    out = Scene()
    native.load_scene(out, path)
    return out


def test_a_locked_default_layer_opens_locked(tmp_path):
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 1, 1, 1), layer_id=DEFAULT_LAYER_ID)
    # the current layer cannot be locked
    scene.layers.current_id = scene.layers.create("Work").id
    scene.layers.set_locked(DEFAULT_LAYER_ID, True)
    out = _round_trip(scene, tmp_path)
    assert out.layers.get(DEFAULT_LAYER_ID).locked


def test_an_unlocked_default_layer_opens_unlocked(tmp_path):
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 1, 1, 1), layer_id=DEFAULT_LAYER_ID)
    out = _round_trip(scene, tmp_path)
    assert not out.layers.get(DEFAULT_LAYER_ID).locked
