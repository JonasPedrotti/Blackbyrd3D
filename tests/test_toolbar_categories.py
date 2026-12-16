"""A right-click on the tool strip opens a card that shows and hides whole
categories; Dimension starts hidden and the choice outlives the session."""

import json

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QToolBar, QToolButton, QWidget

from blackbyrd3d.ui.icons import command_icon
from blackbyrd3d.ui.tool_palette import ToolPalette
from blackbyrd3d.ui.toolbar_categories import ToolbarCategories


@pytest.fixture
def windows(tmp_path, monkeypatch, _qapp):
    config = tmp_path / "settings.json"
    monkeypatch.setenv("BYRD3D_CONFIG", str(config))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    opened = []

    def open_window():
        from blackbyrd3d.app import MainWindow

        window = MainWindow()
        opened.append(window)
        window.setUpdatesEnabled(False)
        window.show()
        _qapp.processEvents()
        return window

    open_window.config = config
    yield open_window
    for window in opened:
        window.close()


def _palette(window):
    bar = window.findChild(QToolBar, "toolPalette")
    return bar, bar.findChild(ToolPalette)


def _button(palette, text):
    return next(b for b in palette.findChildren(QToolButton) if b.text() == text)


def test_dim_has_an_icon():
    assert command_icon("dim") is not None


def test_dimension_starts_hidden(windows):
    window = windows()
    _bar, palette = _palette(window)
    assert _button(palette, "Dimension").isHidden()
    assert _button(palette, "Level mark").isHidden()
    assert not _button(palette, "Line").isHidden()


def test_the_draft_tools_have_icons():
    assert command_icon("draftangle") is not None
    assert command_icon("draftanalysis") is not None


def test_cam_starts_hidden_even_with_older_settings(windows):
    windows.config.write_text(json.dumps({"toolbar": {"hidden": []}}),
                              encoding="utf-8")
    window = windows()
    _bar, palette = _palette(window)
    assert _button(palette, "Draft angle").isHidden()
    assert _button(palette, "Draft analysis").isHidden()
    assert not _button(palette, "Dimension").isHidden()


def test_cam_shown_once_stays_shown(windows, _qapp):
    window = windows()
    card = window._show_toolbar_categories()
    _qapp.processEvents()
    card.boxes["cam"].setChecked(True)
    _qapp.processEvents()
    card.close()
    stored = json.loads(windows.config.read_text(encoding="utf-8"))
    assert stored["toolbar"]["shown"] == ["cam"]
    assert "cam" not in stored["toolbar"]["hidden"]
    again = windows()
    _bar, palette = _palette(again)
    assert not _button(palette, "Draft angle").isHidden()


def test_right_click_opens_the_categories_card(windows, _qapp):
    window = windows()
    bar, _palette_ = _palette(window)
    bar.customContextMenuRequested.emit(QPoint(5, 5))
    _qapp.processEvents()
    cards = [w for w in _qapp.topLevelWidgets()
             if isinstance(w, ToolbarCategories) and w.isVisible()]
    assert len(cards) == 1
    boxes = cards[0].boxes
    assert {"transform", "curves", "booleans", "dimension"} <= set(boxes)
    assert not boxes["dimension"].isChecked()
    assert boxes["curves"].isChecked()
    cards[0].close()


def test_ticking_a_category_shows_it_and_is_remembered(windows, _qapp):
    window = windows()
    _bar, palette = _palette(window)
    card = window._show_toolbar_categories()
    _qapp.processEvents()
    card.boxes["dimension"].setChecked(True)
    card.boxes["curves"].setChecked(False)
    _qapp.processEvents()
    assert not _button(palette, "Dimension").isHidden()
    assert _button(palette, "Line").isHidden()
    card.close()

    stored = json.loads(windows.config.read_text(encoding="utf-8"))
    assert stored["toolbar"]["hidden"] == ["curves"]

    again = windows()
    _bar, palette = _palette(again)
    assert not _button(palette, "Level mark").isHidden()
    assert _button(palette, "Circle: center, radius").isHidden()


