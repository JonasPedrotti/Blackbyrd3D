"""SetPt on whole joined curves: a Rhino file holds a polyline's straight
sides as NURBS, and a joined curve may have arcs in it."""

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g

SQUARE = [(0, 0, 1), (5, 0, 1), (5, 4, 2), (0, 4, 1)]


def _as_nurbs(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    return BRepBuilderAPI_NurbsConvert(shape, True).Shape()


def _mixed():
    return g.join_curves([g.make_line((0, 0, 0), (4, 0, 1)),
                          g.make_arc_3pt((4, 0, 1), (6, 2, 1), (4, 4, 1)),
                          g.make_line((4, 4, 1), (0, 4, 3))])


@pytest.mark.parametrize("closed", [True, False])
def test_a_polyline_of_nurbs_sides_goes_to_the_level(closed):
    nurbs = _as_nurbs(g.make_polyline(SQUARE, closed=closed))
    out = g.set_points(nurbs, (9, 9, 7.5), (False, False, True))
    assert g.is_closed_curve(out) == closed
    assert g.is_valid(out)
    found = np.array(g.vertex_points(out))
    assert np.allclose(found[:, 2], 7.5)
    assert {tuple(np.round(p[:2], 6)) for p in found} == {
        p[:2] for p in SQUARE}


def test_a_curve_with_an_arc_keeps_the_arc():
    out = g.set_points(_mixed(), (0, 0, 5), (False, False, True))
    assert g.is_valid(out) and len(g.edges_of(out)) == 3
    lo, hi = g.bbox(out)
    assert lo[2] == pytest.approx(5, abs=1e-5)
    assert hi[2] == pytest.approx(5, abs=1e-5)
    assert g.curve_length(out) == pytest.approx(8 + 2 * np.pi, abs=1e-6)


def test_a_side_pressed_to_a_point_goes_away():
    upright = g.join_curves([g.make_line((0, 0, 0), (0, 0, 3)),
                             g.make_arc_3pt((0, 0, 3), (2, 2, 3), (4, 0, 3))])
    out = g.set_points(upright, (0, 0, 1), (False, False, True))
    assert g.is_valid(out) and len(g.edges_of(out)) == 1


def test_setpt_moves_the_whole_curve_from_the_command(env):
    scene, selection, _history, _ctx, proc = env
    obj = scene.add(_as_nurbs(g.make_polyline(SQUARE, closed=True)))
    selection.set([obj.id])
    assert proc.run("setpt")
    proc.provide((1.0, 1.0, 12.0))
    lo, hi = g.bbox(scene.get(obj.id).shape)
    assert lo[2] == pytest.approx(12, abs=1e-5)
    assert hi[2] == pytest.approx(12, abs=1e-5)


def test_a_curve_with_an_arc_is_flattened_onto_the_cplane():
    out = g.project_to_plane(_mixed(), (0, 0, 0), (0, 0, 1))
    lo, hi = g.bbox(out)
    assert g.is_valid(out) and hi[2] - lo[2] < 1e-5


def test_the_axes_chosen_are_kept_until_the_program_closes(env):
    from blackbyrd3d.commands.base import CommandProcessor
    scene, selection, _history, ctx, proc = env
    obj = scene.add(g.make_polyline(SQUARE))

    def start(processor):
        selection.set([obj.id])
        assert processor.run("setpt")
        return [processor.option(a, "?") for a in "XYZ"]

    assert start(proc) == ["No", "No", "Yes"]
    assert proc.set_option("X", "Yes") and proc.set_option("Z", "No")
    proc.provide((3.0, 0.0, 9.0))
    lo, hi = g.bbox(scene.get(obj.id).shape)
    assert lo[0] == pytest.approx(3, abs=1e-5) == hi[0]
    assert hi[2] == pytest.approx(2, abs=1e-5)
    assert start(proc) == ["Yes", "No", "No"]
    proc.cancel()
    assert start(proc) == ["Yes", "No", "No"]
    proc.cancel()
    assert start(CommandProcessor(ctx)) == ["No", "No", "Yes"]
