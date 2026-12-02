"""A level mark (Kote) writes the height of its point and keeps it.

Asked for: click points and a level mark is placed at each, the z height
written top right as in a plan level mark (quartered circle on a cross).
In a front, back, left or right view it is a side mark instead, a
triangle under a line. Properties edit plan or side, a suffix, a second
line, the reference height (or pick it), unit, decimal places and point or
comma.
"""

from __future__ import annotations

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.cplane import CPlane
from blackbyrd3d.core.level import LevelShape


def _level(z=2800.0, **style):
    style.setdefault("model_units", "mm")
    return LevelShape((0.0, 0.0, z), (1.0, 0.0, 0.0), **style)


def _levels(scene):
    return [o for o in scene.all() if isinstance(o.shape, LevelShape)]


# --- what it says -----------------------------------------------------------

def test_it_writes_the_height_in_metres_with_a_sign():
    assert _level(2800.0).label == "+2.80"
    assert _level(-400.0).label == "-0.40"
    assert _level(0.0).label == "±0.00"
    assert _level(2800.0, suffix="OKFF").label == "+2.80 OKFF"


def test_unit_decimals_and_comma_are_its_own():
    assert _level(2805.0, decimals=3, separator=",").label == "+2,805"
    assert _level(2800.0, unit="cm", decimals=0).label == "+280"
    assert _level(2.8, unit="model", model_units="m").label == "+2.80"


def test_it_measures_from_its_reference():
    assert _level(2800.0, reference=2800.0).label == "±0.00"
    assert _level(3000.0, reference=-200.0).label == "+3.20"


def test_moving_it_changes_what_it_says():
    moved = g.translate(_level(0.0), (500.0, 0.0, 1250.0))
    assert isinstance(moved, LevelShape)
    assert moved.label == "+1.25"
    dragged = g.move_control_point(moved, 0, (0.0, 0.0, -300.0))
    assert dragged.label == "-0.30"


def test_it_stays_upright_when_turned():
    turned = g.rotate(_level(1000.0, kind="side"), (0, 0, 0), (0, 0, 1), 90)
    _o, u, v, _n = turned.frame()
    assert v == pytest.approx((0.0, 0.0, 1.0))
    assert turned.label == "+1.00"


def test_plan_lies_flat_and_side_stands_up():
    plan = _level(kind="plan")
    side = _level(kind="side")
    (_lo, hi) = g.bbox(plan)
    assert hi[2] == pytest.approx(2800.0, abs=1e-3)
    (lo, hi) = g.bbox(side)
    assert lo[1] == pytest.approx(hi[1], abs=1e-3)
    assert hi[2] > 2800.0 + 100


def test_the_symbol_and_figures_are_filled():
    for kind, key, symbol in (("plan", "plan_symbol", "quarters"),
                              ("side", "side_symbol", "half"),
                              ("side", "side_symbol", "filled")):
        level = _level(kind=kind, **{key: symbol})
        assert level.symbol == symbol
        assert len(g.faces_of(level.fill())) > len(
            g.faces_of(_level(kind=kind, **{key: _open(kind)}).fill()))


def _open(kind):
    return "cross" if kind == "plan" else "open"


def test_a_second_line_is_written_below():
    one = _level(kind="plan")
    two = _level(kind="plan", second_line="+2.60 OKRD")
    assert g.bbox(two)[0][1] <= g.bbox(one)[0][1] + 1e-6
    assert len(two.to_curves()) > len(one.to_curves())


def test_it_survives_bytes():
    level = _level(-400.0, kind="side", side_symbol="open", suffix="OKRD",
                   second_line="Terrasse", separator=",", reference=10.0)
    back = g.shape_from_bytes(g.shape_to_bytes(level))
    assert isinstance(back, LevelShape)
    assert back.label == level.label == "-0,41 OKRD"
    assert back.style == level.style


# --- the command ------------------------------------------------------------

def test_the_command_places_a_mark_at_each_click(env):
    scene, sel, _hist, _ctx, proc = env
    scene.units = "mm"
    proc.run("level")
    proc.provide((0.0, 0.0, 2800.0))
    proc.provide((1000.0, 0.0, 2600.0))
    proc.provide(None)

    marks = _levels(scene)
    assert [o.shape.label for o in marks] == ["+2.80", "+2.60"]
    assert all(o.shape.kind == "plan" for o in marks)
    assert sel.ids == [o.id for o in marks]


