"""Radius, diameter and angle dimensions are objects in the model, as the
linear dimension is.

A circle or arc is picked, then where the text goes; the arrow lands on
the circle on the way from its centre to the text. Any other curve is
measured by its circle of curvature at the click, as Rhino does. Radius
is a Type of the diameter dimension, and the toolbar's diameter button
gives it on a right-click. An angle is measured between two lines, or
three points, on the side its arc is put. They edit, move, scale, save
and export like the linear dimension. As the standards draw them, a
radius, diameter or angle starts with arrows, a new linear dimension with
ticks, and Properties switches either; arrows are filled, the
lines stopping where they start, and text inside a circle stands over its
line rather than across it.
"""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.dimension import (
    AngularDimensionShape, DiameterDimensionShape, DimensionShape,
    RadialDimensionShape,
)


def _radius(at=(40, 30, 0), **style):
    return RadialDimensionShape((0, 0, 0), (25, 0, 0), at, **style)


def _diameter(at=(40, 30, 0), **style):
    return DiameterDimensionShape((0, 0, 0), (25, 0, 0), at, **style)


def test_a_radius_dimension_measures_and_says_so():
    dim = _radius()
    assert isinstance(dim, DimensionShape)
    assert dim.measured == pytest.approx(25.0)
    assert dim.label == "R25.00"
    assert g.shape_kind(dim) == "curve"


def test_a_diameter_dimension_says_twice_the_radius():
    dim = _diameter()
    assert dim.measured == pytest.approx(50.0)
    assert dim.label == "Ø50.00"
    assert len(dim.arrow_points()) == 2


def test_the_arrow_lands_on_the_circle_toward_the_text():
    (tip,) = _radius(at=(0, 60, 0)).arrow_points()
    assert tip == pytest.approx((0, 25, 0))


@pytest.mark.parametrize("at", [(40, 30, 0), (5, 3, 0), (-40, 10, 0)])
def test_it_draws_inside_and_outside_the_circle(at):
    for dim in (_radius(at), _diameter(at)):
        assert len(dim.to_curves()) > 3


def test_decimals_and_suffix_change_what_it_says():
    assert _radius(decimals=0, suffix="mm").label == "R25 mm"


def test_scaled_it_measures_the_new_radius():
    m = np.eye(4)
    m[:3, :3] *= 2
    dim = _diameter(text_height=2.5).transformed(m)
    assert isinstance(dim, DiameterDimensionShape)
    assert dim.measured == pytest.approx(100.0)
    assert dim.text_height == pytest.approx(5.0)


def test_dragging_the_arrow_changes_the_radius():
    dim = _radius().with_control_point(0, (0, 40, 0))
    assert dim.measured == pytest.approx(40.0)


def test_it_survives_a_save():
    for dim in (_radius(decimals=1, arrow="tick"), _diameter(suffix="m")):
        back = g.shape_from_bytes(g.shape_to_bytes(dim))
        assert type(back) is type(dim)
        assert back.label == dim.label
        assert back.style == dim.style


def test_it_snaps_to_its_centre():
    from blackbyrd3d.core.snaps import snap_points_for
    assert any(kind == "center" and np.allclose(p, (0, 0, 0))
               for p, kind in snap_points_for(_radius()))


def test_it_lies_in_the_circles_plane():
    dim = RadialDimensionShape((0, 0, 0), (25, 0, 0), (40, 0, 30),
                               normal=(0, -1, 0))
    assert dim.measured == pytest.approx(25.0)
    _o, along, _across, normal = dim.frame()
    assert along == pytest.approx((1, 0, 0))
    assert abs(normal[1]) == pytest.approx(1.0)


def test_a_file_with_one_asks_for_the_release_that_reads_it(tmp_path):
    import json
    import zipfile
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native
    scene = Scene()
    scene.add(_diameter(), name="Dimension")
    path = str(tmp_path / "radial.byrd")
    native.save_scene(scene, path)
    doc = json.loads(zipfile.ZipFile(path).read("document.json"))
    assert doc["version"] == 14
    back = Scene()
    native.load_scene(back, path)
    (obj,) = back.all()
    assert isinstance(obj.shape, DiameterDimensionShape)


