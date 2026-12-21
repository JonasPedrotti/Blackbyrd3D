"""A mesh in a hidden-line detail: its edges are drawn, hidden by what stands
in front of them, and it hides what stands behind it."""

from __future__ import annotations

import math

import numpy as np
import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import mesh_lines as ml
from blackbyrd3d.core.layout import DetailView, Layout
from blackbyrd3d.core.mesh import MeshShape
from blackbyrd3d.core.tessellate import tessellate
from blackbyrd3d.ui.camera import STANDARD_VIEWS


def _mesh(shape, faceted=False):
    dm = tessellate(shape)
    return MeshShape(np.asarray(dm.vertices, float), dm.triangles,
                     faceted=faceted)


def _box(x, y, z, dx=10.0, dy=10.0, dz=10.0, **kw):
    return _mesh(g.make_box((x, y, z), dx, dy, dz), **kw)


@pytest.fixture
def sheet():
    w = MainWindow()

    def lines(*shapes, view="front", show_hidden=True, **detail):
        ids = [w.scene.add(s).id for s in shapes]
        az, el = (STANDARD_VIEWS[view] if isinstance(view, str)
                  else map(math.radians, view))
        det = DetailView(x=10.0, y=10.0, w=200.0, h=150.0, azimuth=az,
                         elevation=el, target=[0.0, 0.0, 0.0],
                         scale_denom=1.0, display_mode="technical",
                         show_hidden=show_hidden, **detail)
        lay = Layout(name="Sheet1")
        lay.details.append(det)
        w.scene.layouts.append(lay)
        w.switch_space(lay.id)
        data = w.viewport.layout_view._detail_hlr(det)
        by_id = {oid: polys for oid, _lt, polys in data["visible_by_obj"]}
        return [by_id.get(i, []) for i in ids], data

    lines.window = w
    yield lines
    w.mark_saved()
    w.close()


def _length(polys) -> float:
    return sum(float(np.linalg.norm(np.diff(np.asarray(p)[:, :2], axis=0),
                                    axis=1).sum()) for p in polys)


ISO = (-60.0, 30.0)


def test_a_mesh_box_is_drawn_like_a_solid_one(sheet):
    (mesh,), data = sheet(_box(0, 0, 0), view=ISO)
    hidden = _length(data["hidden"])
    (solid,), other = sheet(g.make_box((50, 0, 0), 10, 10, 10), view=ISO,
                            hidden_objects=[o.id for o in
                                            sheet.window.scene.all()])
    assert len(mesh) == 9
    assert _length(mesh) == pytest.approx(_length(solid), rel=1e-4)
    assert hidden == pytest.approx(_length(other["hidden"]), rel=1e-4)


def test_a_faceted_mesh_shows_every_triangle(sheet):
    (mesh,), _data = sheet(_box(0, 0, 0, faceted=True), view=ISO)
    assert len(mesh) == 12          # nine edges and three diagonals


def test_a_smooth_ball_shows_its_outline(sheet):
    (ball,), _data = sheet(_mesh(g.make_sphere((0, 0, 0), 10)), view=ISO)
    assert _length(ball) == pytest.approx(2 * math.pi * 10, rel=0.03)


def test_a_mesh_hides_the_solid_behind_it(sheet):
    # seen from the front, the mesh stands over the left half of the solid
    (_mesh_lines, solid), data = sheet(
        _box(-5, -20, -5, 10, 5, 20), g.make_box((0, 0, 0), 10, 10, 10))
    # half of the top and bottom edges and the right side are left
    seen = np.concatenate([np.asarray(p)[:, 0] for p in solid])
    assert seen.min() == pytest.approx(5.0, abs=1e-2)
    behind = np.concatenate([np.asarray(p)[:, 0] for p in data["hidden"]])
    assert behind.min() < 0.1


def test_a_solid_hides_the_mesh_behind_it(sheet):
    (mesh, _solid), _data = sheet(
        _box(0, 0, 0), g.make_box((-5, -20, -5), 10, 5, 20))
    seen = np.concatenate([np.asarray(p)[:, 0] for p in mesh])
    assert seen.min() == pytest.approx(5.0, abs=1e-2)


def test_a_polyline_covered_in_the_middle_stays_two_runs():
    poly = np.array([[0, 0, 0], [5, 0, 0], [10, 0, 0], [10, 5, 0]], float)
    lid = np.array([[[2, -1, 1], [4, -1, 1], [2, 9, 1]],
                    [[4, -1, 1], [4, 9, 1], [2, 9, 1]]], float)
    seen, behind = ml.split_polylines([poly], lid, 1e-6)
    assert [len(p) for _i, p in seen] == [2, 4]
    assert np.allclose(behind[0][1][:, 0], [2, 4])


def test_a_section_takes_the_front_of_a_mesh_away(sheet):
    # cut through y = 5, seen from the front: the outline of the cut
    (mesh,), _data = sheet(_box(0, 0, 0), section_offset=-5.0)
    assert min(np.asarray(p)[:, 2].max() for p in mesh) <= -5 + 1e-6
    assert max(np.asarray(p)[:, 2].max() for p in mesh) <= -5 + 1e-6
    assert _length(mesh) >= 40 - 1e-3


