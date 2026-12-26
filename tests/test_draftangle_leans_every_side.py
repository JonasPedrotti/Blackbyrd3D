"""draftangle gives a whole solid a draft angle at once, as ArtCAM's Add
Draft does for a relief: every side steeper than the angle to the CPlane's
Z leans to exactly that angle, holes widen upwards, and the Neutral option
decides whether the foot or the top keeps its size. Faces picked
beforehand are drafted alone, along a pull and about a neutral plane of
your choice."""

import math

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, \
    BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from blackbyrd3d.commands import solids_edit
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager

import blackbyrd3d.commands  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh_options(monkeypatch):
    monkeypatch.setattr(solids_edit, "_DRAFT_STICKY",
                        {"DraftAngle": "3", "Neutral": "Bottom"})


def _box(size=40.0, height=20.0):
    return BRepPrimAPI_MakeBox(size, size, height).Shape()


def _holed_box():
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20, 20, -1),
                                           gp_Dir(0, 0, 1)), 5, 30).Shape()
    return g.unwrap_compound(BRepAlgoAPI_Cut(_box(), hole).Shape())


def _run(shape, angle, neutral=None, preselected=False):
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    proc = CommandProcessor(ctx)
    obj = scene.add(shape)
    if preselected:
        ctx.selection.set([obj.id])
        proc.run("draftangle")
        if neutral:
            proc.provide_text(f"Neutral={neutral}")
        proc.provide_text(str(angle))
    else:
        proc.run("draftangle")
        proc.click_object(obj.id)
        if neutral:
            proc.provide_text(f"Neutral={neutral}")
        proc.provide_text(str(angle))
        proc.finish_selection()
    assert not proc.busy
    return scene.get(obj.id), ctx


def _section(shape, z):
    return sorted((g.bbox(w) for w in g.section_curves(shape, (0, 0, z),
                                                       (0, 0, 1))),
                  key=lambda b: b[1][0] - b[0][0], reverse=True)


def test_every_side_leans_in_and_the_foot_stays():
    obj, _ctx = _run(_box(), 5)
    inset = 19.9 * math.tan(math.radians(5))
    (lo, hi), = _section(obj.shape, 19.9)
    assert lo[0] == pytest.approx(inset, abs=1e-3)
    assert lo[1] == pytest.approx(inset, abs=1e-3)
    assert hi[0] == pytest.approx(40 - inset, abs=1e-3)
    (lo, hi), = _section(obj.shape, 0.01)
    assert lo[0] == pytest.approx(0.01 * math.tan(math.radians(5)), abs=1e-3)


def test_enter_after_selecting_drafts_with_the_options_as_they_stand():
    obj, _ctx = _run(_box(), 5, neutral="Top")
    (lo, hi), = _section(obj.shape, 0.01)
    assert lo[0] == pytest.approx(-19.99 * math.tan(math.radians(5)),
                                  abs=1e-3)
    assert solids_edit._DRAFT_STICKY == {"DraftAngle": "5", "Neutral": "Top"}


def test_solids_selected_beforehand_are_asked_the_angle():
    obj, _ctx = _run(_box(), 5, preselected=True)
    (lo, hi), = _section(obj.shape, 19.9)
    assert lo[0] == pytest.approx(19.9 * math.tan(math.radians(5)), abs=1e-3)


def test_an_angle_out_of_range_drafts_nothing():
    obj, ctx = _run(_box(), 95)
    assert g.volume(obj.shape) == pytest.approx(40 * 40 * 20)


def test_neutral_top_keeps_the_top_and_grows_the_foot():
    obj, _ctx = _run(_box(), 5, neutral="Top")
    (lo, hi), = _section(obj.shape, 19.99)
    assert lo[0] == pytest.approx(0.0, abs=1e-2)
    (lo, hi), = _section(obj.shape, 0.01)
    grow = 19.99 * math.tan(math.radians(5))
    assert lo[0] == pytest.approx(-grow, abs=1e-3)
    assert hi[0] == pytest.approx(40 + grow, abs=1e-3)


def test_a_hole_widens_upwards():
    obj, _ctx = _run(_holed_box(), 5)
    outer, hole = _section(obj.shape, 19.0)
    radius = 5 + 19.0 * math.tan(math.radians(5))
    assert hole[1][0] - hole[0][0] == pytest.approx(2 * radius, abs=1e-2)
    assert outer[0][0] == pytest.approx(19.0 * math.tan(math.radians(5)),
                                        abs=1e-3)


def _plate_with_boss():
    boss = BRepPrimAPI_MakeBox(gp_Pnt(10, 10, 10), 20, 20, 15).Shape()
    return g.unwrap_compound(BRepAlgoAPI_Fuse(_box(40, 10), boss).Shape())


def test_a_boss_keeps_the_outline_it_stands_on():
    obj, _ctx = _run(_plate_with_boss(), 5)
    (lo, hi), = _section(obj.shape, 10.001)
    assert lo[0] == pytest.approx(10, abs=1e-2)
    assert hi[0] == pytest.approx(30, abs=1e-2)


