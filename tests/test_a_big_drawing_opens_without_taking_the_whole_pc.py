"""A big .3dm opens without taking the whole PC.

Sixteen converters on an eight core machine held it at 100% for a minute
and a half. The window then spent a further twenty seconds drawing every
hatch's pattern again, which the converters had drawn already, and
measuring heavy block solids once for every quarter turn they stand in.
"""

import os
import pickle

import numpy as np
import pytest

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.hatch import HatchShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import rhino_parallel as rp

FIXTURE = os.path.join(os.path.dirname(__file__), "data", "blocks.3dm")


def test_the_converters_leave_one_real_core_free(monkeypatch):
    monkeypatch.delenv("BYRD3D_IMPORT_WORKERS", raising=False)
    monkeypatch.setattr(rp, "_available_cores", lambda: 16)
    monkeypatch.setattr(rp, "_physical_cores", lambda: 8)
    monkeypatch.setattr(rp, "_workers_memory_allows", lambda _path: 64)
    assert rp.worker_count() == 7


def test_the_converters_use_what_they_may_when_the_cores_are_unknown(
        monkeypatch):
    monkeypatch.delenv("BYRD3D_IMPORT_WORKERS", raising=False)
    monkeypatch.setattr(rp, "_available_cores", lambda: 3)
    monkeypatch.setattr(rp, "_physical_cores", lambda: None)
    monkeypatch.setattr(rp, "_workers_memory_allows", lambda _path: 64)
    assert rp.worker_count() == 3


def test_the_real_cores_of_this_machine_are_found():
    found = rp._physical_cores()
    assert found is None or 1 <= found <= (os.cpu_count() or 1)


def _hatch(pattern="brick", spacing=0.5):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from blackbyrd3d.core import occ
    rect = g.make_rectangle((0, 0, 0), (40, 30, 0))
    face = BRepBuilderAPI_MakeFace(occ.to_wire(rect)).Face()
    return HatchShape(face, pattern, 30.0, spacing)


@pytest.mark.parametrize("pattern", ["lines", "cross", "brick", "dots"])
def test_a_hatch_arrives_drawn_as_it_left(pattern, monkeypatch):
    from blackbyrd3d.core import hatch
    sent = _hatch(pattern)
    parts = pickle.loads(pickle.dumps(sent.to_transport()))

    def refused(*_a, **_k):
        raise AssertionError("drawn again")
    monkeypatch.setattr(hatch, "_pattern_segments", refused)
    got = HatchShape.from_transport(parts)
    assert got.pattern == sent.pattern
    assert got.line_segments() == sent.line_segments()
    assert got.dots() == sent.dots()
    assert np.allclose(g.bbox(got), g.bbox(sent), atol=1e-9)
    assert abs(g.surface_area(got.region) - 1200) < 1e-6


def test_a_hatch_from_its_bytes_draws_the_same_pattern():
    sent = _hatch("brick")
    got = HatchShape.from_bytes(sent.to_bytes())
    assert np.allclose(np.asarray(got.line_segments()),
                       np.asarray(sent.line_segments()), atol=1e-9)


@pytest.fixture
def scene():
    s = Scene()
    fileio.import_file(s, FIXTURE, replace=True)
    return s


def _piece(scene):
    return next(o for o in scene.all() if o.name.startswith("widget 1")
                and scene.instance_base(o) is not None)


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_quarter_turned_instance_takes_its_box_from_the_definition(
        scene, monkeypatch, turn):
    piece = _piece(scene)
    shape = g.rotate(piece.shape, (3, 1, 0), (0, 0, 1), turn)
    want = g.bbox(shape)
    base, _ = scene.instance_base(piece)
    scene.block_meshes.derived(base, ("definition bbox",),
                               lambda: g.bbox(base))
    obj = scene.replace_shape(piece.id, shape)

    def refused(_shape):
        raise AssertionError("measured again")
    monkeypatch.setattr(g, "bbox", refused)
    assert np.allclose(obj.bbox(), want, atol=1e-6)


def test_an_instance_turned_any_other_way_is_measured(scene):
    piece = _piece(scene)
    shape = g.rotate(piece.shape, (1, 2, 0), (0, 0, 1), 30)
    obj = scene.replace_shape(piece.id, shape)
    assert np.allclose(obj.bbox(), g.bbox(shape), atol=1e-6)
