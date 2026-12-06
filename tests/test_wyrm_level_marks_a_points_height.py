"""Wyrm's Level component: a level mark at a point, written in the model's
unit, that stays a level mark when moved."""

from __future__ import annotations

import numpy as np

from blackbyrd3d.core import geometry as geo
from blackbyrd3d.core.level import LevelShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.wyrm import COMPONENTS, Graph
from blackbyrd3d.core.wyrm.components import find_components
from blackbyrd3d.core.wyrm.tree import Tree


def _level_graph(z, **inputs):
    graph = Graph()
    point = graph.add_node("construct_point")
    point.set_internal("Z", Tree.of([z]))
    level = graph.add_node("level")
    for name, value in inputs.items():
        level.set_internal(name, Tree.of([value]))
    graph.connect(point.id, "Point", level.id, "P")
    return graph, level


def test_a_level_writes_its_points_height_in_metres_from_the_model_unit():
    scene = Scene()
    scene.units = "mm"
    graph, level = _level_graph(2800.0, S="OKFF")
    mark, = graph.solve(scene)[level.id].outputs["L"]
    assert isinstance(mark, LevelShape)
    assert mark.kind == "plan"
    assert mark.label == "+2.80 OKFF"


def test_a_level_follows_a_change_of_the_model_unit():
    scene = Scene()
    scene.units = "mm"
    graph, level = _level_graph(2.5)
    assert graph.solve(scene)[level.id].outputs["L"][0].label == "±0.00"
    scene.units = "m"
    assert graph.solve(scene)[level.id].outputs["L"][0].label == "+2.50"


def test_a_side_level_measures_from_its_reference():
    scene = Scene()
    scene.units = "m"
    graph, level = _level_graph(1.0, R=3.0, Side=True)
    mark, = graph.solve(scene)[level.id].outputs["L"]
    assert mark.kind == "side"
    assert mark.label == "-2.00"


def test_a_moved_level_stays_a_level_and_says_its_new_height():
    mark = COMPONENTS["level"].solve(
        P=(0.0, 0.0, 0.0), R=0.0, H=1.0, S="", D=COMPONENTS["level"]
        .inputs[4].default, Side=False, units="m")
    up = np.eye(4)
    up[2, 3] = 1.5
    moved = geo.apply_matrix(mark, up)
    assert isinstance(moved, LevelShape)
    assert moved.label == "+1.50"


def test_level_is_found_by_its_german_name():
    assert find_components("kote")[0] == "level"


def test_level_marks_share_their_letters_and_draw_their_figures_filled():
    from blackbyrd3d.core.tessellate import tessellate
    a = LevelShape((0.0, 0.0, 2.0))
    b = LevelShape((50.0, 0.0, 2.0))
    letters = [geo.edges_of(m._lettering)[0].TShape() for m in (a, b)]
    assert letters[0] == letters[1]
    mesh = tessellate(b)
    assert len(mesh.triangles)
    assert mesh.vertices[:, 0].min() > 40.0
