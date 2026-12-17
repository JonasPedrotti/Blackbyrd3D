"""`savelayout` writes the open sheet to a file of its own, `loadlayout`
adds it to another drawing."""

from types import SimpleNamespace

import pytest

from blackbyrd3d.core.layout import (DetailView, Layout, LinearDim, ScaleBar,
                                     TextNote)
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio.layout_file import load_layout, save_layout


def _drawing():
    scene = Scene()
    walls = scene.layers.create("Walls", (1, 0, 0))
    detail = DetailView(x=20, y=30, scale_denom=50, target=[1000, 0, 0],
                        hidden_layers=[walls.id], hidden_objects=["gone"])
    scene.annot_styles["Tiny"] = {"text_height": 1.5}
    lay = Layout(name="Plan", number="A-1", details=[detail],
                 notes=[TextNote(text="North", style="Tiny")],
                 dims=[LinearDim(detail_id=detail.id, m1=[0, 0, 0],
                                 m2=[100, 0, 0])],
                 scale_bars=[ScaleBar(detail_id=detail.id, style="ruler")],
                 title_block={"fields": {"project": "House"}})
    scene.layouts.append(lay)
    return scene, lay


def test_a_layout_comes_back_whole_in_another_drawing(tmp_path):
    scene, lay = _drawing()
    path = str(tmp_path / "plan.byrdlayout")
    save_layout(scene, lay, path)
    assert [p.name for p in tmp_path.iterdir()] == ["plan.byrdlayout"]

    other = Scene()
    other.units = "m"
    walls = other.layers.create("Walls", (0, 1, 0))
    one, two = load_layout(other, path), load_layout(other, path)
    assert [x.name for x in other.layouts] == ["Plan", "Plan 2"]
    assert one.id != two.id and one.details[0].id != two.details[0].id
    detail = one.details[0]
    assert detail.hidden_layers == [walls.id]
    assert detail.hidden_objects == []
    assert detail.scale_text("m") == lay.details[0].scale_text("mm")
    assert detail.target == pytest.approx([1, 0, 0])
    assert one.dims[0].detail_id == detail.id == one.scale_bars[0].detail_id
    assert one.notes[0].text == "North"
    assert one.title_block == lay.title_block
    assert other.annot_styles["Tiny"] == {"text_height": 1.5}


@pytest.mark.parametrize("text", [
    "", "no json", "[]", '{"format": "other"}',
    '{"format": "blackbyrd3d-layout", "version": 1, "units": "mm"}',
    '{"format": "blackbyrd3d-layout", "version": 99}'])
def test_a_file_that_is_no_layout_changes_nothing(tmp_path, text):
    path = tmp_path / "x.byrdlayout"
    path.write_text(text, encoding="utf-8")
    scene = Scene()
    with pytest.raises(ValueError):
        load_layout(scene, str(path))
    assert scene.layouts == []


def test_the_commands_save_and_load(env, tmp_path):
    scene, sel, hist, ctx, proc = env
    lay = Layout(name="Plan")
    scene.layouts.append(lay)
    proc.run("savelayout")                 # in model space: nothing to save
    assert proc.active is None
    ctx.viewport = SimpleNamespace(space=lay.id)
    proc.run("savelayout")
    proc.provide_text(str(tmp_path / "plan"))
    assert (tmp_path / "plan.byrdlayout").exists()
    proc.run("loadlayout")
    proc.provide_text(str(tmp_path / "plan.byrdlayout"))
    assert [x.name for x in scene.layouts] == ["Plan", "Plan 2"]
    proc.run("loadlayout")
    proc.provide_text(str(tmp_path / "missing.byrdlayout"))
    assert proc.active is None and len(scene.layouts) == 2


def test_movedetail_is_detailmove():
    from blackbyrd3d.commands.base import resolve
    assert resolve("movedetail") is resolve("detailmove")
