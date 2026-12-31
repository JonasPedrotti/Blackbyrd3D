"""Wyrm's Line component: the straight line between two points."""

from __future__ import annotations

import pytest

from blackbyrd3d.core import geometry as geo
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.wyrm import Graph
from blackbyrd3d.core.wyrm.components import find_components
from blackbyrd3d.core.wyrm.tree import Tree


def _line(xs):
    graph = Graph()
    a = graph.add_node("construct_point")
    b = graph.add_node("construct_point")
    b.set_internal("X", Tree.of(xs))
    line = graph.add_node("line")
    graph.connect(a.id, "Point", line.id, "A")
    graph.connect(b.id, "Point", line.id, "B")
    return graph.solve(Scene())[line.id]


def test_a_line_runs_from_a_to_each_b():
    lines = list(_line([3.0, 5.0]).outputs["L"])
    assert [geo.shape_kind(s) for s in lines] == ["curve", "curve"]
    assert [geo.bbox(s)[1][0] for s in lines] == pytest.approx([3.0, 5.0],
                                                               abs=1e-3)


def test_two_points_in_one_place_make_no_line():
    result = _line([0.0])
    assert result.status != "ok"
    assert "same point" in result.message
    assert not len(result.outputs.get("L", ()))


@pytest.mark.parametrize("text", ["line", "ln", "line2pt", "line 2pt"])
def test_line_is_found_by_its_grasshopper_names(text):
    assert find_components(text)[0] == "line"
