"""A corner put exactly on the next one left a segment without length.

The move is refused with a message instead, and the curve stays as it was.
"""

import numpy as np
import pytest
from PySide6.QtCore import Qt

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport

CORNERS = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (20, 10, 0)]


@pytest.fixture
def env():
    scene = Scene()
    sel = SelectionManager(scene)
    vp = Viewport(scene, sel)
    vp.resize(800, 600)
    vp.set_view("top")
    vp.camera.target = np.array([10.0, 5.0, 0.0])
    vp.camera.distance = 60.0
    vp.history = History(scene)
    said = []
    vp.gumball._echo = said.append
    ctx = CommandContext(scene, sel, vp.history, viewport=vp)
    ctx.echo = said.append
    obj = scene.add(g.make_polyline(CORNERS))
    vp.cv_enabled.add(obj.id)
    return vp, obj, said, CommandProcessor(ctx)


def _points(vp, obj):
    return g.get_control_points(vp.scene.get(obj.id).shape)


def _hold(vp, obj, kind):
    index = (1 if kind == "cv" else
             next(i for i, p in enumerate(g.curve_points(obj.shape))
                  if np.allclose(p, CORNERS[1])))
    vp.selection.toggle_subobject(obj.id, kind, index)


def _drag(vp, value):
    """The held corner along Y by `value`."""
    gb = vp.gumball
    x, y = vp.camera.project(np.asarray([CORNERS[1]], float), vp.width(),
                             vp.height())[0][:2]
    assert gb.begin_drag(("move", 1), float(x), float(y),
                         Qt.KeyboardModifier.NoModifier)
    gb.apply_scalar(value)


@pytest.mark.parametrize("kind", ["cv", "vertex"])
def test_the_gumball_refuses_and_says_so(env, kind):
    vp, obj, said, _proc = env
    _hold(vp, obj, kind)
    _drag(vp, 10.0)
    vp.gumball.end_drag()
    assert np.allclose(_points(vp, obj), CORNERS)
    assert any("neighbouring" in s for s in said), said
    assert vp.gumball.drag is None
    assert not vp.history.can_undo


@pytest.mark.parametrize("kind", ["cv", "vertex"])
def test_a_drag_past_the_neighbour_goes_on(env, kind):
    vp, obj, said, _proc = env
    _hold(vp, obj, kind)
    _drag(vp, 10.0)
    vp.gumball.apply_scalar(12.0)
    vp.gumball.end_drag()
    assert np.allclose(_points(vp, obj)[1], (10, 12, 0))
    assert not said


@pytest.mark.parametrize("kind", ["cv", "vertex"])
def test_move_refuses_and_says_so(env, kind):
    vp, obj, said, proc = env
    _hold(vp, obj, kind)
    proc.run("move")
    proc.provide_text("0,0")
    proc.provide_text("0,10")
    assert not proc.busy
    assert np.allclose(_points(vp, obj), CORNERS)
    assert any("neighbouring" in s for s in said), said
    assert not any(s.startswith("Moved") for s in said), said
