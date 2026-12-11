"""A STEP assembly arrives built as the CAD program built it.

Everything used to come in flat, one loose solid per part. Now each
assembly is a block with its CAD name, each placed assembly a group with
its sub-assemblies grouped inside, and each part keeps its name and colour.
"""

import numpy as np
import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_StepModelType
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene, group_chain
from blackbyrd3d.fileio import import_file

RED = (1.0, 0.0, 0.0)
BLUE = (0.0, 0.0, 1.0)


def _at(x, y=0.0, z=0.0):
    t = gp_Trsf()
    t.SetTranslation(gp_Vec(x, y, z))
    return TopLoc_Location(t)


@pytest.fixture
def assembly_step(tmp_path):
    """Frame.asm: a Base part and Clamp.asm twice; Clamp.asm holds a Jaw
    part and Screws.asm, which holds the same Screw part twice."""
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    XCAFApp_Application.GetApplication_s().InitDocument(doc)
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    colors = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    def named(label, text):
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(text))
        return label

    def part(size, text, rgb):
        label = named(tool.AddShape(BRepPrimAPI_MakeBox(
            gp_Pnt(0, 0, 0), *size).Shape(), False), text)
        colors.SetColor(label, Quantity_Color(*rgb, Quantity_TOC_RGB),
                        XCAFDoc_ColorType.XCAFDoc_ColorSurf)
        return label

    base = part((100, 50, 10), "Base", (0.5, 0.5, 0.5))
    jaw = part((20, 20, 20), "Jaw", RED)
    screw = part((2, 2, 10), "Screw", BLUE)
    screws = named(tool.NewShape(), "Screws.asm")
    tool.AddComponent(screws, screw, _at(0))
    tool.AddComponent(screws, screw, _at(5))
    clamp = named(tool.NewShape(), "Clamp.asm")
    tool.AddComponent(clamp, jaw, _at(0))
    tool.AddComponent(clamp, screws, _at(0, 0, 20))
    frame = named(tool.NewShape(), "Frame.asm")
    tool.AddComponent(frame, base, _at(0))
    tool.AddComponent(frame, clamp, _at(0, 0, 10))
    tool.AddComponent(frame, clamp, _at(80, 0, 10))
    tool.UpdateAssemblies()

    writer = STEPCAFControl_Writer()
    writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs)
    path = str(tmp_path / "frame.step")
    writer.Write(path)
    return path


def test_each_assembly_is_a_block_named_as_in_cad(assembly_step):
    scene = Scene()
    assert import_file(scene, assembly_step) == 7
    names = sorted(bd["name"] for bd in scene.block_defs.values())
    assert names == ["Clamp.asm", "Frame.asm", "Screws.asm"]
    by_block = {}
    for o in scene.all():
        by_block.setdefault(scene.block_defs[o.block_id]["name"],
                            []).append(o.name)
    assert sorted(by_block["Frame.asm"]) == ["Base"]
    assert sorted(by_block["Clamp.asm"]) == ["Jaw", "Jaw"]
    assert sorted(by_block["Screws.asm"]) == ["Screw"] * 4


def test_sub_assemblies_are_groups_inside_their_assembly(assembly_step):
    scene = Scene()
    import_file(scene, assembly_step)
    chains = {o.id: group_chain(o.group_id) for o in scene.all()}
    # one top group holds it all: a click picks the whole assembly
    assert len({c[0] for c in chains.values()}) == 1
    base = scene.find_by_name("Base")
    assert len(chains[base.id]) == 1
    jaws = [o for o in scene.all() if o.name == "Jaw"]
    assert len({tuple(chains[o.id]) for o in jaws}) == 2
    for o in scene.all():
        if o.name == "Screw":
            depth = len(chains[o.id])
            assert depth == 3


def test_parts_keep_their_colours(assembly_step):
    scene = Scene()
    import_file(scene, assembly_step)
    for o in scene.all():
        want = {"Jaw": RED, "Screw": BLUE}.get(o.name, (0.5, 0.5, 0.5))
        assert o.color == pytest.approx(want, abs=1e-3)


def test_parts_land_where_the_assembly_puts_them(assembly_step):
    scene = Scene()
    import_file(scene, assembly_step)
    jaws = sorted(o.bbox()[0][0] for o in scene.all() if o.name == "Jaw")
    assert jaws == pytest.approx([0, 80], abs=1e-6)
    screws = sorted(round(o.bbox()[0][0], 6)
                    for o in scene.all() if o.name == "Screw")
    assert screws == pytest.approx([0, 5, 80, 85], abs=1e-6)
    tops = {round(o.bbox()[1][2], 6) for o in scene.all()
            if o.name == "Screw"}
    assert tops == {40.0}
    assert all(g.volume(o.shape) > 0 for o in scene.all())


