"""A scale bar on a sheet is picked, moved and set up like anything else
there, and follows the scale of its detail."""

import json

import pytest

from blackbyrd3d.core.layout import (SCALE_BAR_STYLES, DetailView, Layout,
                                     ScaleBar, annotation_at,
                                     annotation_bounds, layouts_from_json,
                                     layouts_to_json, resolve_associative,
                                     scale_bar_division, scale_bar_parts,
                                     sheet_item_linework, step_marks)
from blackbyrd3d.core.scene import Scene


def _labels(bar, scene):
    return [t[3] for t in scale_bar_parts(bar, scene)[2]]


@pytest.mark.parametrize("style", [s for s, _name in SCALE_BAR_STYLES])
def test_every_style_is_as_long_as_its_scale_says(style):
    bar = ScaleBar(x=10, y=20, scale_denom=100, style=style, divisions=4,
                   length=2000)
    boxes, lines, _texts = scale_bar_parts(bar, Scene())
    xs = [x for x0, _y, w, _h, _f in boxes for x in (x0, x0 + w)]
    xs += [p[0] for line in lines for p in line]
    assert min(xs) == pytest.approx(10)
    assert max(xs) == pytest.approx(10 + 4 * 2000 / 100)


def test_the_automatic_division_is_round_in_the_units_it_reads_in():
    scene = Scene()
    bar = ScaleBar(scale_denom=100, units="m", style="bar", divisions=5,
                   labels="ends")
    assert scale_bar_division(bar, "mm") == pytest.approx(1000)
    assert _labels(bar, scene) == ["0", "5 m"]
    bar.units = "km"
    bar.scale_denom = 25000
    assert _labels(bar, scene) == ["0", "2.5 km"]


def test_labels_name_the_unit_once_and_do_not_collide():
    scene = Scene()
    bar = ScaleBar(scale_denom=100, units="m", divisions=3, labels="all",
                   style="bar", show_scale=True)
    assert _labels(bar, scene) == ["0", "1", "2", "3 m", "1:100"]
    bar.labels, bar.show_scale = "none", False
    assert _labels(bar, scene) == []
    bar.labels, bar.length, bar.divisions = "all", 100, 50
    texts = scale_bar_parts(bar, scene)[2]
    assert 2 < len(texts) < 51


def test_a_new_bar_steps_after_its_first_division():
    bar = ScaleBar(scale_denom=1000, units="m", length=25000, divisions=4)
    assert (bar.style, ScaleBar().divisions) == ("step", 5)
    _boxes, lines, texts = scale_bar_parts(bar, Scene())
    assert sorted((t[0], t[3]) for t in texts) == [(0, "m"), (25, "25"),
                                                   (100, "100")]
    h = bar.height
    assert ((0, h), (25, h)) in lines and ((25, 0), (100, 0)) in lines
    bar.units = "ft"
    assert _labels(bar, Scene())[0] == "0"


@pytest.mark.parametrize("first, divisions, want", [
    (10, 10, [10, 25, 50, 100]), (25, 4, [25, 100]), (10, 5, [10, 25, 50]),
    (5, 20, [5, 20, 50, 100]), (10, 50, [10, 25, 50, 100, 200, 500]),
    (1, 10, [1, 5, 10]), (0.1, 10, [0.1, 0.5, 1]), (0.5, 4, [0.5, 2]),
    (10, 1, [10]), (10, 2, [10, 20])])
def test_the_steps_grow_and_stay_round(first, divisions, want):
    marks = step_marks(first, first * divisions)
    assert marks == pytest.approx(want)


def test_the_line_changes_sides_at_every_step():
    bar = ScaleBar(scale_denom=1000, units="m", length=10000, divisions=10)
    _boxes, lines, texts = scale_bar_parts(bar, Scene())
    assert sorted((round(t[0], 6), t[3]) for t in texts) == [
        (0, "m"), (10, "10"), (25, "25"), (50, "50"), (100, "100")]
    flat = sorted((a[0], b[0], a[1]) for a, b in lines if a[1] == b[1])
    h = bar.height
    assert flat == [pytest.approx(s) for s in
                    ((0, 10, h), (10, 25, 0), (25, 50, h), (50, 100, 0))]


def test_the_lettering_stays_clear_of_the_bar():
    bar = ScaleBar(y=50, scale_denom=10, show_scale=True)
    for above in (False, True):
        bar.labels_above = above
        _boxes, _lines, texts = scale_bar_parts(bar, Scene())
        ends, scale = texts[0][1], texts[-1][1]
        upper, lower = max(ends, scale), min(ends, scale)
        assert upper > 50 + bar.height
        assert lower + bar.text_height * 0.7 < 50
        assert (ends > scale) == above


def test_it_is_picked_and_follows_its_detail():
    lay = Layout()
    detail = DetailView(scale_denom=50)
    bar = ScaleBar(x=200, y=20, scale_denom=10, detail_id=detail.id)
    lay.details.append(detail)
    lay.scale_bars.append(bar)
    resolve_associative(lay)
    assert bar.scale_denom == 50
    assert annotation_at(lay, 205, 21, scene=Scene()) == ("scalebar", bar)
    (_points, closed), = sheet_item_linework("scalebar", bar, Scene())
    assert closed
    copy = lay.duplicate("copy")
    assert copy.scale_bars[0].detail_id == copy.details[0].id != detail.id


