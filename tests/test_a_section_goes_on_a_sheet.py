"""A section placed on a sheet: a detail aimed, cut, locked and titled by
itself, which follows its section, and the marks of the others in plan."""

from __future__ import annotations

import ezdxf
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import clipping
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import (DetailView, Layout, detail_label_lines,
                                     detail_project)
from blackbyrd3d.fileio import native
from blackbyrd3d.fileio.dxf import export_layout_dxf
from blackbyrd3d.fileio.svg import export_layout_svg
from blackbyrd3d.ui import section_mark


@pytest.fixture(scope="module")
def _qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(_qapp):
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.units = "m"
    w.scene.add(g.boolean_difference(
        g.make_box((0, 0, 0), 10, 6, 4), g.make_box((1, 1, 1), 8, 4, 2)),
        name="House")
    w.viewport.set_view("top")
    w.viewport.zoom_extents()
    w.scene.layouts.append(Layout(name="Plan"))
    w.scene.notify("layouts")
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
    win.switch_space("model")
    before = {o.id for o in clipping.sections_of(win.scene)}
    _run(win, "sectionview", f"-1,{y},0", f"11,{y},0", "5,20,0")
    return next(o for o in clipping.sections_of(win.scene)
                if o.id not in before)


def _placed(win, section, *answers):
    lay = win.scene.layouts[0]
    win.place_section(section.id, lay.id)
    for a in answers or ("20,20", ""):
        win.processor.provide_text(a)
    assert not win.processor.busy
    return lay.details[-1]


def _hlr(win, detail):
    return win.viewport.layout_view._detail_hlr(detail)


def _cut_area(data):
    from blackbyrd3d.ui.layout_view import _area
    return sum(_area(r[0]) - sum(_area(h) for h in r[1:])
               for r in data["cut"])


def test_a_section_is_placed_aimed_cut_locked_and_titled(win):
    a = _section(win)
    det = _placed(win, a)
    assert det.section == a.id and det.locked and not det.perspective
    assert detail_label_lines(det, "m") == ["A-A", "1:100"]
    # 10 x 4 m at 1:100 with room round it
    assert (det.w, det.h) == pytest.approx((124, 64))
    # the walls of the box, cut: 10 x 4 less the 8 x 2 room
    assert _cut_area(_hlr(win, det)) == pytest.approx(24, rel=1e-3)
    assert det.id not in a.clip_plane["on_in"]
    assert win.scene.placing_detail is None


def test_the_view_option_lists_the_sections(win):
    a = _section(win)
    lay = win.scene.layouts[0]
    win.switch_space(lay.id)
    _run(win, "detail", "View", "A-A", "20,20", "120,120")
    assert lay.details[-1].section == a.id
    _run(win, "detail", "View", "Top", "150,20", "250,120")
    top = lay.details[-1]
    assert not top.section and not top.locked and top.show_hidden
    assert not _hlr(win, top)["cut"]


def test_a_cancelled_detail_leaves_nothing_behind(win):
    a = _section(win)
    win.place_section(a.id, win.scene.layouts[0].id)
    win.processor.provide_text("20,20")
    win.processor.cancel()
    assert win.scene.placing_detail is None
    assert not win.scene.layouts[0].details


def test_it_follows_a_move_a_turn_a_rename_and_undo(win):
    a = _section(win)
    det = _placed(win, a)
    scene = win.scene
    at = list(det.target)
    win.history.checkpoint("move", "model")
    m = np.eye(4)
    m[:3, 3] = (2, -2.5, 0)
    scene.move([a.id], m)
    assert det.target == pytest.approx([at[0], at[1] - 2.5, at[2]])
    # in the wall now
    assert _cut_area(_hlr(win, det)) == pytest.approx(40, rel=1e-3)
    win.history.undo("model")
    det = scene.layouts[0].details[-1]
    assert det.target == pytest.approx(at)
    assert _cut_area(_hlr(win, det)) == pytest.approx(24, rel=1e-3)

    scene.replace_shape(a.id, g.rotate(scene.get(a.id).shape, (5, 3, 0),
                                       (0, 0, 1), 90))
    normal = clipping.plane_of(scene.get(a.id))[1]
    assert (det.azimuth, det.elevation) == pytest.approx(
        clipping.facing(normal))
    assert win.rename_section(a.id, "Nordansicht")
    assert detail_label_lines(det, "m")[0] == "Nordansicht"
    det.label_title = "Eigener Titel"
    assert detail_label_lines(det, "m")[0] == "Eigener Titel"


def test_a_deleted_section_comes_back_with_undo(win):
    a = _section(win)
    det = _placed(win, a)
    assert win.delete_section(a.id)
    assert det.section_name == "" and not _hlr(win, det)["cut"]
    win.history.undo("model")
    det = win.scene.layouts[0].details[-1]
    assert det.section_name == "A-A" and _hlr(win, det)["cut"]


def test_the_sections_drawing_shows_there_and_only_there(win):
    a = _section(win)
    win.switch_space(clipping.section_key(a.id))
    before = set(win.scene.objects)
    # across the cut wall and through the room
    _run(win, "line", "0.2,3,0.5", "9.8,3,2.5")
    line = next(o for o in win.scene.all() if o.id not in before)
    assert line.in_section == a.id
    det = _placed(win, a)

    def length(data):
        return sum(float(np.linalg.norm(np.diff(np.asarray(p, float)[:, :2],
                                                axis=0), axis=1).sum())
                   for i, _lt, polys in data["visible_by_obj"]
                   if i == line.id for p in polys)
    assert length(_hlr(win, det)) == pytest.approx(np.hypot(9.6, 2),
                                                   rel=1e-3)
    top = DetailView(x=200, w=100, h=80, target=[5, 3, 2], scale_denom=.1)
    win.scene.layouts[0].details.append(top)
    win.scene.notify("layouts")
    assert length(_hlr(win, top)) == 0