def test_it_exports_to_dxf_as_a_radial_dimension(tmp_path):
    import ezdxf
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio.dxf import export_dxf
    scene = Scene()
    scene.add(_radius(), name="Dimension")
    scene.add(_diameter(), name="Dimension")
    path = str(tmp_path / "radial.dxf")
    export_dxf(scene, path)
    found = sorted((int(e.dimtype) & 7, round(e.get_measurement(), 6))
                   for e in ezdxf.readfile(path).modelspace()
                   .query("DIMENSION"))
    assert found == [(3, 50.0), (4, 25.0)]


# --- the commands ----------------------------------------------------------

def _run(env, command, curve, at, click):
    scene, sel, _hist, _ctx, proc = env
    obj = scene.add(curve, name="curve")
    proc.run(command)
    proc.click_object(obj.id, at=click)
    proc.provide(at)
    dims = [o for o in scene.all() if isinstance(o.shape, DimensionShape)]
    assert sel.ids == [dims[-1].id]
    return dims[-1].shape


def test_dimradius_measures_a_circle(env):
    dim = _run(env, "dimradius", g.make_circle((10, 5, 0), 12),
               (40.0, 30.0, 0.0), (22.0, 5.0, 0.0))
    assert type(dim) is RadialDimensionShape
    assert dim.measured == pytest.approx(12.0)
    assert dim.center == pytest.approx((10, 5, 0))


def test_type_radius_makes_dimdiameter_a_radius(env):
    scene, _sel, _hist, _ctx, proc = env
    obj = scene.add(g.make_circle((0, 0, 0), 10), name="curve")
    proc.run("dimdiameter")
    proc.set_option("Type", "Radius")
    proc.click_object(obj.id, at=(10.0, 0.0, 0.0))
    proc.provide((20.0, 20.0, 0.0))
    (dim,) = [o.shape for o in scene.all()
              if isinstance(o.shape, DimensionShape)]
    assert type(dim) is RadialDimensionShape


def test_a_new_linear_dimension_starts_with_ticks(env):
    scene, _sel, _hist, _ctx, proc = env
    scene.add(_angle(arrow="arrow"), name="Dimension")
    proc.run("dim")
    proc.provide((0.0, 50.0, 0.0))
    proc.provide((30.0, 50.0, 0.0))
    proc.provide((10.0, 60.0, 0.0))
    assert scene.all()[-1].shape.arrow == "tick"


def test_a_new_angle_starts_with_arrows(env):
    scene, _sel, _hist, _ctx, proc = env
    scene.add(_radius(arrow="tick"), name="Dimension")
    proc.run("dimangle")
    proc.finish_selection()
    for p in ((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0),
              (8.0, 3.0, 0.0)):
        proc.provide(p)
    assert scene.all()[-1].shape.arrow == "arrow"


def test_a_new_radius_starts_with_arrows(env):
    scene, _sel, _hist, _ctx, proc = env
    scene.add(_angle(arrow="tick"), name="Dimension")
    dim = _run(env, "dimradius", g.make_circle((50, 0, 0), 10),
               (80.0, 20.0, 0.0), (60.0, 0.0, 0.0))
    assert dim.arrow == "arrow"


def test_arrowheads_are_filled():
    for dim, heads in ((_radius(arrow="arrow", text=" "), 1),
                       (_diameter(arrow="arrow", text=" "), 2),
                       (_angle(arrow="arrow", text=" "), 2),
                       (DimensionShape((0, 0, 0), (100, 0, 0), (0, 20, 0),
                                       arrow="arrow", text=" "), 2)):
        assert len(g.faces_of(dim.fill())) == heads
        assert dim.edited(arrow="tick").fill() is None


