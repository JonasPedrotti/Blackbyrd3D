"""An Alt drag of a whole plan starts at once.

It copied sixteen thousand curves as the button went down and moved the
copies as it came up, over a second each time. From COPY_LATER_FROM objects
on, the drag carries a picture of them and the copies are made once, where
it ends.
"""

import numpy as np
import pytest
from PySide6.QtCore import Qt

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import scene as scene_mod
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.core.soundness import shapes_of, unsound_change
from blackbyrd3d.ui import gumball as gumball_mod

ALT = Qt.KeyboardModifier.AltModifier


@pytest.fixture
def vp(_qapp, monkeypatch):
    from blackbyrd3d.ui.viewport import Viewport
    monkeypatch.setattr(gumball_mod, "COPY_LATER_FROM", 3)
    scene = Scene()
    view = Viewport(scene, SelectionManager(scene))
    view.resize(900, 700)
    view.grid_snap = False
    view.history = History(scene)
    for i in range(4):
        scene.add(g.make_line((i, 0, 0), (i, 5, 0)), group_id="plan",
                  color=(1.0, 0.0, 0.0))
    view.selection.set([o.id for o in scene.all()])
    return view


def _boxes(objs):
    return np.array([o.bbox() for o in objs], float)


def _alt(vp, handle=("move", 0)):
    assert vp.gumball.begin_drag(handle, 450, 350, ALT)
    return np.asarray(vp.gumball.drag["axes"][handle[1]], float)


def test_the_copies_are_made_as_the_drag_ends(vp):
    scene = vp.scene
    held = scene.all()
    was = _boxes(held)
    axis = _alt(vp)
    vp.gumball.apply_scalar(25.0)
    assert scene.all() == held
    assert set(vp.selection.live_preview) == {o.id for o in held}
    assert vp.selection.live_copies
    vp.gumball.end_drag()
    assert len(scene.all()) == 8
    copies = [scene.get(i) for i in vp.selection.ids]
    assert {o.id for o in copies}.isdisjoint(o.id for o in held)
    assert [scene.get(o.id) for o in held] == held
    np.testing.assert_allclose(_boxes(copies), was + axis * 25.0, atol=1e-5)
    assert len({o.group_id for o in copies}) == 1
    assert copies[0].group_id != "plan"
    assert all(o.color == (1.0, 0.0, 0.0) and o.kind == "curve"
               for o in copies)


def test_the_copy_is_one_step_to_undo(vp):
    _alt(vp)
    vp.gumball.apply_scalar(25.0)
    vp.gumball.end_drag()
    vp.history.undo()
    assert len(vp.scene.all()) == 4


@pytest.mark.parametrize("handle, value", [(("rot", 2), 90.0),
                                           (("scale", 0), 2.0)])
def test_turning_and_scaling_copy_as_well(vp, handle, value):
    was = _boxes(vp.scene.all())
    _alt(vp, handle)
    vp.gumball.apply_scalar(value)
    vp.gumball.end_drag()
    assert len(vp.scene.all()) == 8
    np.testing.assert_allclose(_boxes(vp.scene.all()[:4]), was)
    assert not np.allclose(_boxes(vp.scene.all()[4:]), was, atol=1e-3)


@pytest.mark.parametrize("handle, value", [(("move", 0), None),
                                           (("rot", 2), 360.0)])
def test_a_drag_back_where_it_began_copies_nothing(vp, handle, value):
    held = vp.scene.all()
    _alt(vp, handle)
    if value is not None:
        vp.gumball.apply_scalar(value)
    vp.gumball.end_drag()
    assert vp.scene.all() == held
    assert vp.gumball.drag is None
    assert set(vp.selection.ids) == {o.id for o in held}
    assert not vp.history.can_undo


def test_a_cancelled_drag_changes_nothing(vp):
    held = vp.scene.all()
    _alt(vp)
    vp.gumball.apply_scalar(25.0)
    vp.gumball.cancel_drag()
    assert vp.scene.all() == held
    assert vp.selection.live_preview is None


def test_one_that_refuses_leaves_the_others_copied(vp, monkeypatch):
    scene = vp.scene
    real = scene.copy

    def copy(objs, by=None, regroup=None):
        if by is not None:
            raise g.GeometryError("no")
        return real(objs)
    monkeypatch.setattr(scene, "copy", copy)
    was = _boxes(scene.all())
    axis = _alt(vp)
    vp.gumball.apply_scalar(10.0)
    vp.gumball.end_drag()
    assert len(scene.all()) == 8
    np.testing.assert_allclose(_boxes(scene.all()[4:]), was + axis * 10.0,
                               atol=1e-5)


def test_a_relocated_gumball_goes_along_with_the_copies(vp):
    vp.gumball._set_pivot((1.0, 2.0, 0.0))
    axis = _alt(vp)
    vp.gumball.apply_scalar(10.0)
    vp.gumball.end_drag()
    np.testing.assert_allclose(vp.gumball._pivot(),
                               np.array([1.0, 2.0, 0.0]) + axis * 10.0)


def test_what_is_copied_can_be_snapped_to(vp):
    _alt(vp)
    assert not vp.gumball.drag["snap"][0]
    vp.gumball.cancel_drag()


def test_a_plain_drag_draws_no_originals(vp):
    assert vp.gumball.begin_drag(("move", 0), 450, 350,
                                 Qt.KeyboardModifier.NoModifier)
    vp.gumball.apply_scalar(5.0)
    assert not vp.selection.live_copies
    vp.gumball.end_drag()
    assert len(vp.scene.all()) == 4


def test_a_few_are_still_copied_at_once(vp, monkeypatch):
    monkeypatch.setattr(gumball_mod, "COPY_LATER_FROM", 5)
    _alt(vp)
    assert len(vp.scene.all()) == 8
    vp.gumball.cancel_drag()
    assert len(vp.scene.all()) == 4


def test_an_id_already_taken_is_not_given_again(monkeypatch):
    scene = Scene()
    first = scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    came = iter([bytes.fromhex(first.id), b"\1\2\3\4"])
    monkeypatch.setattr(scene_mod.os, "urandom", lambda n: next(came))
    second = scene.add(g.make_line((0, 0, 0), (2, 0, 0)))
    assert second.id == "01020304"
    assert len(scene.all()) == 2


def test_copies_of_sound_curves_are_not_looked_into(monkeypatch):
    from blackbyrd3d.core import soundness
    scene = Scene()
    line = scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    before = shapes_of(scene)
    scene.copy([line], by=(5.0, 0.0, 0.0))
    monkeypatch.setattr(soundness.geometry, "defect",
                        lambda _s: pytest.fail("looked into"))
    monkeypatch.setattr(soundness, "_geometry_hash",
                        lambda _s: pytest.fail("hashed"))
    assert unsound_change(scene, before) is None