def test_a_hidden_group_leaves_no_gap(_qapp):
    groups = [[("A", "a"), ("B", "b")], [("C", "c")], [("D", "d")]]
    palette = ToolPalette(groups, lambda c: None, hidden=[1])
    full = ToolPalette([groups[0], groups[2]], lambda c: None)
    assert palette.natural_height() == full.natural_height()
    assert palette.content_height() == full.content_height()
    assert _button(palette, "D").pos() == _button(full, "D").pos()
    palette.set_group_hidden(1, False)
    assert palette.natural_height() > full.natural_height()


def _cards(_qapp):
    return [w for w in _qapp.topLevelWidgets()
            if isinstance(w, ToolbarCategories) and w.isVisible()]


def _right_click(_qapp, widget):
    from PySide6.QtGui import QContextMenuEvent
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5),
                              widget.mapToGlobal(QPoint(5, 5)))
    _qapp.sendEvent(widget, event)
    _qapp.processEvents()


def test_a_right_click_on_a_plain_tool_leaves_the_card_shut(windows, _qapp):
    window = windows()
    _bar, palette = _palette(window)
    _right_click(_qapp, _button(palette, "Mirror"))
    assert _cards(_qapp) == []


def test_a_right_click_on_a_two_click_tool_runs_its_alternative(windows, _qapp):
    window = windows()
    _bar, palette = _palette(window)
    ran = []
    button = _button(palette, "Move")
    button.customContextMenuRequested.disconnect()
    button.customContextMenuRequested.connect(lambda _pos: ran.append("copy"))
    _right_click(_qapp, button)
    assert ran == ["copy"]
    assert _cards(_qapp) == []


def test_a_right_click_on_wyrm_leaves_the_card_shut(windows, _qapp):
    window = windows()
    bar, _palette_ = _palette(window)
    host = bar.findChild(QWidget, "wyrmButton")
    _right_click(_qapp, host.findChild(QToolButton))
    assert _cards(_qapp) == []


def test_a_right_click_beside_the_tools_opens_the_card(windows, _qapp):
    window = windows()
    _bar, palette = _palette(window)
    _right_click(_qapp, palette)
    cards = _cards(_qapp)
    assert len(cards) == 1
    cards[0].close()


def test_assembly_has_icons_and_starts_hidden(windows, _qapp):
    window = windows()
    _bar, palette = _palette(window)
    names = ("Mate two parts", "Hinge: a part turns on another",
             "Slider: a part slides along another",
             "Pose parts on their joints")
    assert all(_button(palette, n).isHidden() for n in names)
    assert all(not _button(palette, n).icon().isNull() for n in names)
    window._set_toolbar_category_shown("assembly", True)
    assert not any(_button(palette, n).isHidden() for n in names)


def test_narrow_panel_tabs_all_stay_in_sight(_qapp):
    from PySide6.QtWidgets import QStackedWidget

    from blackbyrd3d.ui.dock_title import TabbedTitleBar
    from blackbyrd3d.ui.icons import panel_icon
    names = ["Layers", "Structure", "Sheets", "Joints"]
    stack = QStackedWidget()
    for _ in names:
        stack.addWidget(QWidget())
    bar = TabbedTitleBar([(panel_icon(n.lower()), n) for n in names], stack)
    bar.show()
    tabs = bar.tabs
    full = sum(tabs._name_width(i) for i in range(4))
    for width in (full + 80, full - 5, full + 80):
        bar.resize(width, 27)
        _qapp.processEvents()
        assert tabs.compact == (width < full)
        assert not tabs.usesScrollButtons()
        assert all(tabs.isTabVisible(i) for i in range(4))
        assert [tabs.tabText(i) for i in range(4)] == names
        if not tabs.compact:
            assert tabs.tabRect(3).right() <= tabs.width()
        else:
            assert sum(tabs.tabRect(i).width() for i in range(4)) < full
    bar.close()
