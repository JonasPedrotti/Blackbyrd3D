"""A block in a slot, its front a hair askew to the wall's: the union left
a step of that hair, and merging the fronts across it broke the face."""

import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import occ

HAIR = 1e-4


def _wall_and_block(step):
    wall = g.boolean_difference(
        g.make_box((0.0, 0.0, 0.0), 10.0, 1.0, 10.0),
        g.make_box((4.0, -1.0, 3.0), 2.0, 3.0, 8.0))
    base = occ.BRepBuilderAPI_MakePolygon()
    for x, y in ((4.0, step), (6.0, 0.0), (6.0, 0.8), (4.0, 0.8)):
        base.Add(occ.gp_Pnt(x, y, 5.0))
    base.Close()
    block = BRepPrimAPI_MakePrism(
        occ.BRepBuilderAPI_MakeFace(base.Wire()).Face(),
        occ.gp_Vec(0.0, 0.0, 1.0)).Shape()
    # freeform sides, as Rhino keeps them, go to the kernel's merge
    return [BRepBuilderAPI_NurbsConvert(s, True).Shape()
            for s in (wall, g.unwrap_compound(block))]


@pytest.mark.parametrize("step", [HAIR, -HAIR])
def test_the_step_is_closed(step):
    merged = g.merge_coplanar_faces(g.union_all(_wall_and_block(step)))
    assert g.shape_kind(merged) == "solid" and g.is_valid(merged)
    assert g.volume(merged) == pytest.approx(87.6, abs=1e-3)


@pytest.mark.parametrize("step", [HAIR, -HAIR])
def test_merging_across_a_step_breaks_nothing(step):
    stepped = g.boolean_union(*_wall_and_block(step))
    assert g.is_valid(stepped)
    merged = g.merge_coplanar_faces(stepped)
    assert g.is_valid(merged)
    assert g.volume(merged) == pytest.approx(g.volume(stepped), abs=1e-3)