def test_in_a_front_view_it_is_a_side_mark(env):
    scene, _sel, _hist, ctx, proc = env
    ctx.replay_cplane = CPlane((0, 0, 0), normal=(0, -1, 0),
                               xdir=(1, 0, 0))
    proc.run("kote")
    proc.provide((0.0, 0.0, 1500.0))
    proc.provide(None)

    (mark,) = _levels(scene)
    assert mark.shape.kind == "side"
    _o, _u, v, n = mark.shape.frame()
    assert v == pytest.approx((0.0, 0.0, 1.0))
    assert n == pytest.approx((0.0, -1.0, 0.0))


def test_a_new_mark_looks_like_the_last(env):
    scene, _sel, _hist, _ctx, proc = env
    scene.add(_level(separator=",", decimals=3, suffix="OKFF",
                     text_height=50.0))
    proc.run("level")
    proc.provide((0.0, 0.0, 1000.0))
    proc.provide(None)

    newest = _levels(scene)[-1].shape
    assert newest.label == "+1,000"
    assert newest.text_height == pytest.approx(50.0)


def test_pick_a_reference_point(env):
    scene, sel, _hist, _ctx, proc = env
    marks = [scene.add(_level(z)) for z in (2800.0, 3100.0)]
    sel.set([o.id for o in marks])
    proc.run("levelreference")
    proc.provide((5.0, 5.0, 2800.0))

    assert [o.shape.label for o in _levels(scene)] == ["±0.00", "+0.30"]


# --- properties -------------------------------------------------------------

def _panel_with(*shapes):
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.core.history import History
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    from blackbyrd3d.ui.properties import PropertiesPanel
    QApplication.instance() or QApplication([])
    scene = Scene()
    selection = SelectionManager(scene)
    history = History(scene)
    props = PropertiesPanel(scene, selection, history)
    objs = [scene.add(shape, name="Level") for shape in shapes]
    selection.set([o.id for o in objs])
    return scene, history, props, objs


def test_properties_edit_every_selected_mark():
    scene, history, props, objs = _panel_with(_level(2800.0),
                                              _level(-400.0))
    assert props.form.isRowVisible(props.level_suffix)

    props.level_separator.setCurrentIndex(
        props.level_separator.findData(","))
    props.level_suffix.setText("OKFF")
    props.level_suffix.editingFinished.emit()
    assert [scene.get(o.id).shape.label for o in objs] == \
        ["+2,80 OKFF", "-0,40 OKFF"]

    history.undo()
    assert [scene.get(o.id).shape.label for o in objs] == ["+2.80", "-0.40"]


def test_properties_switch_plan_and_side():
    scene, _history, props, (obj,) = _panel_with(_level())
    assert props.describe("objects").detail.startswith("Level")
    props.level_kind.setCurrentIndex(props.level_kind.findData("side"))
    assert scene.get(obj.id).shape.kind == "side"
    assert props.level_symbol.currentData() == "half"
    props.level_symbol.setCurrentIndex(props.level_symbol.findData("open"))
    assert scene.get(obj.id).shape.symbol == "open"


def test_properties_hide_the_level_rows_for_anything_else():
    scene, _history, props, _objs = _panel_with(_level())
    line = scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    props.selection.set([line.id])
    assert not props.form.isRowVisible(props.level_suffix)


# --- the drawing file -------------------------------------------------------

def test_a_mark_survives_a_saved_drawing(tmp_path, monkeypatch):
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native

    scene = Scene()
    scene.add(_level(suffix="OKFF", second_line="+2.60 OKRD"), name="Level")
    path = str(tmp_path / "levels.byrd")
    native.save_scene(scene, path)

    back = Scene()
    native.load_scene(back, path)
    (again,) = back.all()
    assert isinstance(again.shape, LevelShape)
    assert again.shape.label == "+2.80 OKFF"
    assert again.shape.second_line == "+2.60 OKRD"

    monkeypatch.setattr(native, "FORMAT_VERSION", 11)
    with pytest.raises(ValueError, match=r"0\.9\.0"):
        native.load_scene(Scene(), path)


def test_changing_the_drawing_unit_keeps_the_height():
    from blackbyrd3d.utils.units import rescale
    level = _level(2800.0, reference=100.0)
    in_metres = rescale(level, 0.001)
    assert in_metres.model_units == "m"
    assert in_metres.point[2] == pytest.approx(2.8)
    assert in_metres.label == level.label == "+2.70"
    assert np.isclose(in_metres.text_height, level.text_height * 0.001)