def test_with_neutral_top_a_boss_keeps_its_top_edge():
    obj, _ctx = _run(_plate_with_boss(), 5, neutral="Top")
    (lo, hi), = _section(obj.shape, 24.999)
    assert lo[0] == pytest.approx(10, abs=1e-2)
    grow = 15 * math.tan(math.radians(5))
    (lo, hi), = _section(obj.shape, 10.001)
    assert lo[0] == pytest.approx(10 - grow, abs=1e-2)


def test_a_round_part_becomes_a_frustum():
    cyl = BRepPrimAPI_MakeCylinder(10, 30).Shape()
    obj, _ctx = _run(cyl, 5)
    top = 10 - 30 * math.tan(math.radians(5))
    want = math.pi * 30 / 3 * (100 + top * top + 10 * top)
    assert g.volume(obj.shape) == pytest.approx(want, rel=1e-4)


def test_a_steeper_pull_follows_the_cplane():
    side = (0.0, 1.0, 0.0)
    shape, n, _skipped = g.draft_solid(_box(), side, 5)
    assert n == 4
    (mn, mx) = g.bbox(shape)
    assert mx[1] == pytest.approx(40, abs=1e-3)
    assert mx[2] == pytest.approx(20, abs=1e-3)


def test_faces_already_drafted_enough_are_left():
    once, _ctx = _run(_box(), 5)
    again, n, _skipped = g.draft_solid(once.shape, (0, 0, 1), 3)
    assert n == 0
    assert g.volume(again) == pytest.approx(g.volume(once.shape))


def test_a_sphere_has_nothing_the_kernel_can_lean():
    sphere = BRepPrimAPI_MakeSphere(10).Shape()
    obj, ctx = _run(sphere, 5)
    assert g.volume(obj.shape) == pytest.approx(g.volume(sphere))


def test_the_angle_must_lie_between_0_and_90():
    with pytest.raises(g.GeometryError):
        g.draft_solid(_box(), (0, 0, 1), 90)
    with pytest.raises(g.GeometryError):
        g.draft_solid(_box(), (0, 0, 1), 0)


def _face(shape, normal):
    return next(i for i, f in enumerate(g.faces_of(shape))
                if all(abs(a - b) < 1e-6
                       for a, b in zip(g.face_normal(f), normal)))


def _run_faces(shape, normals, angle, options=(), points=(), before=()):
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    proc = CommandProcessor(ctx)
    obj = scene.add(shape)
    ctx.selection.set_subobjects([(obj.id, "face", _face(shape, n))
                                  for n in normals])
    proc.run("draftangle")
    for step in before:
        if isinstance(step, str):
            proc.provide_text(step)
        else:
            proc.provide(step)
    for opt in options:
        proc.provide_text(opt)
    proc.provide_text(str(angle))
    for p in points:
        proc.provide(p)
    assert not proc.busy
    return scene.get(obj.id)


def test_a_picked_face_leans_alone():
    obj = _run_faces(_box(), [(-1, 0, 0)], 5)
    (lo, hi), = _section(obj.shape, 19.9)
    assert lo[0] == pytest.approx(19.9 * math.tan(math.radians(5)), abs=1e-3)
    assert lo[1] == pytest.approx(0, abs=1e-3)
    assert hi[0] == pytest.approx(40, abs=1e-3)


def test_a_neutral_plane_keeps_the_face_where_it_cuts_it():
    obj = _run_faces(_box(), [(-1, 0, 0)], 5, options=["Neutral=Plane"],
                     points=[(0, 0, 10)])
    lean = math.tan(math.radians(5))
    (lo, _hi), = _section(obj.shape, 10)
    assert lo[0] == pytest.approx(0, abs=1e-3)
    (lo, _hi), = _section(obj.shape, 0.01)
    assert lo[0] == pytest.approx(-9.99 * lean, abs=1e-3)
    assert g.volume(obj.shape) == pytest.approx(40 * 40 * 20, rel=1e-6)


def test_a_picked_pull_leans_the_face_along_it():
    obj = _run_faces(_box(), [(0, 0, 1)], 5,
                     before=["Pull", (0, 0, 0), (1, 0, 0)])
    lost = 40 * 40 * math.tan(math.radians(5)) / 2 * 40
    assert g.volume(obj.shape) == pytest.approx(40 * 40 * 20 - lost,
                                                rel=1e-6)


def test_a_cap_square_to_the_pull_cannot_lean():
    obj = _run_faces(_box(), [(0, 0, 1)], 5)
    assert g.volume(obj.shape) == pytest.approx(40 * 40 * 20)


def test_pull_can_be_drawn_before_picking_the_solids():
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    proc = CommandProcessor(ctx)
    obj = scene.add(_box())
    proc.run("draftangle")
    proc.provide_text("Pull")
    proc.provide((0, 0, 0))
    proc.provide((0, 1, 0))
    proc.click_object(obj.id)
    proc.provide_text("5")
    proc.finish_selection()
    assert not proc.busy
    (_mn, mx) = g.bbox(scene.get(obj.id).shape)
    assert mx[1] == pytest.approx(40, abs=1e-3)
    assert mx[2] == pytest.approx(20, abs=1e-3)
    assert g.volume(scene.get(obj.id).shape) < 40 * 40 * 20 - 1
