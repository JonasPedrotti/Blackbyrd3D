"""BooleanUnion caps an open polysurface before it unions.

A roof traced as a polysurface open at both gable ends is no solid, and a
union with it failed with no more than "Boolean union failed". The union
now caps every open polysurface it is given first, as Cap would, and says
so. One that cannot be closed goes in as it is, and a single surface is
left open: surfaces in space union into one polysurface, as before.
"""

from __future__ import annotations

import pytest

from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


@pytest.fixture
def env():
    scene = Scene()
    sel = SelectionManager(scene)
    ctx = CommandContext(scene, sel, History(scene))
    said = []
    ctx.add_echo_listener(said.append)
    return scene, sel, CommandProcessor(ctx), said


def _face(*points):
    return g.planar_face(g.make_polyline(list(points), closed=True))


def _open_box(x: float):
    """A 1-cube at `x` without its top."""
    return g.join_surfaces([
        _face((x, 0, 0), (x, 1, 0), (x + 1, 1, 0), (x + 1, 0, 0)),
        _face((x, 1, 0), (x, 0, 0), (x, 0, 1), (x, 1, 1)),
        _face((x + 1, 0, 0), (x + 1, 1, 0), (x + 1, 1, 1), (x + 1, 0, 1)),
        _face((x + 1, 1, 0), (x, 1, 0), (x, 1, 1), (x + 1, 1, 1)),
        _face((x, 0, 0), (x + 1, 0, 0), (x + 1, 0, 1), (x, 0, 1)),
    ])


def _union(env, *shapes):
    scene, sel, proc, said = env
    sel.set([scene.add(s).id for s in shapes])
    proc.run("booleanunion")
    proc.finish_selection()
    return list(scene.all()), said


def test_an_open_polysurface_is_capped_and_unioned(env):
    objs, said = _union(env, g.make_box((0.5, 0, 0), 1, 1, 1), _open_box(0))

    assert len(objs) == 1
    assert objs[0].kind == "solid"
    assert g.defect(objs[0].shape) is None
    assert g.volume(objs[0].shape) == pytest.approx(1.5)
    assert any("capping it first" in line for line in said)


def test_one_that_cannot_be_closed_goes_in_as_it_is(env):
    # flat: its outline is its own, no opening to close
    sheet = g.join_surfaces([
        _face((3, 0, 0), (4, 0, 0), (4, 1, 0), (3, 1, 0)),
        _face((4, 0, 0), (5, 0, 0), (5, 1, 0), (4, 1, 0))])
    objs, said = _union(env, g.make_box((0, 0, 0), 1, 1, 1), sheet)

    assert sorted(o.kind for o in objs) == ["solid", "surface"]
    assert any("could not be closed, unioned as it is" in line
               for line in said)


def test_single_surfaces_are_left_open(env):
    floor = _face((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))
    wall = _face((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))
    objs, said = _union(env, floor, wall)

    assert [o.kind for o in objs] == ["surface"]
    assert not any("capping" in line for line in said)
