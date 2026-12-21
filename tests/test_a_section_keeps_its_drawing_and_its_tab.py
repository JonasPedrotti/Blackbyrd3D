"""What is drawn in a section stays in it, and each section has a tab
between Model and the sheets, with a view of its own."""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import clipping
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import DetailView
from blackbyrd3d.fileio import native
from blackbyrd3d.ui import section_mark


@pytest.fixture(scope="module")
def _qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(_qapp):
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((0, 0, 0), 10, 6, 4), name="House")
    w.viewport.set_view("top")
    w.viewport.zoom_extents()
    yield w
    w.mark_saved()
    w.close()


def _run(win, name, *answers):
    win.processor.run(name)
    for a in answers:
        win.processor.provide_text(a)
    if win.processor.busy:
        win.processor.provide_text("")
    assert not win.processor.busy


def _section(win, y=3):
    before = {o.id for o in clipping.sections_of(win.scene)}
    _run(win, "sectionview", f"-1,{y},0", f"11,{y},0", "5,20,0")
    return next(o for o in clipping.sections_of(win.scene)
                if o.id not in before)


def _line(win, *ends):
    before = set(win.scene.objects)
    _run(win, "line", *ends)
    return next(o for o in win.scene.all() if o.id not in before)


def _tabs(win):
    return [win.space_tabs.tabText(i) for i in range(win.space_tabs.count())]


def _open(win, name):
    win.space_tabs.setCurrentIndex(_tabs(win).index(name))


def _shown(vp):
    return {o.id for o in vp._drawn_objects()}


# -- the drawing --------------------------------------------------------------

def test_a_line_drawn_in_a_section_shows_there_alone(win):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    assert line.in_section == section.id
    vp = win.viewport
    assert line.id in _shown(vp) and line.id in {o.id for o in
                                                 vp._shown_here()}
    _open(win, "Model")
    assert line.id not in _shown(vp)
    assert line.id not in {o.id for o in vp._shown_here()}
    assert not win.scene.is_selectable(line.id)
    win.selection.select_all()
    assert line.id not in win.selection.ids


def test_a_sheet_shows_it_only_in_a_detail_the_section_cuts(win):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    detail = DetailView()
    assert line.id in detail.left_out(win.scene)
    clipping.switch(win.scene, section.id, detail.id, True)
    assert line.id not in detail.left_out(win.scene)


def test_a_solid_or_a_line_off_the_cut_belongs_to_the_model(win):
    _section(win)
    before = set(win.scene.objects)
    _run(win, "box", "1,3,1", "2,3,2", "1")
    solid = next(o for o in win.scene.all() if o.id not in before)
    assert solid.kind == "solid" and solid.in_section is None
    assert _line(win, "1,4,1", "9,4,2").in_section is None


def test_a_pick_on_something_behind_lands_in_the_cut(win):
    section = _section(win)
    vp = win.viewport
    vp.point_mode = True
    corner = vp.camera.project(np.array([[0.0, 6.0, 4.0]]), vp.width(),
                               vp.height())[0]
    p = vp.world_point_at(corner[0] + 1, corner[1] + 1)
    assert p == pytest.approx((0, 3, 4), abs=1e-6)
    assert vp.section == section.id


def test_the_drawing_goes_along_with_the_section(win):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    shift = np.eye(4)
    shift[:3, 3] = (2, 1, 0)        # along itself, it only slides past
    win.scene.move([section.id], shift)
    assert win.scene.get(line.id).bbox() == pytest.approx(
        np.array([(1, 4, 1), (9, 4, 2)]), abs=1e-5)
    # both picked and moved, it is not moved twice
    win.scene.move([section.id, line.id], (0, 1, 0))
    assert win.scene.get(line.id).bbox()[0][1] == pytest.approx(5, abs=1e-5)


def test_turned_with_the_section_the_drawing_stays_upright(win):
    section = _section(win)
    line = _line(win, "5,3,1", "5,3,3")
    win.scene.replace_shape(section.id, g.rotate(
        section.shape, (5, 3, 0), (0, 0, 1), 90))
    assert win.scene.get(line.id).bbox() == pytest.approx(
        np.array([(5, 3, 1), (5, 3, 3)]), abs=1e-5)
    line = win.scene.get(line.id)
    assert clipping.lies_in(line, *clipping.plane_of(
        win.scene.get(section.id)))


def test_deleting_a_section_takes_its_drawing_and_undo_brings_both(win):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    _open(win, "Model")
    win.history.checkpoint("delete")
    win.scene.remove(section.id)
    assert win.scene.get(line.id) is None
    win.history.undo()
    assert win.scene.get(line.id).in_section == section.id
    assert "A-A" in _tabs(win)


