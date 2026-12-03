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
    assert hi[2] > 2800.0 + side.text_height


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

    props.level_separator.button(",").click()
    props.level_suffix.setText("OKFF")
    props.level_suffix.setModified(True)
    props.level_suffix.editingFinished.emit()
    assert [scene.get(o.id).shape.label for o in objs] == \
        ["+2,80 OKFF", "-0,40 OKFF"]

    history.undo()
    assert [scene.get(o.id).shape.label for o in objs] == ["+2.80", "-0.40"]


def test_properties_switch_plan_and_side():
    scene, _history, props, (obj,) = _panel_with(_level())
    assert props.describe("objects").detail.startswith("Level")
    props.level_kind.button("side").click()
    assert scene.get(obj.id).shape.kind == "side"
    assert props.level_symbol.value() == "half"
    assert props.level_symbol.button("quarters") is None
    props.level_symbol.button("open").click()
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


# --- size, line and cast (second round) -------------------------------------

def _horizontal_line_end(level):
    o, u, v, _n = level.frame()
    ends = []
    for edge in g.edges_of(level._linework):
        pts = np.asarray(g.sample_curve(edge, 2), float) - o
        if np.allclose(pts @ v, 0.0, atol=1e-6):
            ends.append(float((pts @ u).max()))
    return max(ends)


def test_the_middle_line_runs_under_the_whole_text():
    short = _level(kind="plan")
    long = _level(kind="plan", suffix="OKFF ROHBAU")
    text_end = g.bbox(long._lettering)[1][0]
    assert _horizontal_line_end(long) > text_end
    assert _horizontal_line_end(long) > _horizontal_line_end(short)
    wide_second = _level(kind="plan", second_line="+2.60 OKRD Terrasse")
    assert _horizontal_line_end(wide_second) > \
        g.bbox(wide_second._lettering)[1][0]


def test_one_size_grows_text_and_symbol_together():
    small, big = _level(text_height=50.0), _level(text_height=100.0)
    assert big.symbol_extent == pytest.approx(2 * small.symbol_extent)
    (lo, hi) = g.bbox(small)
    (lo2, hi2) = g.bbox(big)
    assert (hi2[0] - lo2[0]) == pytest.approx(2 * (hi[0] - lo[0]), rel=0.02)
    assert g.scale(small, (0, 0, 0), 2.0).symbol_extent ==         pytest.approx(big.symbol_extent)


def test_cast_makes_curves_hatches_and_text(env):
    from blackbyrd3d.core.hatch import HatchShape
    from blackbyrd3d.core.text_object import TextShape
    scene, sel, _hist, _ctx, proc = env
    mark = scene.add(_level(suffix="OKFF", second_line="+2.60 OKRD"),
                     name="Level")
    sel.set([mark.id])
    proc.run("levelcast")

    assert not _levels(scene)
    shapes = [o.shape for o in scene.all()]
    texts = [s.text for s in shapes if isinstance(s, TextShape)]
    assert texts == ["+2.80 OKFF", "+2.60 OKRD"]
    assert sum(isinstance(s, HatchShape) for s in shapes) == 2
    assert sum(g.shape_kind(s) == "curve" and not isinstance(
        s, (TextShape, HatchShape)) for s in shapes) == 3
    assert len({o.group_id for o in scene.all()}) == 1
    assert sel.ids == [o.id for o in scene.all()]


def test_properties_change_the_sizes_and_cast():
    scene, _history, props, (obj,) = _panel_with(_level())
    assert props.form.isRowVisible(props.level_cast)
    before = scene.get(obj.id).shape.symbol_extent
    props.level_text_height.setValue(props.level_text_height.value() * 2)
    assert scene.get(obj.id).shape.symbol_extent == pytest.approx(2 * before)
    asked = []
    props.levelCastRequested.connect(lambda: asked.append(True))
    props.level_cast.click()
    assert asked == [True]


# --- the drawing unit (third round) -----------------------------------------
# A mark's figure must always match the model, whatever the drawing's unit
# is switched to and however the file was saved.

def _units_env(env, units="mm"):
    scene, sel, hist, ctx, proc = env
    scene.units = units
    return scene, ctx, proc


def test_switching_units_and_scaling_the_model_keeps_the_figure(env):
    from blackbyrd3d.commands.view import set_units
    scene, ctx, _proc = _units_env(env)
    mark = scene.add(_level(2800.0, reference=100.0))
    set_units(ctx, "m", True)
    level = scene.get(mark.id).shape
    assert level.point[2] == pytest.approx(2.8)
    assert level.model_units == "m"
    assert level.label == "+2.70"