def test_an_assembly_placed_twice_shares_its_geometry(assembly_step):
    scene = Scene()
    import_file(scene, assembly_step)
    jaws = [o for o in scene.all() if o.name == "Jaw"]
    assert all(o.block_member is not None for o in jaws)
    a, b = (scene.instance_base(o) for o in jaws)
    assert a[0] is b[0]
    assert not np.allclose(a[1], b[1])


def test_an_assembly_arrives_at_its_size_in_an_inch_drawing(assembly_step):
    scene = Scene()
    scene.units = "in"
    notes = []
    import_file(scene, assembly_step, notes=notes)
    assert notes
    lo, hi = scene.bbox()
    assert hi[0] - lo[0] == pytest.approx(100 / 25.4, rel=1e-6)


# -- and back out --------------------------------------------------------

def _shape_of(scene):
    return sorted((o.name, tuple(round(v, 4) for v in
                                 (*o.bbox()[0], *o.bbox()[1])),
                   tuple(round(c, 3) for c in o.color or ()))
                  for o in scene.all())


def test_an_assembly_goes_back_out_as_it_came_in(assembly_step, tmp_path):
    from blackbyrd3d.commands.organize import _instances
    from blackbyrd3d.fileio import export_file
    scene = Scene()
    import_file(scene, assembly_step)
    out = str(tmp_path / "out.step")
    export_file(scene, out)

    again = Scene()
    import_file(again, out)
    assert _shape_of(again) == _shape_of(scene)
    counts = {again.block_defs[b]["name"]: n
              for b, n in _instances(again.all()).items()}
    assert counts == {"Frame.asm": 1, "Clamp.asm": 2, "Screws.asm": 2}


def test_a_block_made_here_is_an_assembly_in_step(env, tmp_path):
    from blackbyrd3d.fileio import export_file
    scene, _sel, _hist, _ctx, proc = env
    a = scene.add(g.make_box((0, 0, 0), 1, 1, 1), name="A")
    b = scene.add(g.make_box((2, 0, 0), 1, 1, 1), name="B")
    loose = scene.add(g.make_box((9, 0, 0), 1, 1, 1), name="Loose")
    proc.run("block")
    proc.click_object(a.id)
    proc.click_object(b.id)
    proc.finish_selection()
    proc.provide_text("0,0,0")
    proc.provide_form({"name": "Crate"})
    proc.run("insert")
    proc.provide_text("Crate")
    proc.provide_text("0,5,0")
    out = str(tmp_path / "crates.step")
    export_file(scene, out)

    again = Scene()
    import_file(again, out)
    names = sorted(bd["name"] for bd in again.block_defs.values())
    # the loose box and the two crates side by side, under the file's name
    assert names == ["Crate", "crates"]
    # an inserted crate's pieces are named as the definition's
    assert sorted(o.name for o in again.all()) == [
        "A", "A", "B", "B", "Loose"]
    assert again.find_by_name("Loose").bbox()[0][0] == pytest.approx(
        loose.bbox()[0][0], abs=1e-6)


def test_an_inch_drawing_writes_its_assembly_in_inches(assembly_step,
                                                       tmp_path):
    from blackbyrd3d.fileio import export_file
    scene = Scene()
    scene.units = "in"
    import_file(scene, assembly_step)
    out = str(tmp_path / "inch.step")
    export_file(scene, out)
    again = Scene()
    import_file(again, out)
    lo, hi = again.bbox()
    assert hi[0] - lo[0] == pytest.approx(100, rel=1e-6)


def test_a_big_file_read_in_its_own_process_arrives_the_same(
        assembly_step, monkeypatch):
    """A big STEP is read in a spawned process, so OpenCascade's long calls
    do not stop the window; what arrives must not differ."""
    from blackbyrd3d.fileio import step_process
    here = Scene()
    monkeypatch.setenv("BYRD3D_STEP_IN_PROCESS", "1")
    import_file(here, assembly_step)

    monkeypatch.delenv("BYRD3D_STEP_IN_PROCESS")
    monkeypatch.setattr(step_process, "MIN_PROCESS_BYTES", 0)
    assert step_process.wanted(assembly_step)
    beats = []
    there = Scene()
    import_file(there, assembly_step,
                progress=lambda f, m: beats.append(m))
    assert "Starting the reader…" in beats

    def seen(scene):
        return sorted((o.name, tuple(round(v, 4) for v in
                                     (*o.bbox()[0], *o.bbox()[1])),
                       o.color, o.block_member) for o in scene.all())
    assert seen(there) == seen(here)
    jaws = [o for o in there.all() if o.name == "Jaw"]
    a, b = (there.instance_base(o) for o in jaws)
    assert a[0] is b[0]