def test_a_copy_stays_in_it_and_an_extrusion_leaves_it(win):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    copy, = win.scene.copy([line], (0, 0, 1))
    assert copy.in_section == section.id
    face = win.scene.replace_shape(copy.id, g.extrude(
        copy.shape, (0, 1, 0), 2))
    assert face.kind == "surface" and face.in_section is None


def test_pasted_into_another_section_it_lies_in_that_one(win):
    _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    win.selection.set([line.id])
    win._copy_selected()
    _open(win, "Model")
    other = _section(win, y=5)
    win._paste_in_model(win._clipboard[1], groups=win._clipboard[2],
                        sections=win._clipboard_sections)
    pasted = win.scene.get(win.selection.ids[0])
    assert pasted.in_section == other.id
    assert pasted.bbox() == pytest.approx(
        np.array([(1, 5, 1), (9, 5, 2)]), abs=1e-5)


def test_properties_set_a_line_free_and_take_it_back(win):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    win.selection.set([line.id])
    props = win.properties
    props.refresh()
    assert props.drawn_in.currentText() == "A-A"
    props.drawn_in.setCurrentIndex(0)
    props._set_drawn_in()
    assert win.scene.get(line.id).in_section is None
    props.refresh()
    props.drawn_in.setCurrentIndex(1)
    props._set_drawn_in()
    assert win.scene.get(line.id).in_section == section.id


def test_it_is_kept_in_the_file_and_when_a_file_is_merged(win, tmp_path):
    from blackbyrd3d.core.scene import Scene
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    path = str(tmp_path / "house.byrd")
    native.save_scene(win.scene, path)
    fresh = Scene()
    native.load_scene(fresh, path)
    assert fresh.get(line.id).in_section == section.id
    native.merge_scene(fresh, path)
    ids = {o.id for o in clipping.sections_of(fresh)}
    drawn = [o.in_section for o in fresh.all() if o.in_section]
    assert len(ids) == 2 and set(drawn) == ids


# -- the tabs -----------------------------------------------------------------

def test_each_section_has_a_tab_between_model_and_the_sheets(win):
    win._new_sheet("A3")
    win.switch_space("model")
    _section(win)
    assert _tabs(win) == ["Model", "A-A", win.scene.layouts[0].name]
    assert win.open_tab.startswith("section:") and win.space == "model"
    assert win.space_tabs.currentIndex() == 1


def test_each_tab_keeps_its_own_view_and_model_is_left_alone(win):
    vp = win.viewport
    model = vp.camera.state()
    _section(win)
    vp.camera.zoom(4)
    vp.set_display_mode("wireframe")
    near = vp.camera.state()
    _open(win, "Model")
    assert vp.camera.state() == model and vp.section is None
    assert vp.display_mode != "wireframe" and vp.view_title() == "Top"
    _open(win, "A-A")
    assert vp.camera.state() == near and vp.display_mode == "wireframe"
    assert not vp.undo_view(), "undoview stepped out of the tab"


def test_from_a_section_to_a_sheet_and_back_to_the_model(win):
    vp = win.viewport
    model = vp.camera.state()
    lay = win._new_sheet("A3")
    win.switch_space("model")
    _section(win)
    win.switch_space(lay.id)
    assert vp.space == lay.id and vp.section is None
    win.switch_space("model")
    assert vp.camera.state() == model


def test_a_named_view_or_leaving_goes_to_the_model_tab(win):
    section = _section(win)
    win.viewport.set_view("front")
    assert win.open_tab == "model" and win.space_tabs.currentIndex() == 0
    assert win.viewport.view_title() == "Front"
    _open(win, "A-A")
    assert win.viewport.section == section.id
    win.viewport.leave_section()
    assert win.open_tab == "model" and win.viewport.view_title() == "Front"


def test_renaming_and_deleting_from_the_tab(win, monkeypatch):
    section = _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    assert win._layout_tab_menu(0) is None
    assert [a.text() for a in win._layout_tab_menu(1).actions()] == [
        "Place on Sheet", "", "Rename…", "Delete"]
    assert win.rename_section(section.id, "Ansicht Süd")
    assert _tabs(win)[1] == "Ansicht Süd"
    monkeypatch.setattr(win, "_confirm_section_delete", lambda *_: False)
    assert not win.delete_section(section.id)
    monkeypatch.setattr(win, "_confirm_section_delete", lambda *_: True)
    assert win.delete_section(section.id)
    assert _tabs(win) == ["Model"] and win.open_tab == "model"
    assert win.viewport.section is None and win.scene.get(line.id) is None