def test_switching_units_without_scaling_reads_the_new_unit(env):
    from blackbyrd3d.commands.view import set_units
    scene, ctx, _proc = _units_env(env)
    mark = scene.add(_level(7.301))
    assert scene.get(mark.id).shape.label == "+0.01"     # 7.301 mm
    set_units(ctx, "m", False)
    assert scene.get(mark.id).shape.label == "+7.30"     # 7.301 m


def test_a_new_mark_after_a_unit_switch_reads_the_new_unit(env):
    scene, _ctx, proc = _units_env(env, "m")
    scene.add(_level(0.0, model_units="mm", reference=500.0, suffix="X"))
    proc.run("level")
    proc.provide((0.0, 0.0, 7.301))
    proc.provide(None)
    newest = _levels(scene)[-1].shape
    assert newest.model_units == "m"
    assert newest.reference == pytest.approx(0.5)
    assert newest.label == "+6.80"


def test_opening_a_file_repairs_a_mark_in_the_wrong_unit(tmp_path):
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.fileio import native

    scene = Scene()
    scene.units = "m"
    scene.add(_level(7.301, model_units="mm"))
    path = str(tmp_path / "stale.byrd")
    native.save_scene(scene, path)
    back = Scene()
    native.load_scene(back, path)
    (again,) = back.all()
    assert again.shape.model_units == "m"
    assert again.shape.label == "+7.30"


def test_project_does_not_flatten_a_level_point(env):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("level")
    assert proc.request.true_height
    proc.provide((0.0, 0.0, 1000.0))
    assert proc.request.true_height
    proc.provide(None)
    scene_sel = env[1]
    scene_sel.set([_levels(scene)[0].id])
    proc.run("levelreference")
    assert proc.request.true_height


# --- the panel, the gumball and sellevel (fourth round) ---------------------

def test_size_and_reference_sit_beside_their_labels():
    from PySide6.QtWidgets import QFormLayout
    _scene, _history, props, _objs = _panel_with(_level())
    props.resize(280, 900)                  # a fresh window's panel
    props.show()
    props.form.activate()
    for field in (props.level_text_height, props.level_reference_row,
                  props.level_unit, props.level_decimals,
                  props.level_separator, props.level_kind):
        label = props.form.labelForField(field)
        assert label is not None
        assert abs(label.geometry().center().y()
                   - field.geometry().center().y()) < field.height(), \
            "the field wrapped under its label"
    props.close()


def test_unit_and_separator_are_one_click_each():
    scene, _history, props, (obj,) = _panel_with(_level(2805.0, decimals=0))
    props.level_unit.button("cm").click()
    assert scene.get(obj.id).shape.label == "+281"
    assert props.level_unit.value() == "cm"


def test_the_reference_is_picked_from_its_own_row():
    _scene, _history, props, _objs = _panel_with(_level())
    asked = []
    props.levelReferenceRequested.connect(lambda: asked.append(True))
    props.level_pick_reference.click()
    assert asked == [True]


def test_sellevel_selects_every_level_mark(env):
    scene, sel, _hist, _ctx, proc = env
    marks = [scene.add(_level(z)) for z in (0.0, 3000.0)]
    scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    proc.run("sellevel")
    assert sel.ids == [o.id for o in marks]


def test_the_gumball_sits_on_the_marked_point(env):
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.ui.viewport import Viewport
    QApplication.instance() or QApplication([])
    scene, sel, _hist, _ctx, _proc = env
    vp = Viewport(scene, sel)
    vp.resize(800, 600)
    mark = scene.add(_level(2800.0, suffix="OKFF ROHBAU"))
    sel.set([mark.id])
    anchor, _axes = vp.gumball.anchor_and_axes()
    assert anchor == pytest.approx((0.0, 0.0, 2800.0))
    line = scene.add(g.make_line((0, 0, 0), (1000, 0, 0)))
    sel.set([mark.id, line.id])
    together, _axes = vp.gumball.anchor_and_axes()
    assert together != pytest.approx((0.0, 0.0, 2800.0)), \
        "with other objects it is their middle, as for anything else"


def test_the_reference_comes_first_and_the_size_after_the_view():
    _scene, _history, props, _objs = _panel_with(_level())
    rows = sorted(props._level_rows(),
                  key=lambda w: props.form.getWidgetPosition(w)[0])
    assert rows[:3] == [props.level_reference_row, props.level_kind,
                        props.level_text_height]


