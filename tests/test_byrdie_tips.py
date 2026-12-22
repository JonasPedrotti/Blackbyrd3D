"""Byrdie's tips: one per launch, stepped through, counted, and switchable off."""

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from blackbyrd3d.ui import byrdie_tips
from tests.test_default_shortcuts import open_window  # noqa: F401


def _tip(word):
    return next(i for i, (t, _) in enumerate(byrdie_tips.TIPS) if word in t)


def _settle():
    for _ in range(5):
        QApplication.processEvents()


def test_card_counts_and_steps_through_every_tip(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, 0)
    _settle()
    total = len(byrdie_tips.TIPS)
    for i in range(total):
        assert card.isVisible()
        assert card.counter.text() == f"{i + 1}/{total}"
        label = card.speech.label
        assert label.width() >= label.sizeHint().width(), \
            f"Tip {i + 1} is cut off"
        assert card.geometry().right() <= window.width()
        last = i == total - 1
        assert ("Next tip" in card.btn_next.text()) != last
        card.btn_next.click()
        _settle()
    assert not card.isVisible(), "The last tip's button closes the card"
    assert not card.glow.isVisible() and not card.menu_picture.isVisible()
    assert not card.keys_picture.isVisible()
    assert window.cfg.get("tips", "next") == 0, "Help > Tips starts over"
    assert window.cfg.get("tips", "enabled") is False,         "Got it on the last tip turns them off"


def test_each_tip_points_at_something(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, 0)
    for i in range(len(byrdie_tips.TIPS) - 1):   # the farewell points at none
        card.show_tip(i)
        _settle()
        assert (card.glow.isVisible() or card.menu_picture.isVisible()
                or card.keys_picture.isVisible()), \
            f"Tip {i + 1} has nothing to glow at"


def test_tips_go_from_the_basics_outwards(open_window):
    texts = [text for text, _where in byrdie_tips.TIPS]
    order = ["F1 to F4", "show or hide tools", "variant", "view title",
             "F5 to F9", "Ctrl+Shift+click", "Click a curve",
             "Up here", "blocks and groups", "Joints", "Motors", "units",
             "Shortcuts", "Aliases",
             "Good luck"]
    at = [next(i for i, t in enumerate(texts) if key in t) for key in order]
    assert at == list(range(len(order)))


def test_function_keys_show_as_keycaps_on_the_card(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, 0)
    _settle()
    keys = card.keys_picture
    assert keys.isVisible() and keys.parent() is card
    assert [k for k, _ in keys.keys] == ["F1", "F2", "F3", "F4"]
    area = window.viewport_area
    top = area.mapTo(window, area.rect().topLeft())
    centre = area.mapTo(window, area.rect().center())
    assert abs(card.geometry().center().x() - centre.x()) <= 2, "Centred"
    assert card.y() < top.y() + 60, "At the top of the viewports"
    card.show_tip(_tip("F5 to F9"))
    _settle()
    assert [k for k, _ in keys.keys] == ["F5", "F6", "F7", "F8", "F9"]
    card.show_tip(1)
    _settle()
    assert not keys.isVisible()


def test_display_modes_tip_brings_a_cube_and_takes_it_away(open_window):
    window = open_window()
    assert not window.scene.all()
    layers = len(window.scene.layers.all())
    card = byrdie_tips.show_tips(window, _tip("F5 to F9"))
    _settle()
    cube, plane = window.scene.all()
    assert cube.layer_id != plane.layer_id, "Plaster Color shows two colours"
    assert len(window.scene.layers.all()) == layers + 1
    card.btn_next.click()
    _settle()
    assert window.scene.all() == [cube, plane], "Kept to pick parts of"
    card.show_tip(_tip("Up here"))
    _settle()
    assert not window.scene.all()
    assert len(window.scene.layers.all()) == layers
    card.show_tip(_tip("F5 to F9"))
    card.dismiss()
    assert not window.scene.all()


def test_undo_does_not_bring_the_tried_cube_back(open_window):
    from blackbyrd3d.core import geometry
    window = open_window()
    layers = len(window.scene.layers.all())
    card = byrdie_tips.show_tips(window, _tip("Ctrl+Shift+click"))
    _settle()
    assert [k for k, _ in card.keys_picture.keys] == ["Ctrl", "Shift", "Click"]
    cube = window.scene.all()[0]
    window.selection.toggle_subobject(cube.id, "face", 0)
    window.history.checkpoint("push")
    window.scene.replace_shape(cube.id,
                               geometry.make_box((-5, -5, 0), 10, 10, 20))
    card.btn_next.click()
    _settle()
    assert not window.selection.subobjects
    window.history.undo()
    _settle()
    assert not window.scene.all()
    assert len(window.scene.layers.all()) == layers


