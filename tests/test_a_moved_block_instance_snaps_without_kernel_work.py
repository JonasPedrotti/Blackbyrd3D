"""A moved block instance takes its snaps and its box from one standing
elsewhere.

Moving an instance with the gumball gives it a new shape, and the snaps
then worked out the middle of each of its faces in the kernel again: on a
detailed block the next snap after a drag took 15 seconds. Instances turned
the same way have the same points, only moved, so they are worked out once
for the definition and the turn and moved from there.
"""

import os

import numpy as np
import pytest

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import snaps as snaps_mod
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.snaps import SnapIndex, _static_snap_points

FIXTURE = os.path.join(os.path.dirname(__file__), "data", "blocks.3dm")


@pytest.fixture
def scene():
    s = Scene()
    fileio.import_file(s, FIXTURE, replace=True)
    return s


def _piece(scene):
    return next(o for o in scene.all() if o.name.startswith("widget 1")
                and scene.instance_base(o) is not None)


def _sorted(points):
    return sorted((kind, tuple(np.round(p, 3))) for p, kind in points)


def _same_points(index, obj):
    got = _sorted(index._points(obj))
    want = _sorted(_static_snap_points(obj.shape, obj.mesh))
    assert [k for k, _p in got] == [k for k, _p in want]
    assert np.allclose([p for _k, p in got], [p for _k, p in want],
                       atol=1e-3)


def test_a_moved_instance_snaps_where_it_now_stands(scene):
    index = SnapIndex(scene)
    piece = _piece(scene)
    _same_points(index, piece)
    scene.replace_shape(piece.id, g.translate(piece.shape, (5, -6, 7)))
    _same_points(index, scene.objects[piece.id])


def test_a_turned_instance_snaps_where_it_now_stands(scene):
    index = SnapIndex(scene)
    piece = _piece(scene)
    _same_points(index, piece)
    turned = g.rotate(piece.shape, (1, 2, 0), (0, 0, 1), 30)
    scene.replace_shape(piece.id, turned)
    _same_points(index, scene.objects[piece.id])


def test_moving_an_instance_asks_the_kernel_for_nothing(scene, monkeypatch):
    index = SnapIndex(scene)
    piece = _piece(scene)
    index._points(piece)
    piece.bbox()
    scene.replace_shape(piece.id, g.translate(piece.shape, (3, 4, 5)))
    moved = scene.objects[piece.id]

    def refused(_shape):
        raise AssertionError("worked out again")
    monkeypatch.setattr(snaps_mod, "_static_snap_points", refused)
    monkeypatch.setattr(g, "bbox", refused)
    index._points(moved)
    moved.bbox()


def test_a_moved_or_turned_instance_keeps_its_true_box(scene):
    piece = _piece(scene)
    piece.bbox()
    for shape in (g.translate(piece.shape, (5, -6, 7)),
                  g.rotate(piece.shape, (1, 2, 0), (0, 0, 1), 30)):
        obj = scene.replace_shape(piece.id, shape)
        assert np.allclose(obj.bbox(), g.bbox(shape), atol=1e-6)


def test_a_moved_instance_is_drawn_where_it_stands_from_shared_arrays(scene):
    from blackbyrd3d.core import blocks
    piece = _piece(scene)
    before = piece.mesh
    for shape in (g.translate(piece.shape, (5, -6, 7)),
                  g.rotate(piece.shape, (1, 2, 0), (0, 0, 1), 30)):
        obj = scene.replace_shape(piece.id, shape)
        base, matrix = scene.instance_base(obj)
        whole = blocks.placed_mesh(scene.block_meshes.get(base), matrix)
        mesh = obj.mesh
        assert np.allclose(mesh.vertices, whole.vertices, atol=1e-5)
        assert np.allclose(mesh.edge_segments, whole.edge_segments,
                           atol=1e-5)
        assert np.allclose(mesh.bounds(), whole.bounds(), atol=1e-5)
    moved = scene.replace_shape(piece.id, g.translate(obj.shape, (1, 1, 1)))
    assert moved.mesh.local is mesh.local
    assert moved.mesh.uid != mesh.uid != before.uid


def test_moving_an_object_leaves_the_layers_panel_as_it_is(scene, _qapp):
    from blackbyrd3d.ui.layers_panel import LayersPanel
    from blackbyrd3d.core.history import History
    panel = LayersPanel(scene, History(scene))
    built = []
    panel.tree.clear = lambda clear=panel.tree.clear: (built.append(1),
                                                         clear())
    piece = _piece(scene)
    scene.replace_shape(piece.id, g.translate(piece.shape, (1, 2, 3)))
    assert not built
    scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    assert built
