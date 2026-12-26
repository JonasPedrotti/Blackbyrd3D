"""No command leaves broken geometry in the drawing.

Every command that changes the model is checked when it ends: what it
made or remade must pass BRepCheck, have no edge of zero length, and be
no solid without volume or surface without area. If not, the drawing is
put back as it was and the command says why. Geometry that was broken
before the command touched it is let be, and so is what an import brings.
"""

from __future__ import annotations

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.Geom import Geom_Line
from OCP.gp import gp_Dir, gp_Pnt
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopoDS import TopoDS_Edge

from blackbyrd3d.commands.base import SelectReq, _REGISTRY, command
from blackbyrd3d.core import geometry as g


def _zero_edge():
    b = BRep_Builder()
    e = TopoDS_Edge()
    b.MakeEdge(e, Geom_Line(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), 1e-7)
    v = BRepBuilderAPI_MakeVertex(gp_Pnt(0, 0, 0)).Vertex()
    b.Add(e, v.Oriented(TopAbs_FORWARD))
    b.Add(e, v.Oriented(TopAbs_REVERSED))
    b.Range(e, 0.0, 1e-9)
    return e


def _flat_box():
    return BRepPrimAPI_MakeBox(1, 1, 2e-6).Shape()


def test_defect_names_what_is_wrong():
    assert g.defect(g.make_box((0, 0, 0), 1, 1, 1)) is None
    assert g.defect(_zero_edge()) == "an edge of zero length"
    assert g.defect(_flat_box()) == "a solid without volume"


def test_a_small_part_is_no_flat_one():
    # a millimetre cube in a drawing in metres has next to no volume
    assert g.defect(g.make_box((0, 0, 0), 1e-3, 1e-3, 1e-3)) is None


@pytest.fixture
def probes(env):
    scene, selection, history, ctx, proc = env
    said = []
    ctx.add_echo_listener(said.append)

    @command("makebroken")
    def _make(ctx):
        ctx.scene.add(_flat_box())
        yield from ()

    @command("remakebroken")
    def _remake(ctx):
        objs = yield SelectReq("Select")
        for o in objs:
            ctx.scene.replace_shape(o.id, _flat_box())

    @command("importbroken", checked=False)
    def _import(ctx):
        ctx.scene.add(_flat_box())
        yield from ()

    yield scene, history, proc, said, selection
    for name in ("makebroken", "remakebroken", "importbroken"):
        _REGISTRY.pop(name, None)


def test_a_command_making_broken_geometry_changes_nothing(probes):
    scene, history, proc, said, _sel = probes
    box = scene.add(g.make_box((0, 0, 0), 1, 1, 1))

    proc.run("makebroken")

    assert list(scene.objects) == [box.id]
    assert any("a solid without volume" in s and "nothing was changed" in s
               for s in said)
    assert not history.can_undo


def test_a_command_breaking_a_sound_object_puts_it_back(probes):
    scene, _history, proc, _said, selection = probes
    box = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    selection.set([box.id])

    proc.run("remakebroken")

    assert g.defect(scene.objects[box.id].shape) is None
    assert g.volume(scene.objects[box.id].shape) == pytest.approx(1.0)


def test_what_was_broken_already_is_let_be(probes):
    scene, _history, proc, _said, selection = probes
    flat = scene.add(_flat_box())
    selection.set([flat.id])

    proc.run("remakebroken")

    assert scene.objects[flat.id].shape is not flat.shape


def test_an_import_is_taken_as_it_comes(probes):
    scene, _history, proc, _said, _sel = probes

    proc.run("importbroken")

    assert len(scene.objects) == 1


def test_a_gumball_drag_that_breaks_an_object_is_taken_back(env):
    from blackbyrd3d.ui.gumball import Gumball
    scene, selection, history, _ctx, _proc = env
    box = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    said = []

    class Vp:
        pass

    vp = Vp()
    vp.scene, vp.selection, vp.history = scene, selection, history
    vp.window_checkpoint = lambda label, scope=None: history.checkpoint(label)
    gumball = Gumball.__new__(Gumball)
    gumball.vp = vp
    gumball._echo = said.append
    gumball._end_drag = lambda: scene.replace_shape(box.id, _flat_box())

    gumball._checkpoint("gumball move")
    gumball.end_drag()

    assert g.volume(scene.objects[box.id].shape) == pytest.approx(1.0)
    assert any("nothing was changed" in s for s in said)
