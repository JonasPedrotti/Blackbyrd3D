"""Curve and InterpCrv take a start and an end tangent.

StartTangent is offered right after the first point and asks for a
direction; EndTangent appears once there are two points, asks for the
arriving direction and finishes the curve on the spot.
"""

import math

import pytest

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from OCP.BRepAdaptor import BRepAdaptor_Curve


@pytest.fixture
def env():
    scene = Scene()
    ctx = CommandContext(scene, SelectionManager(scene), History(scene))
    return scene, CommandProcessor(ctx)


def _tangents(shape):
    c = BRepAdaptor_Curve(shape)

    def unit(v):
        n = math.hypot(v.X(), v.Y(), v.Z())
        return (v.X() / n, v.Y() / n, v.Z() / n)
    return (unit(c.DN(c.FirstParameter(), 1)),
            unit(c.DN(c.LastParameter(), 1)))


@pytest.mark.parametrize("name", ["curve", "interpcrv"])
def test_both_tangents_and_end_tangent_finishes(env, name):
    scene, proc = env
    proc.run(name)
    proc.provide_text("0,0")
    proc.provide_text("StartTangent")
    proc.provide_text("0,5")
    proc.provide_text("10,0")
    proc.provide_text("20,5")
    proc.provide_text("EndTangent")
    proc.provide_text("25,5")
    assert not proc.busy, "EndTangent should finish the command"
    t0, t1 = _tangents(scene.all()[0].shape)
    assert t0 == pytest.approx((0, 1, 0), abs=1e-6)
    assert t1 == pytest.approx((1, 0, 0), abs=1e-6)


@pytest.mark.parametrize("name", ["curve", "interpcrv"])
def test_start_tangent_only_then_enter(env, name):
    scene, proc = env
    proc.run(name)
    proc.provide_text("0,0")
    proc.provide_text("StartTangent")
    proc.provide_text("0,5")
    proc.provide_text("10,0")
    proc.provide_text("")
    assert not proc.busy
    t0, _ = _tangents(scene.all()[0].shape)
    assert t0 == pytest.approx((0, 1, 0), abs=1e-6)


@pytest.mark.parametrize("name", ["curve", "interpcrv"])
def test_end_tangent_without_start_tangent(env, name):
    scene, proc = env
    proc.run(name)
    for p in ("0,0", "10,0", "EndTangent", "10,-5"):
        proc.provide_text(p)
    assert not proc.busy
    _, t1 = _tangents(scene.all()[0].shape)
    assert t1 == pytest.approx((0, -1, 0), abs=1e-6)


@pytest.mark.parametrize("name", ["curve", "interpcrv"])
def test_tangent_prompts_draw_their_band_as_a_tangent(env, name):
    _scene, proc = env
    proc.run(name)
    proc.provide_text("0,0")
    assert not proc.request.rubber_tangent
    proc.provide_text("StartTangent")
    assert proc.request.rubber_tangent
    proc.provide_text("0,5")
    assert not proc.request.rubber_tangent
    proc.provide_text("10,0")
    proc.provide_text("EndTangent")
    assert proc.request.rubber_tangent

