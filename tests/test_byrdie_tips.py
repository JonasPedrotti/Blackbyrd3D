"""Byrdie's tips: one per launch, stepped through, counted, and switchable off."""

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from blackbyrd3d.ui import byrdie_tips
from tests.test_default_shortcuts import open_window  # noqa: F401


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
    assert window.cfg.get("tips", "next") == 0, "The next launch starts over"


def test_each_tip_points_at_something(open_window):
    window = open_window()
    card = byrdie_tips.show_tips(window, 0)
    for i in range(len(byrdie_tips.TIPS)):
        card.show_tip(i)
        _settle()
        assert card.glow.isVisible() or card.menu_picture.isVisible(), \
            f"Tip {i + 1} has nothing to glow at"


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
