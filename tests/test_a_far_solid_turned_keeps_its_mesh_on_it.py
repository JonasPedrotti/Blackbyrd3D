"""A solid turned out at survey coordinates is drawn where it is.

Rotate reads its matrix off points millions of units from the world's
origin, which left the rotation askew by a billionth. The kernel turned
the solid by the straightened rotation, its mesh was turned by the askew
one, and at 5,140 km north that put the mesh 1.8 mm beside the solid: two
boxes flush at the top showed a step. The mesh was saved that way, so a
file keeps showing it until the stored mesh is thrown away on opening.
"""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.tessellate import tessellate

FAR = np.array([683872.7, 5140944.6, 1403.7])


def _gap_mm(mesh, shape) -> float:
    drawn, exact = mesh.vertices, tessellate(shape).vertices
    return float(np.linalg.norm(drawn[:, None] - exact[None], axis=2)
                 .min(axis=1).max()) * 1000


@pytest.mark.parametrize("degrees", [7.3, 23.0, 133.7])
def test_a_turned_far_box_is_drawn_on_itself(degrees):
    scene = Scene()
    box = scene.add(g.make_box(tuple(FAR), 0.24, 0.2, 1.6))
    box.mesh
    centre = tuple(FAR + (0.1, 0.05, 0.0))

    def fn(s):
        return g.rotate(s, centre, (0, 0, 1), degrees)

    turn = np.eye(4)
    turn[:3] = g.affine_of(fn, centre)
    scene.move([box.id], turn)

    box = scene.get(box.id)
    assert _gap_mm(box.mesh, box.shape) < 0.001


def test_the_matrix_read_off_far_points_is_a_true_rotation():
    centre = tuple(FAR)
    m = g.affine_of(lambda s: g.rotate(s, centre, (0, 0, 1), 7.3), centre)
    turn = m[:, :3]
    assert np.abs(turn @ turn.T - np.eye(3)).max() < 1e-14


def test_a_move_carries_the_mesh_by_what_the_kernel_applies():
    scene = Scene()
    box = scene.add(g.make_box(tuple(FAR), 0.24, 0.2, 1.6))
    box.mesh
    a = np.radians(7.3)
    turn = np.eye(4)
    turn[:3, :3] = [[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0],
                    [0, 0, 1]]
    turn[0, 1] += 3e-10
    turn[:3, 3] = FAR - turn[:3, :3] @ FAR
    scene.move([box.id], turn)

    box = scene.get(box.id)
    assert _gap_mm(box.mesh, box.shape) < 0.001


def test_a_stored_mesh_beside_its_solid_is_meshed_again(tmp_path):
    from blackbyrd3d.fileio import native

    scene = Scene()
    box = scene.add(g.make_box(tuple(FAR), 0.24, 0.2, 1.6))
    path = str(tmp_path / "far.byrd")
    box.bbox()      # measured, as the snaps measure it, so it is saved
    box._mesh = box.mesh.shifted((-0.0018, 0.0, 0.0))
    native.save_scene(scene, path)

    opened = Scene()
    native.load_scene(opened, path)
    (obj,) = opened.all()
    assert _gap_mm(obj.mesh, obj.shape) < 0.001


def test_a_stored_mesh_on_its_solid_is_kept(tmp_path):
    from blackbyrd3d.fileio import native

    scene = Scene()
    box = scene.add(g.make_box(tuple(FAR), 0.24, 0.2, 1.6))
    box.bbox()
    box.mesh
    path = str(tmp_path / "far.byrd")
    native.save_scene(scene, path)

    opened = Scene()
    native.load_scene(opened, path)
    (obj,) = opened.all()
    assert obj.mesh_ready
