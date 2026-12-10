"""Box 3Point: one edge, a width hung off it, and the height square to the
base, so a box can lean or stand on edge like a 3Point rectangle."""

from __future__ import annotations

import json

import pytest

from blackbyrd3d.core import geometry as g
from tests.test_a_solid_stands_on_the_plane_you_drew_it_on import _run, _sides


def _only(scene):
    objs = list(scene.all())
    assert len(objs) == 1
    return objs[0]


def test_a_flat_3point_box_is_an_ordinary_box():
    scene, said = _run("box", ["3Point", "0,0,0", "10,0,0", "0,5,0", "3"])
    assert _sides(_only(scene)) == (10, 5, 3), said


def test_a_leaning_base_lifts_its_height_square_to_itself():
    # the base leans back along a 3-4-5 slope, five wide, and the box is two
    # high square to that slope
    scene, said = _run("box", ["3Point", "0,0,0", "10,0,0", "0,3,4", "2"])
    obj = _only(scene)
    assert g.volume(obj.shape) == pytest.approx(10 * 5 * 2), said


def test_a_width_picked_straight_up_stands_the_box_on_edge():
    scene, said = _run("box", ["3Point", "0,0,0", "10,0,0", "0,0,6", "4"])
    assert _sides(_only(scene)) == (10, 4, 6), said


@pytest.mark.parametrize("inputs, word", [
    (["3Point", "1,1,0", "1,1,0"], "edge"),
    (["3Point", "0,0,0", "10,0,0", "5,0,0"], "width"),
    (["3Point", "0,0,0", "10,0,0", "0,5,0", "0"], "height")])
def test_nothing_comes_of_a_zero_side(inputs, word):
    scene, said = _run("box", inputs)
    assert not scene.all()
    assert any(f"Zero {word}" in s for s in said), said


def test_3point_after_the_first_corner_keeps_it_as_the_edge_start():
    scene, said = _run("box", ["1,1,0", "3Point", "11,1,0", "1,6,0", "3"])
    lo, _hi = _only(scene).bbox()
    assert tuple(round(c, 6) for c in lo) == (1, 1, 0), said
    assert _sides(_only(scene)) == (10, 5, 3), said


def test_center_after_the_first_corner_keeps_it_as_the_middle():
    scene, said = _run("box", ["0,0,0", "Center", "5,2,0", "3"])
    lo, _hi = _only(scene).bbox()
    assert tuple(round(c, 6) for c in lo) == (-5, -2, 0), said
    assert _sides(_only(scene)) == (10, 4, 3), said


def test_3_and_enter_at_the_length_prompt_is_3point():
    scene, said = _run("box", ["0,0,0", "3", "10,0,0", "0,5,0", "2"])
    assert _sides(_only(scene)) == (10, 5, 2), said


def test_3_and_a_click_at_the_length_prompt_is_a_length():
    import blackbyrd3d.commands                             # noqa: F401
    from blackbyrd3d.commands.base import CommandContext, CommandProcessor
    from blackbyrd3d.core.history import History
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    scene = Scene()
    proc = CommandProcessor(
        CommandContext(scene, SelectionManager(scene), History(scene)))
    proc.run("box")
    proc.provide_text("0,0,0")
    proc.provide_text("3", prefer_number=True)
    assert proc.request.prompt.startswith("Width")
    proc.provide_text("2")
    proc.provide_text("1")
    assert _sides(_only(scene)) == (3, 2, 1)


def test_a_typed_3_at_the_first_prompt_still_means_3point():
    scene, said = _run("box", ["3", "0,0,0", "10,0,0", "0,5,0", "3"])
    assert _sides(_only(scene)) == (10, 5, 3), said


@pytest.fixture
def window(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({}))
    monkeypatch.setenv("BYRD3D_CONFIG", str(cfg))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "autosave"))
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    yield w
    w._saved_revision = w.scene.revision
    w.close()


def test_3_and_a_click_in_the_window_sets_the_second_corner(window):
    window.processor.run("box")
    window.processor.provide_text("0,0,0")
    window.command_line.input.setText("3")
    window._on_point_picked((5.0, 5.0, 0.0))
    assert window.processor.request.prompt.startswith("Width")
    window.command_line.input.setText("3")
    window.command_line.submit_input()
    assert window.processor.request.prompt.startswith("Height")


@pytest.mark.parametrize("inputs", [
    ["0,0,0", "10,5,0"],
    ["Center", "0,0,0", "5,2,0"],
    ["3Point", "0,0,0", "10,0,0", "0,5,0"]])
def test_the_base_stays_in_sight_until_the_height_moves(inputs):
    import blackbyrd3d.commands                             # noqa: F401
    from blackbyrd3d.commands.base import CommandContext, CommandProcessor
    from blackbyrd3d.core.history import History
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    scene = Scene()
    proc = CommandProcessor(
        CommandContext(scene, SelectionManager(scene), History(scene)))
    proc.run("box")
    for text in inputs:
        proc.provide_text(text)
    req = proc.request
    assert req.prompt.startswith("Height")
    assert req.standing_ghost is not None
    assert proc.preview_for(req.rubber_from) is not None