def test_a_level_mark_has_no_info_row():
    scene, _history, props, _objs = _panel_with(_level())
    assert not props.form.isRowVisible(props.measure_label)
    line = scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    props.selection.set([line.id])
    assert props.form.isRowVisible(props.measure_label)


def test_decimals_are_chosen_by_the_figure_they_give():
    scene, _history, props, (obj,) = _panel_with(_level(2805.0))
    texts = [props.level_decimals.button(p).text() for p in range(4)]
    assert texts == ["3", "2.8", "2.80", "2.805"]
    props.level_decimals.button(3).click()
    assert scene.get(obj.id).shape.label == "+2.805"
    props.level_separator.button(",").click()
    assert [props.level_decimals.button(p).text() for p in range(4)] == \
        ["3", "2,8", "2,80", "2,805"]
    assert props.level_decimals.value() == 3
    assert scene.get(obj.id).shape.label == "+2,805"
    assert _level(decimals=6).decimals == 3


def test_the_unit_row_is_three_short_buttons():
    scene, _history, props, (obj,) = _panel_with(_level(unit="model"))
    assert [b.text() for b in props.level_unit._group.buttons()] == \
        ["m", "cm", "mm"]
    assert props.level_unit.value() == scene.units
    scene.units = "ft"
    props.refresh()
    assert [b.text() for b in props.level_unit._group.buttons()] == \
        ["m", "cm", "mm", "ft"]
    assert props.level_unit.value() == "model"


def test_a_second_line_typed_goes_on_every_selected_mark():
    scene, history, props, objs = _panel_with(
        _level(2800.0, second_line="A"), _level(-400.0, second_line="B"))
    assert props.level_second.text() == ""
    assert props.level_second.placeholderText() == "(varies)"
    props.level_second.setText("+2.60 OKRD")
    props.level_second.setModified(True)            # as typing does
    props.level_second.editingFinished.emit()
    assert [scene.get(o.id).shape.second_line for o in objs] == \
        ["+2.60 OKRD", "+2.60 OKRD"]
    props.refresh()
    assert props.level_second.text() == "+2.60 OKRD"
    history.undo()
    assert [scene.get(o.id).shape.second_line for o in objs] == ["A", "B"]


def test_an_untouched_varying_field_changes_nothing():
    scene, _history, props, objs = _panel_with(
        _level(second_line="A"), _level(second_line="B"))
    props.level_second.editingFinished.emit()      # focus left, no typing
    props.level_suffix.editingFinished.emit()
    assert [scene.get(o.id).shape.second_line for o in objs] == ["A", "B"]


def test_typing_into_the_second_line_reaches_every_mark():
    from PySide6.QtTest import QTest
    scene, _history, props, objs = _panel_with(
        _level(second_line="A"), _level(second_line="B"))
    QTest.keyClicks(props.level_second, "Terrasse")
    props.level_second.editingFinished.emit()
    assert [scene.get(o.id).shape.second_line for o in objs] == \
        ["Terrasse", "Terrasse"]


# --- a section drawn flat (fifth round) -------------------------------------
# 2D sections are drawn on the Top plane, y being the height: a side mark
# set there lies flat and writes y.

def test_a_side_mark_in_a_flat_section_reads_y():
    flat = LevelShape((1300.0, -40.0, 0.0), (1, 0, 0), (0, 1, 0),
                      kind="side", model_units="mm")
    assert flat.label == "-0.04"
    _o, u, v, n = flat.frame()
    assert v == pytest.approx((0, 1, 0))
    assert n == pytest.approx((0, 0, 1))
    (lo, hi) = g.bbox(flat)
    assert hi[2] - lo[2] == pytest.approx(0.0, abs=1e-6), "it lies flat"
    assert hi[1] > -40.0, "it stands above its point, up the drawing"
    moved = g.translate(flat, (0.0, 100.0, 0.0))
    assert moved.label == "+0.06"
    back = g.shape_from_bytes(g.shape_to_bytes(moved))
    assert back.up == pytest.approx((0, 1, 0))
    assert back.label == "+0.06"


def test_side_on_the_top_plane_makes_a_flat_mark(env):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("level")
    proc.set_option("Type", "Side")
    proc.provide((0.0, 2600.0, 0.0))
    proc.provide(None)
    (mark,) = _levels(scene)
    assert mark.shape.kind == "side"
    assert mark.shape.up == pytest.approx((0, 1, 0))
    assert mark.shape.label == "+2.60"


def test_a_plan_mark_turned_side_still_measures_z():
    plan = _level(2800.0)
    side = plan.edited(kind="side")
    assert side.up == pytest.approx((0, 0, 1))
    assert side.label == "+2.80"