def test_what_is_drawn_inside_the_detail_belongs_to_the_section(win):
    a = _section(win)
    det = _placed(win, a)
    win.viewport.layout_view.entered_detail = det.id
    before = set(win.scene.objects)
    _run(win, "line", "1,3,1", "4,3,2")
    line = next(o for o in win.scene.all() if o.id not in before)
    assert line.in_section == a.id


def test_a_plan_carries_the_marks(win):
    a = _section(win)
    det = _placed(win, a)
    assert section_mark.sheet_marks(win.scene, det) == []
    top = DetailView(x=200, y=20, w=160, h=100, target=[5, 3, 2],
                     scale_denom=.1)
    win.scene.layouts[0].details.append(top)
    win.scene.notify("layouts")
    (mark,) = section_mark.sheet_marks(win.scene, top)
    assert [p[2] for p in mark if p[0] == "text"] == ["A", "A"]
    ends = np.array([p[1][1] for p in mark if p[0] == "path"]) \
        * section_mark.UNIT_MM * (1, -1)
    assert ends[0] == pytest.approx(detail_project(top, (-1, 3, 0)))
    assert ends[1] == pytest.approx(detail_project(top, (11, 3, 0)))
    # looking north, up the sheet
    tips = [p[1][0] for p in mark if p[0] == "fill"]
    assert all(-t[1] * section_mark.UNIT_MM > ends[0][1] for t in tips)

    win.scene.update(a.id, visible=False)
    assert section_mark.sheet_marks(win.scene, top) == []


@pytest.mark.parametrize("style", section_mark.STYLES)
def test_the_letters_stay_inside_a_tight_frame(win, style):
    a = _section(win)
    win.scene.update(a.id, clip_plane={**a.clip_plane, "mark": style})
    top = DetailView(x=20, y=20, w=80, h=60, target=[5, 3, 2],
                     scale_denom=.1)
    (mark,) = section_mark.sheet_marks(win.scene, top)
    for part in mark:
        points = [part[1]] if part[0] == "text" else part[1]
        for x, y in np.asarray(points, float) * section_mark.UNIT_MM:
            assert 20 <= x <= 100 and 20 <= -y <= 80
    # nothing to mark where the line is out of the frame
    top.target = [5, 30, 2]
    assert section_mark.sheet_marks(win.scene, top) == []


def test_marks_go_out_in_dxf_and_svg(win, tmp_path):
    _section(win)
    lay = win.scene.layouts[0]
    lay.details.append(DetailView(x=20, y=20, w=160, h=100, target=[5, 3, 2],
                                  scale_denom=.1, show_label=False,
                                  display_mode="technical"))
    win.scene.notify("layouts")
    export_layout_dxf(win, lay, str(tmp_path / "a.dxf"))
    found = [e for e in ezdxf.readfile(tmp_path / "a.dxf").modelspace()
             if e.dxf.layer == "SECTION"]
    assert [e.dxf.text for e in found if e.dxftype() == "TEXT"] == ["A", "A"]
    assert sum(e.dxftype() == "HATCH" for e in found) == 2
    export_layout_svg(win, lay, str(tmp_path / "a.svg"))
    assert (tmp_path / "a.svg").read_text(encoding="utf-8").count(
        ">A</text>") == 2


def test_it_survives_a_save_and_a_copied_sheet(win, tmp_path):
    a = _section(win)
    _placed(win, a)
    win.duplicate_layout(win.scene.layouts[0])
    copy = win.scene.layouts[-1].details[0]
    assert copy.section == a.id and _hlr(win, copy)["cut"]
    path = str(tmp_path / "s.byrd")
    native.save_scene(win.scene, path)
    from blackbyrd3d.core.scene import Scene
    other = Scene()
    native.load_scene(other, path)
    det = other.layouts[0].details[0]
    assert (det.section, det.section_name, det.locked) == (a.id, "A-A", True)
    assert clipping.cuts_in(other.get(a.id), det.id)


def test_properties_choose_a_section_for_a_detail(win):
    a = _section(win)
    lay = win.scene.layouts[0]
    det = DetailView(x=20, y=20, w=160, h=100, target=[5, 3, 2],
                     scale_denom=.1)
    lay.details.append(det)
    win.switch_space(lay.id)
    win.viewport.layout_view.selected = [("detail", det)]
    win.scene.notify("layouts")
    combo = win.properties.detail_view_combo
    assert combo.currentText() == "Top"
    combo.setCurrentText("A-A")
    assert det.section == a.id and det.locked
    assert combo.currentText() == "A-A"
    det.locked = False
    win.scene.notify("layouts")
    combo.setCurrentText("Top")
    assert det.section == "" and not _hlr(win, det)["cut"]


def test_an_elevation_named_like_a_view_can_still_be_chosen(win):
    a = _section(win)
    win.rename_section(a.id, "Front")
    assert list(clipping.section_choices(win.scene, ("Front",))) \
        == ["Front (section)"]
    assert _placed(win, a).section == a.id


def test_a_plan_makes_room_for_the_lines_and_is_not_marked_itself(win):
    a = _section(win)
    win.viewport.set_view("front")
    win.switch_space("model")
    _run(win, "sectionview", "-1,0,2", "11,0,2", "5,0,-9")
    plan = next(o for o in clipping.sections_of(win.scene) if o.id != a.id)
    assert clipping.is_level(plan)
    det = _placed(win, plan)
    assert (det.w, det.h) == pytest.approx((144, 84))   # the line's 12 x 6
    assert len(section_mark.sheet_marks(win.scene, det)) == 1
    assert section_mark.sheet_marks(win.scene, _placed(win, a)) == []
