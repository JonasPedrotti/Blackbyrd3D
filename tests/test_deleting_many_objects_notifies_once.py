"""Deleting 2000 points took 24 seconds: every object removed woke the layer
panel, the properties and the viewport titles, which each read the whole
scene. Removing many objects now notifies once."""

from blackbyrd3d.core import geometry
from blackbyrd3d.core.scene import Scene


def _scene(n):
    scene = Scene()
    objs = [scene.add(geometry.make_point((float(i), 0.0, 0.0)), name=f"p{i}")
            for i in range(n)]
    return scene, objs


def test_removing_many_objects_notifies_once():
    scene, objs = _scene(50)
    calls = []
    scene.add_listener(lambda: calls.append(1))
    assert scene.remove_many([o.id for o in objs[::2]]) == 25
    assert len(calls) == 1


def test_the_rest_keep_their_order():
    scene, objs = _scene(10)
    scene.remove_many([objs[1].id, objs[4].id, "not-there"])
    kept = [o.id for o in objs if o not in (objs[1], objs[4])]
    assert [o.id for o in scene.all()] == kept


def test_nothing_to_remove_is_no_change():
    scene, _objs = _scene(3)
    calls = []
    scene.add_listener(lambda: calls.append(1))
    assert scene.remove_many(["gone"]) == 0
    assert calls == []