def test_the_control_point_tip_brings_a_curve_to_try_it_on(open_window):
    from blackbyrd3d.core import geometry
    window = open_window()
    card = byrdie_tips.show_tips(window, _tip("Alt+click"))
    _settle()
    curve, = window.scene.all()
    assert curve.id in window.scene.cv_enabled
    window.history.checkpoint("add control point")
    window.scene.replace_shape(
        curve.id, geometry.insert_knots_at_spans(curve.shape))
    card.btn_next.click()
    _settle()
    assert not window.scene.all() and not window.scene.cv_enabled
    window.history.undo()
    _settle()
    assert not window.scene.all()


def test_no_cube_when_the_drawing_has_something(open_window):
    from blackbyrd3d.core import geometry
    window = open_window()
    window.scene.add(geometry.make_box((0, 0, 0), 5, 5, 5))
    byrdie_tips.show_tips(window, _tip("F5 to F9"))
    _settle()
    assert len(window.scene.all()) == 1


def test_the_view_strip_tip_glows_at_the_strip(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, _tip("Up here"))
    _settle()
    strip = window.view_strip
    ring = card.glow.geometry()
    top_left = strip.mapTo(window, strip.rect().topLeft())
    assert ring.contains(top_left.x() + 10, top_left.y() + 5)


def test_the_structure_tip_shows_a_group_unfolded(open_window):
    window = open_window()
    scene, tabs = window.scene, window._lists_title.tabs
    page = tabs.currentIndex()
    card = byrdie_tips.show_tips(window, _tip("blocks and groups"))
    _settle()
    assert tabs.tabText(tabs.currentIndex()) == "Structure"
    cabinet, drawer = scene.all()
    assert cabinet.group_id and cabinet.group_id == drawer.group_id
    tree = window.structure_panel.tree
    group = tree.topLevelItem(0)
    assert tree.topLevelItemCount() == 1 and group.childCount() == 2
    assert group.isExpanded()
    for row in (group, group.child(0), group.child(1)):
        centre = tree.viewport().mapTo(window,
                                       tree.visualItemRect(row).center())
        assert card.glow.geometry().contains(centre)
        assert not card.geometry().contains(centre), "The card hides the tree"
    box, corner = drawer.bbox(), card.geometry().topRight()
    card.btn_next.click()
    _settle()
    assert card.geometry().topRight() == corner, "The card stays put"
    assert len(scene.joints) == 1, "On to Joints, with the same drawer"
    assert all(o.group_id is None for o in scene.all())
    assert scene.all()[1].bbox()[0] == pytest.approx(box[0], abs=1e-5)
    for _tip_after in ("Motors", "units"):
        card.btn_next.click()
        _settle()
    assert not scene.all() and tabs.currentIndex() == page


def test_the_structure_tip_leaves_a_drawing_alone(open_window):
    from blackbyrd3d.core import geometry
    window = open_window()
    window.scene.add(geometry.make_box((0, 0, 0), 5, 5, 5))
    card = byrdie_tips.show_tips(window, _tip("blocks and groups"))
    _settle()
    assert len(window.scene.all()) == 1
    assert card.glow.isVisible()
    card.dismiss()
    assert window._lists.currentWidget() is window.layers_panel


def test_the_joints_tip_brings_a_drawer_that_slides(open_window):
    window = open_window()
    scene, tabs = window.scene, window._lists_title.tabs
    layers, page = len(scene.layers.all()), tabs.currentIndex()
    card = byrdie_tips.show_tips(window, _tip("Joints"))
    _settle()
    cabinet, drawer = scene.all()
    (joint,) = scene.joints
    assert joint.home == 4.5 and abs(joint.value() - 4.5) < 1e-6
    assert tabs.tabText(tabs.currentIndex()) == "Joints"
    row = window.joints_panel.rows[joint.id]
    slider = row.slider
    centre = slider.mapTo(window, slider.rect().center())
    assert card.glow.isVisible() and card.glow.geometry().contains(centre)
    assert not card.geometry().contains(centre), "The card hides the slider"
    still, before = cabinet.bbox(), scene.get(drawer.id).bbox()
    slider.setValue(slider.maximum())
    _settle()
    assert scene.get(cabinet.id).bbox() == still
    assert scene.get(drawer.id).bbox()[0][1] < before[0][1] - 4, "Opens"
    card.btn_next.click()
    _settle()
    assert [o.id for o in scene.all()] == [cabinet.id, drawer.id], \
        "On to Motors, with the same drawer"
    assert scene.joints[0].motor == (6.0, "")
    card.btn_next.click()
    _settle()
    assert not scene.all() and not scene.joints
    assert len(scene.layers.all()) == layers
    assert tabs.currentIndex() == page
    assert not tabs.isTabVisible(3), "No joints, no tab"
    window.history.undo()
    _settle()
    assert not scene.all() and not scene.joints