def test_it_survives_the_file_and_the_files_before_it():
    lay = Layout(scale_bars=[ScaleBar(x=1, y=2, scale_denom=50, style="ruler",
                                      color=(1.0, 0.0, 0.0))])
    data = json.loads(json.dumps(layouts_to_json([lay])))
    assert data[0]["scale_bars"] == [[1, 2, 50]]     # what 0.19 reads
    back = layouts_from_json(data)[0].scale_bars[0]
    assert (back.style, tuple(back.color)) == ("ruler", (1.0, 0.0, 0.0))
    del data[0]["scale_bar_items"]
    old = layouts_from_json(data)[0].scale_bars[0]
    assert (old.x, old.y, old.scale_denom, old.style, old.divisions,
            old.labels, old.labels_above) == (1, 2, 50, "bar", 5, "ends",
                                              False)


def test_a_change_of_units_leaves_it_the_same_on_paper():
    scene = Scene()
    bar = ScaleBar(scale_denom=100, length=2000, units="m")
    lay = Layout(scale_bars=[bar])
    before = annotation_bounds("scalebar", bar, scene)
    lay.convert_units(0.001, rescaled=True)
    scene.units = "m"
    assert annotation_bounds("scalebar", bar, scene) == pytest.approx(before)


@pytest.fixture
def window(tmp_path, monkeypatch, _qapp):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    from blackbyrd3d.app import MainWindow
    win = MainWindow()
    win.setUpdatesEnabled(False)
    win.show()
    lay = Layout(name="Sheet", details=[DetailView(scale_denom=100)])
    win.scene.layouts.append(lay)
    win.scene.notify()
    win.switch_space(lay.id)
    _qapp.processEvents()
    yield win
    win.close()


def test_properties_set_up_a_placed_bar(window):
    win, props = window, window.properties
    win.processor.run("scalebar")
    win.processor.provide((20.0, 20.0, 0.0))
    lay = win.scene.layouts[0]
    bar, = lay.scale_bars
    assert bar.style == "step"
    assert bar.scale_denom == 100 and bar.detail_id == lay.details[0].id
    assert props._editable_bars() == [bar]
    assert props.form.isRowVisible(props.bar_style)
    assert props.describe("objects").title == "1:100"
    assert props.bar_follow.isChecked()

    props.bar_divisions.setValue(8)
    props.bar_height.setValue(3.0)
    props.bar_labels.button("all").click()
    props.bar_place.button(True).click()
    props.bar_show_scale.click()
    props.bar_style.setCurrentIndex(props.bar_style.findData("ticks"))
    props.bar_style.activated.emit(props.bar_style.currentIndex())
    props.bar_units.setCurrentIndex(props.bar_units.findData("m"))
    props.bar_units.activated.emit(props.bar_units.currentIndex())
    props.bar_length.setText("2")
    props.bar_length.editingFinished.emit()
    props._set_color((1.0, 0.0, 0.0))
    assert (bar.divisions, bar.height, bar.labels, bar.labels_above,
            bar.show_scale, bar.style, bar.units, bar.length, bar.color) == (
        8, 3.0, "all", True, True, "ticks", "m", 2000, (1.0, 0.0, 0.0))
    assert props.bar_length.text() == "2 m"
    props.bar_length.setText("")
    props.bar_length.editingFinished.emit()
    assert bar.length == 0

    props.bar_scale.setEditText("1:20")
    props.bar_scale.lineEdit().editingFinished.emit()
    assert (bar.scale_denom, bar.detail_id) == (20, "")
    assert not props.bar_follow.isChecked()
    props.bar_follow.click()
    assert (bar.scale_denom, bar.detail_id) == (100, lay.details[0].id)


def test_nothing_of_a_bar_shows_for_a_detail(window):
    win, props = window, window.properties
    lay = win.scene.layouts[0]
    win.viewport.layout_view.selected = [("detail", lay.details[0])]
    props.refresh()
    assert not any(props.form.isRowVisible(r) for r in props._bar_rows)


def test_the_layout_tools_are_there_on_a_sheet_only(window, _qapp):
    from PySide6.QtWidgets import QToolButton
    from blackbyrd3d.ui.tool_palette import ToolPalette
    palette = window._tools_toolbar.findChild(ToolPalette)
    tools = [b for b in palette.findChildren(QToolButton)
             if b.text() in ("Move what a detail shows", "Scale bar",
                             "North arrow",
                             "Save layout", "Load layout")]
    assert len(tools) == 5
    assert all(not b.icon().isNull() and not b.isHidden() for b in tools)
    window.switch_space("model")
    assert all(b.isHidden() for b in tools)
    card = window._show_toolbar_categories()
    assert "layout" not in card.boxes       # no choice: always on a sheet
    card.close()


def test_a_fresh_window_has_no_layout_tools(tmp_path, monkeypatch, _qapp):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    from PySide6.QtWidgets import QToolButton
    from blackbyrd3d.app import MainWindow
    win = MainWindow()
    assert next(b for b in win._tools_toolbar.findChildren(QToolButton)
                if b.text() == "Scale bar").isHidden()
    win.close()
