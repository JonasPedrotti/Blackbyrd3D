"""Geometry as base64 text in document.json made big files a third larger
than need be. From a size on it goes into a binary member; a small drawing
stays readable for older releases."""

import json
import zipfile

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native


def _drawing():
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 10, 20, 30), name="Box")
    scene.add(g.make_line((0, 0, 0), (5, 5, 5)), name="Line")
    scene.add(g.make_sphere((1, 2, 3), 4), name="Ball")
    scene.block_defs["b1"] = {"name": "Bolt", "shapes": [
        g.make_cylinder((0, 0, 0), 2, 8), g.make_circle((0, 0, 0), 3)]}
    return scene


def _bytes(scene):
    return ([(o.name, g.shape_to_bytes(o.shape, triangles=False))
             for o in scene.all()],
            [g.shape_to_bytes(s, triangles=False)
             for s in scene.block_defs["b1"]["shapes"]])


def _members(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


@pytest.fixture
def packed(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "PACK_SHAPES_FROM", 1)
    scene = _drawing()
    path = str(tmp_path / "big.byrd")
    native.save_scene(scene, path)
    return scene, path


def test_every_shape_comes_back_as_it_was(packed):
    scene, path = packed
    again = Scene()
    native.load_scene(again, path)
    assert _bytes(again) == _bytes(scene)


def test_it_is_in_a_member_of_its_own_and_asks_for_its_reader(packed):
    members = _members(packed[1])
    doc = json.loads(members["document.json"])
    assert native.SHAPE_PACK in members
    assert all(isinstance(o["brep"], int) for o in doc["objects"])
    assert doc["version"] == 18
    assert doc["requires"] == "0.24.0"


def test_a_small_drawing_stays_as_it_was(tmp_path):
    scene = _drawing()
    path = str(tmp_path / "small.byrd")
    native.save_scene(scene, path)
    members = _members(path)
    doc = json.loads(members["document.json"])
    assert native.SHAPE_PACK not in members
    assert doc["version"] == native.PLAIN_VERSION
    assert all(isinstance(o["brep"], str) for o in doc["objects"])
    again = Scene()
    native.load_scene(again, path)
    assert _bytes(again) == _bytes(scene)


def test_a_mesh_beside_packed_shapes_keeps_its_own_way(tmp_path, monkeypatch):
    from blackbyrd3d.core.mesh import mesh_from_brep
    monkeypatch.setattr(native, "PACK_SHAPES_FROM", 1)
    scene = _drawing()
    scene.add(mesh_from_brep(g.make_box((0, 0, 0), 1, 1, 1)), name="Mesh")
    path = str(tmp_path / "mixed.byrd")
    native.save_scene(scene, path)
    again = Scene()
    native.load_scene(again, path)
    assert [o.kind for o in again.all()] == [o.kind for o in scene.all()]


def test_cut_short_it_is_refused(packed, tmp_path):
    members = _members(packed[1])
    members[native.SHAPE_PACK] = members[native.SHAPE_PACK][:-10]
    path = str(tmp_path / "damaged.byrd")
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    with pytest.raises(ValueError, match="damaged"):
        native.load_scene(Scene(), path)


def test_display_meshes_come_back_to_the_last_bit():
    import numpy as np

    from blackbyrd3d.core import tessellate as t
    scene = _drawing()
    far = scene.add(g.make_box((4.5e6, 5.2e6, 100), 3, 4, 5), name="Far")
    assert far is not None
    meshes = [o.mesh for o in scene.all()]
    again = t.unpack_meshes(t.pack_meshes(meshes))
    for was, now in zip(meshes, again, strict=True):
        for name, (dtype, _tail) in t._PACKED.items():
            want = np.asarray(getattr(was, name), dtype)
            got = getattr(now, name)
            assert got.shape == want.shape, name
            assert got.tobytes() == want.tobytes(), name
        assert np.array_equal(was.origin, now.origin)


def test_steps_wrap_round_without_loss():
    import numpy as np

    from blackbyrd3d.core import tessellate as t
    for values in (np.array([0, 2**32 - 1, 5, 2**31], "<u4"),
                   np.array([3e38, -3e38, 0.0, -0.0, 1e-45], "<f4"),
                   np.zeros(0, "<f4")):
        back = t._from_planes(t._to_planes(values), values.dtype.str, ())
        assert back.tobytes() == values.tobytes()


def test_no_meshes_at_all_pack_and_unpack():
    from blackbyrd3d.core import tessellate as t
    assert t.unpack_meshes(t.pack_meshes([])) == []


def test_a_pack_from_before_still_opens():
    import numpy as np

    from blackbyrd3d.core import tessellate as t
    mesh = _drawing().all()[0].mesh
    arrays = t.npz_arrays(t.pack_meshes([mesh]))
    for name, (dtype, tail) in t._PACKED.items():
        arrays[name] = np.array(t._from_planes(
            arrays.pop(name + t._PLANES), dtype, tail))
    (again,) = t.unpack_meshes(t.npz_bytes(arrays))
    assert np.array_equal(again.local, mesh.local)