def test_with_arrows_the_line_stops_where_they_start():
    dim = DimensionShape((0, 0, 0), (100, 0, 0), (0, 20, 0),
                         arrow="arrow", arrow_size=5)
    lines = [g.curve_endpoints(e) for e in g.edges_of(dim._linework)
             if abs(g.curve_endpoints(e)[0][1] - 20) < 1e-9
             and abs(g.curve_endpoints(e)[1][1] - 20) < 1e-9
             and abs(g.curve_endpoints(e)[0][0]
                     - g.curve_endpoints(e)[1][0]) > 50]
    ((a, b),) = lines
    assert sorted((a[0], b[0])) == pytest.approx([5, 95])


def test_dimdiameter_measures_an_arc(env):
    arc = g.make_arc_3pt((0, 0, 0), (10, 10, 0), (20, 0, 0))
    dim = _run(env, "dimdiameter", arc, (30.0, 20.0, 0.0),
               (10.0, 10.0, 0.0))
    assert type(dim) is DiameterDimensionShape
    assert dim.measured == pytest.approx(20.0)


def test_a_circle_standing_up_is_dimensioned_in_its_own_plane(env):
    circle = g.make_circle((0, 0, 0), 8, normal=(0, 1, 0))
    dim = _run(env, "dimradius", circle, (20.0, 0.0, 0.0), (8.0, 0.0, 0.0))
    assert dim.measured == pytest.approx(8.0)
    assert abs(dim.normal[1]) == pytest.approx(1.0)


# --- angles ----------------------------------------------------------------

def _angle(at=(30, 20, 0), **style):
    return AngularDimensionShape((0, 0, 0), (50, 0, 0), (30, 40, 0), at,
                                 **style)


def test_an_angle_dimension_measures_degrees():
    dim = _angle()
    assert dim.measured == pytest.approx(53.130102, abs=1e-5)
    assert dim.label == "53.13°"
    assert isinstance(dim, DimensionShape)


def test_where_the_arc_goes_picks_the_angle():
    assert _angle(at=(-30, 10, 0)).measured == pytest.approx(
        180 - 53.130102, abs=1e-5)
    assert _angle(at=(-20, -15, 0)).measured == pytest.approx(
        53.130102, abs=1e-5)


def test_an_angle_survives_a_save_and_a_turn():
    dim = _angle(decimals=0)
    back = g.shape_from_bytes(g.shape_to_bytes(dim))
    assert type(back) is AngularDimensionShape and back.label == "53°"
    quarter_turn = np.array([[0, -1, 0, 0], [1, 0, 0, 0],
                             [0, 0, 1, 0], [0, 0, 0, 1.]])
    turned = dim.transformed(quarter_turn)
    assert turned.measured == pytest.approx(dim.measured)


def test_an_angle_exports_to_dxf(tmp_path):
    import ezdxf
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio.dxf import export_dxf
    scene = Scene()
    scene.add(_angle(), name="Dimension")
    path = str(tmp_path / "angle.dxf")
    export_dxf(scene, path)
    (dim,) = ezdxf.readfile(path).modelspace().query("DIMENSION")
    assert int(dim.dimtype) & 7 == 5


def test_dimangle_between_two_lines(env):
    scene, sel, _hist, _ctx, proc = env
    a = scene.add(g.make_line((0, 0, 0), (50, 0, 0)), name="a")
    b = scene.add(g.make_line((10, 10, 0), (10, 50, 0)), name="b")
    proc.run("dimangle")
    proc.click_object(a.id, at=(40.0, 0.0, 0.0))
    proc.click_object(b.id, at=(10.0, 40.0, 0.0))
    proc.provide((30.0, 20.0, 0.0))
    (dim,) = [o for o in scene.all()
              if isinstance(o.shape, AngularDimensionShape)]
    assert dim.shape.measured == pytest.approx(90.0)
    assert dim.shape.vertex == pytest.approx((10, 0, 0))
    assert sel.ids == [dim.id]


def test_dimangle_from_three_points(env):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("dimangle")
    proc.finish_selection()
    proc.provide((0.0, 0.0, 0.0))
    proc.provide((10.0, 0.0, 0.0))
    proc.provide((10.0, 10.0, 0.0))
    proc.provide((8.0, 3.0, 0.0))
    (dim,) = [o.shape for o in scene.all()
              if isinstance(o.shape, AngularDimensionShape)]
    assert dim.measured == pytest.approx(45.0)