def test_the_drawer_goes_while_pose_is_running(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, _tip("Joints"))
    _settle()
    window.run_command("pose")
    _settle()
    card.dismiss()
    _settle()
    assert window.processor.active is None
    assert not window.scene.all() and not window.scene.joints


def test_the_joints_tip_leaves_a_drawing_alone(open_window):
    from blackbyrd3d.core import geometry
    window = open_window()
    window.scene.add(geometry.make_box((0, 0, 0), 5, 5, 5))
    card = byrdie_tips.show_tips(window, _tip("Joints"))
    _settle()
    assert len(window.scene.all()) == 1 and not window.scene.joints
    assert card.glow.isVisible(), "At the tab, with no joint to show"


def test_the_motors_tip_brings_a_drawer_to_play(open_window):
    from PySide6.QtTest import QTest
    window = open_window()
    scene = window.scene
    card = byrdie_tips.show_tips(window, _tip("Motors"))
    _settle()
    (joint,) = scene.joints
    assert joint.motor == (6.0, "")
    button = window.joints_panel.play_button
    centre = button.mapTo(window, button.rect().center())
    assert card.glow.isVisible() and card.glow.geometry().contains(centre)
    button.click()
    QTest.qWait(300)
    assert window.processor.active.name == "play"
    assert scene.joints[0].value() != 4.5, "The drawer moves"
    card.btn_next.click()
    _settle()
    assert window.processor.active is None
    assert not scene.all() and not scene.joints


def test_the_units_tip_glows_at_the_units_button(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, _tip("units"))
    _settle()
    button = window._status_line.units_button
    centre = button.mapTo(window, button.rect().center())
    assert card.glow.isVisible() and card.glow.geometry().contains(centre)
    assert not card.geometry().contains(centre), "The card hides the button"


def test_the_last_tip_says_goodbye_and_where_to_report(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, len(byrdie_tips.TIPS) - 1)
    _settle()
    text = card.speech.label.text()
    assert "Good luck" in text and byrdie_tips.ISSUES in text
    assert card.speech.label.openExternalLinks()
    assert card.btn_next.text() == "Got it"
    assert not card.btn_off.isVisible() and not card.btn_close.isVisible()
    card.show_tip(0)
    _settle()
    assert card.btn_off.isVisible() and card.btn_close.isVisible()


def test_the_next_launch_shows_the_next_tip(open_window):
    window = open_window()
    byrdie_tips.show_tips(window)
    assert window.cfg.get("tips", "next") == 1
    window._tip_card.dismiss()
    card = byrdie_tips.show_tips(window)
    assert card.counter.text().startswith("2/")


def test_no_more_tips_turns_them_off(open_window, monkeypatch):
    monkeypatch.setattr(QApplication, "platformName",
                        staticmethod(lambda: "windows"))
    monkeypatch.delenv("BYRD3D_NO_WELCOME", raising=False)
    window = open_window()
    assert byrdie_tips.should_show(window)
    card = byrdie_tips.show_tips(window)
    card.btn_off.click()
    assert not card.isVisible() and not card.glow.isVisible()
    assert not byrdie_tips.should_show(window)


def test_the_cross_only_closes_for_now(open_window, monkeypatch):
    monkeypatch.setattr(QApplication, "platformName",
                        staticmethod(lambda: "windows"))
    monkeypatch.delenv("BYRD3D_NO_WELCOME", raising=False)
    window = open_window()
    card = byrdie_tips.show_tips(window)
    card.btn_close.click()
    assert not card.isVisible()
    assert byrdie_tips.should_show(window)


def test_help_menu_brings_the_tips_back(open_window):
    window = open_window()
    window.cfg.set("tips", "enabled", False)
    actions = [a for a in window.findChildren(QAction) if a.text() == "Tips"]
    assert len(actions) == 1, "Help needs a Tips entry"
    actions[0].trigger()
    _settle()
    assert window._tip_card.isVisible()
    assert window._tip_card.counter.text().startswith("1/")


def test_tests_and_headless_runs_get_no_tips(open_window):
    assert not byrdie_tips.should_show(open_window())
