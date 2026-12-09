"""A block placed several times is one definition, placed.

Three chairs from one Rhino block used to arrive as three full copies:
converted three times, meshed three times and written to the file three
times. Now each instance places its definition's geometry by a location
and shares it, in the scene, in the mesh and in the .byrd file. See
tests/data/make_blocks.py for the fixture.
"""

import json
import os
import zipfile

import numpy as np
import pytest

from blackbyrd3d import fileio
from blackbyrd3d.commands.organize import _instances
from blackbyrd3d.core import blocks, geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native
from blackbyrd3d.fileio import rhino_parallel as rp

FIXTURE = os.path.join(os.path.dirname(__file__), "data", "blocks.3dm")


@pytest.fixture
def scene():
    s = Scene()
    fileio.import_file(s, FIXTURE, replace=True)
    return s


def _pieces(scene, prefix):
    return [o for o in scene.all() if o.name.startswith(prefix)]


def test_instances_moved_into_place_share_their_definition(scene):
    one, two = _pieces(scene, "widget 1"), _pieces(scene, "widget 2")
    assert len(one) == len(two) == 2
    for a, b in zip(one, two):
        assert a.block_id == b.block_id is not None
        assert a.block_member == b.block_member is not None
        assert a.shape.IsPartner(b.shape)
        assert scene.instance_base(a) is not None
    assert len(scene.block_defs) == 2          # widget and assembly


def test_a_block_inside_a_block_shares_the_inner_definition(scene):
    inner = [o for o in _pieces(scene, "assembly 1")
             if o.block_member is not None
             and scene.block_defs[o.block_id]["name"] == "widget"]
    widget = _pieces(scene, "widget 1")
    assert inner and any(o.shape.IsPartner(w.shape)
                         for o in inner for w in widget)


def test_an_unevenly_scaled_instance_stays_a_copy_of_its_own(scene):
    squashed = _pieces(scene, "squashed widget")
    assert squashed
    for o in squashed:
        assert o.block_id is not None
        assert o.block_member is None
        assert scene.instance_base(o) is None


def test_a_definition_is_meshed_once_and_moved_to_each_instance(scene):
    one, two = _pieces(scene, "widget 1"), _pieces(scene, "widget 2")
    for a, b in zip(one, two):
        base, _matrix = scene.instance_base(a)
        assert scene.block_meshes.get(base) is None
        ma, mb = a.mesh, b.mesh
        assert scene.block_meshes.get(base) is not None
        assert ma.triangles is mb.triangles
        assert np.allclose(ma.bounds(), a.bbox(), atol=1e-3)
        assert np.allclose(mb.bounds(), b.bbox(), atol=1e-3)


def test_the_parallel_importer_shares_the_same_way():
    items = rp.import_3dm_parallel(FIXTURE, workers=2)
    shared = [(shape, meta) for _n, shape, meta in items
              if meta.get("block") and meta["block"]["member"] is not None]
    assert shared
    for shape, meta in shared:
        base = meta["block"]["shapes"][meta["block"]["member"]]
        assert shape.IsPartner(base)


def test_a_saved_instance_is_written_as_where_it_stands(scene, tmp_path):
    for o in scene.all():
        o.mesh
    path = str(tmp_path / "blocks.byrd")
    native.save_scene(scene, path)
    with zipfile.ZipFile(path) as z:
        doc = json.loads(z.read("document.json"))
        names = z.namelist()
    assert doc["version"] == 13 and doc["requires"] == "0.12.2"
    placed = [od for od in doc["objects"] if "instance" in od]
    assert len(placed) == sum(1 for o in scene.all()
                              if scene.instance_base(o) is not None)
    assert all(od["brep"] is None for od in placed)
    assert any(n.startswith("blocks/") for n in names)

    again = Scene()
    native.load_scene(again, path)
    before = {o.name: o for o in scene.all()}
    for o in again.all():
        assert np.allclose(o.bbox(), before[o.name].bbox(), atol=1e-6)
        if before[o.name].block_member is not None:
            base, _m = again.instance_base(o)
            # meshed already, from the file, by the definition
            assert again.block_meshes.get(base) is not None


def test_moving_or_turning_an_instance_keeps_it_shared(scene, tmp_path):
    piece = _pieces(scene, "widget 1")[0]
    moved = g.translate(piece.shape, (5, 6, 7))
    turned = g.rotate(moved, (0, 0, 0), (0, 0, 1), 30)
    scene.replace_shape(piece.id, turned)
    piece = scene.objects[piece.id]
    assert scene.instance_base(piece) is not None
    scaled = g.scale(piece.shape, (0, 0, 0), 2.0)
    assert not blocks.is_shared(scaled) or not scaled.IsPartner(piece.shape)
    scene.replace_shape(piece.id, scaled)
    piece = scene.objects[piece.id]
    assert scene.instance_base(piece) is None
    path = str(tmp_path / "edited.byrd")
    native.save_scene(scene, path)
    with zipfile.ZipFile(path) as z:
        doc = json.loads(z.read("document.json"))
    mine = next(od for od in doc["objects"] if od["id"] == piece.id)
    assert "instance" not in mine and mine["brep"]


def test_an_import_in_other_units_still_shares(tmp_path):
    plain = Scene()
    fileio.import_file(plain, FIXTURE, replace=True)
    other = Scene()
    other.units = "cm" if plain.units != "cm" else "m"
    fileio.import_file(other, FIXTURE)
    one = _pieces(other, "widget 1")
    two = _pieces(other, "widget 2")
    assert all(a.shape.IsPartner(b.shape) for a, b in zip(one, two))
    ref = {o.name: o.bbox() for o in plain.all()}
    lo, hi = ref[one[0].name]
    got_lo, got_hi = one[0].bbox()
    factor = (got_hi[0] - got_lo[0]) / (hi[0] - lo[0])
    assert factor != pytest.approx(1.0)
    assert np.allclose(np.asarray(got_lo), np.asarray(lo) * factor, atol=1e-6)


def test_blocks_count_instances_not_pieces(scene):
    counts = _instances(scene.all())
    widget = next(bid for bid, bd in scene.block_defs.items()
                  if bd["name"] == "widget")
    # widget 1, widget 2, the squashed one and the one inside the assembly
    assert counts[widget] == 4


def test_a_new_shape_is_never_taken_for_freed_block_geometry():
    import gc
    matrix = np.eye(4)
    matrix[0, 3] = 5
    for _ in range(200):
        blocks.place(g.make_box((0, 0, 0), 1, 1, 1), matrix)
    gc.collect()
    fresh = [g.make_box((0, 0, 0), 2, 2, 2) for _ in range(200)]
    assert not any(blocks.is_shared(shape) for shape in fresh)