def test_what_a_tab_does_not_show_is_let_go_of(win):
    _section(win)
    line = _line(win, "1,3,1", "9,3,2")
    win.selection.set([line.id])
    _open(win, "Model")
    assert line.id not in win.selection.ids


def test_a_file_saved_on_a_section_tab_opens_on_it(win, tmp_path):
    vp = win.viewport
    model = vp.camera.state()
    section = _section(win)
    path = str(tmp_path / "house.byrd")
    win.store_view_settings()
    assert vp.section == section.id, "saving turned the view"
    native.save_scene(win.scene, path)
    win.switch_space("model")
    native.load_scene(win.scene, path)
    win.apply_view_settings()
    assert vp.section == section.id
    assert win.space_tabs.currentIndex() == 1
    win.switch_space("model")
    assert vp.camera.state() == pytest.approx(model)


# -- the mark -----------------------------------------------------------------

def test_the_mark_stands_in_plan_and_looks_the_right_way(win):
    _section(win)
    _open(win, "Model")
    vp = win.viewport
    (name, style, _color, ends, look), = vp._section_marks()
    assert (name, style) == ("A-A", "arrow")
    assert sorted(ends[:, 0]) == pytest.approx([-1, 11])
    assert ends[:, 1] == pytest.approx([3, 3])
    assert look == pytest.approx((0, 1, 0))
    for view in ("front", "right", "perspective"):
        vp.set_view(view)
        assert vp._section_marks() == []


def test_other_sections_do_not_stand_in_an_elevation(win):
    a, b = _section(win), None
    _open(win, "Model")
    b = _section(win, y=5)
    vp = win.viewport
    assert not {a.id, b.id} & _shown(vp)
    _open(win, "Model")
    assert {a.id, b.id} <= _shown(vp)
    vp.set_view("front")
    assert not {a.id, b.id} & _shown(vp)
    win.selection.set([a.id])
    assert a.id in _shown(vp)


@pytest.mark.parametrize("name, ends", [
    ("A-A", ("A", "A")), ("B - B'", ("B", "B'")),
    ("Ansicht Süd", ("Ansicht Süd",) * 2),
    ("Haus-Garten", ("Haus-Garten",) * 2)])
def test_the_letters_at_the_ends(name, ends):
    assert section_mark.letters(name) == ends


def test_a_button_in_properties_chooses_the_style(win):
    section = _section(win)
    _open(win, "Model")
    win.selection.set([section.id])
    win.properties.refresh()
    strip = win.properties.section_mark
    assert strip.value() == "arrow"
    strip.button("triangle").click()
    assert win.scene.get(section.id).clip_plane["mark"] == "triangle"
    assert win.viewport._section_marks()[0][1] == "triangle"
    # a style there used to be
    win.scene.update(section.id, clip_plane={**section.clip_plane,
                                             "mark": "circle"})
    assert win.viewport._section_marks()[0][1] == "arrow"


@pytest.mark.parametrize("style", section_mark.STYLES)
def test_every_style_paints(_qapp, style):
    from PySide6.QtGui import QColor, QImage, QPainter
    img = QImage(200, 100, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0))
    p = QPainter(img)
    section_mark.paint(p, (50, 60), (150, 60), (0, -1), style, "A-A",
                       QColor(255, 255, 255))
    p.end()
    lit = sum(img.pixelColor(x, y).lightness() > 128
              for x in range(200) for y in range(100))
    assert lit


@pytest.mark.parametrize("y", [60.0, 60.3, 60.5, 60.8])
@pytest.mark.parametrize("turned", [False, True])
def test_the_triangle_stands_flush_on_the_line(_qapp, y, turned):
    from PySide6.QtGui import QColor, QImage, QPainter
    img = QImage(200, 200, QImage.Format.Format_ARGB32)
    img.fill(QColor(255, 255, 255))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    ends = ((50, y), (150, y)) if not turned else ((y, 50), (y, 150))
    section_mark.paint(p, *ends, (1, 0) if turned else (0, -1), "triangle",
                       "A-A", QColor(0, 0, 0))
    p.end()

    def far_edge(along):
        """The shades across the edge away from the triangle's tip."""
        return [img.pixelColor(*((k, along) if turned else (along, k)))
                .lightness() for k in (range(55, 60) if turned
                                       else range(61, 66))]
    # under the bare line's end and all along the foot of the triangle
    edges = [far_edge(c) for c in [*range(43, 65), *range(137, 157)]]
    assert all(max(abs(a - b) for a, b in zip(e, edges[0])) <= 3
               for e in edges)