def test_cutting_triangles_keeps_the_area_on_the_far_side():
    rng = np.random.default_rng(3)
    tris = rng.uniform(-1, 1, (200, 3, 3))
    n = np.array([0.0, 0.0, 1.0])

    def area(t):
        return np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]),
                              axis=1).sum()

    below, seam = ml.cut_triangles(tris, (0, 0, 0), n)
    above, _ = ml.cut_triangles(tris, (0, 0, 0), -n)
    assert area(below) + area(above) == pytest.approx(area(tris))
    assert below[:, :, 2].max() < 1e-12
    assert np.abs(seam[:, :, 2]).max() < 1e-12


def test_what_is_covered_matches_a_test_point_by_point():
    rng = np.random.default_rng(1)
    middle = rng.uniform(-10, 10, (300, 1, 3))
    tris = middle + rng.normal(0, 1, (300, 3, 3)) * rng.choice(
        [0.2, 1, 6], (300, 1, 1))
    segs = rng.uniform(-10, 10, (80, 2, 3))
    seg, t0, t1 = ml.covered(segs, tris, 1e-9)
    for s in range(len(segs)):
        for t in rng.uniform(0, 1, 12):
            p = segs[s, 0] + (segs[s, 1] - segs[s, 0]) * t
            a, b, c = (tris[:, k] - p for k in range(3))
            w = [u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
                 for u, v in ((b, c), (c, a), (a, b))]
            inside = ((np.array(w) > 0).all(0) | (np.array(w) < 0).all(0))
            z = sum(k * q[:, 2] for k, q in zip(w, (a, b, c))) / sum(w)
            truth = bool((inside & (z > 0)).any())
            mine = seg == s
            assert truth == bool(((t0[mine] <= t) & (t <= t1[mine])).any())


def test_a_mesh_has_a_print_width_to_set(sheet):
    w = sheet.window
    obj = w.scene.add(_box(0, 0, 0))
    w.scene.update(obj.id, print_width=0.5)
    _lines, data = sheet(g.make_line((30, 0, 0), (40, 0, 0)))
    assert 0.5 in {width for width, _lt, polys in data["visible_groups"]
                   if polys}


def test_a_large_terrain_is_worked_out_in_seconds():
    import time
    n = 220
    x, y = np.meshgrid(np.linspace(0, 100, n), np.linspace(0, 100, n))
    z = 6 * np.sin(x / 6) * np.cos(y / 8)
    v = np.column_stack([x.ravel(), y.ravel(), z.ravel()])
    i = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    tris = np.concatenate([np.column_stack([i, i + 1, i + n]),
                           np.column_stack([i + 1, i + n + 1, i + n])])
    mesh = MeshShape(v, tris, faceted=True)
    segs = mesh.feature_edges()
    d = np.array([0.0, -math.cos(.3), math.sin(.3)])
    up = np.cross((1.0, 0, 0), -d)
    start = time.perf_counter()
    seen, _behind = ml.split(ml.to_view(segs, (0, 0, 0), (1, 0, 0), up, d),
                             ml.to_view(v, (0, 0, 0), (1, 0, 0), up,
                                        d)[tris], 1e-3)
    took = time.perf_counter() - start
    print(len(tris), "triangles", took, "s", flush=True)
    assert len(seen[0]) and took < 20


def test_a_mesh_with_too_many_facets_is_drawn_by_its_outline(sheet,
                                                              monkeypatch):
    monkeypatch.setattr(ml, "FACETED_EDGES_UP_TO", 10)
    (mesh,), _data = sheet(_box(0, 0, 0, faceted=True), view=ISO)
    assert len(mesh) == 9


def test_a_mesh_plots_finer_until_it_or_its_layer_says(sheet):
    from blackbyrd3d.core.scene import MESH_PRINT_MM
    scene = sheet.window.scene
    mesh = scene.add(_box(0, 0, 0))
    box = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    assert scene.print_width_of(mesh) == MESH_PRINT_MM
    assert scene.print_width_of(box) == 0.0
    scene.update(mesh.id, print_width=0.5)
    assert scene.print_width_of(scene.get(mesh.id)) == 0.5
    scene.update(mesh.id, print_width=None)
    scene.layers.set_print_width(mesh.layer_id, 0.35)
    assert scene.print_width_of(scene.get(mesh.id)) == 0.35


def test_a_solid_beside_a_mesh_keeps_its_own_width(sheet):
    from types import SimpleNamespace
    vp = sheet.window.viewport
    objs = [sheet.window.scene.add(s) for s in
            (_box(0, 0, 0), g.make_box((20, 0, 0), 1, 1, 1))]
    vp._gpu = {o.id: SimpleNamespace(plain=True, tri_count=3) for o in objs}
    vp._target = SimpleNamespace(px_per_mm=10.0)
    try:
        widths = [look[2] for _o, _g, look in
                  vp._batch_plan(objs, set(), "wireframe", True)]
    finally:
        vp._target, vp._gpu = None, {}
    assert widths == pytest.approx([0.9, 3.0])
