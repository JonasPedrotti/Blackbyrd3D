"""A cutter grazing an object, a hair off its edge, shaves off slivers:
trim keeps none of them, and an object it only grazes is left alone."""

import pytest

import blackbyrd3d.commands  # registers all commands  # noqa: F401
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


@pytest.fixture
def env():
    scene = Scene()
    selection = SelectionManager(scene)
    history = History(scene)
    ctx = CommandContext(scene, selection, history)
    said = []
    ctx.echo = lambda msg, *a, **k: said.append(msg)
    return scene, CommandProcessor(ctx), said


def _plate(scene):
    return scene.add(g.corner_surface(
        [(0, 0, 0), (10, 0, 0), (10, 0, 5), (0, 0, 5)]), name="Plate")


def _grazing(scene):
    """Near the plate's right edge, crossing it half a tolerance off."""
    return scene.add(g.corner_surface(
        [(10.0005, -1, -1), (10.0005, 1, -1),
         (9.9995, 1, 6), (9.9995, -1, 6)]), name="Grazing")


def _trim(proc, cutters, target, at):
    proc.run("trim")
    for c in cutters:
        proc.click_object(c.id)
    proc.finish_selection()
    proc.click_object(target.id, at=at)
    proc.finish_selection()


def test_a_grazed_object_is_left_alone(env):
    scene, proc, said = env
    plate = _plate(scene)
    grazing = _grazing(scene)
    _trim(proc, [grazing], plate, at=(5, 0, 2))
    assert scene.get(plate.id) is not None
    assert len(scene.all()) == 2
    assert any("already ends at the cutters" in m for m in said)


def test_trim_keeps_no_sliver(env):
    scene, proc, _said = env
    plate = _plate(scene)
    grazing = _grazing(scene)
    middle = scene.add(g.corner_surface(
        [(5, -1, -1), (5, 1, -1), (5, 1, 6), (5, -1, 6)]), name="Middle")
    _trim(proc, [grazing, middle], plate, at=(2, 0, 2))
    kept = [o for o in scene.all() if o.name == "Plate"]
    assert len(kept) == 1, "the right half, and no sliver beside it"
    assert g.surface_area(kept[0].shape) == pytest.approx(25, abs=0.01)
