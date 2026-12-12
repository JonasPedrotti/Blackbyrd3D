"""A newer release says what it brings: the features that have room,
then "and N more" for the rest, on the welcome band and in the popup."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QFrame, QLabel

from blackbyrd3d.ui.update_prompt import fit_highlights
from tests.test_update_check_on_startup import _Main, _welcome_window

_MANY = [f"Feature number {i}" for i in range(1, 13)]


def test_fitting_keeps_what_has_room_and_counts_the_rest():
    words = ["a", "b", "c", "d"]
    assert fit_highlights(words, lambda shown, left: True) == (words, 0)
    assert fit_highlights(words, lambda shown, left: len(shown) <= 2) == (
        ["a", "b"], 2)
    assert fit_highlights(words, lambda shown, left: False) == ([], 4)
    assert fit_highlights([], lambda shown, left: True) == ([], 0)


def test_the_popup_lists_the_first_features_and_how_many_more():
    win = _Main()
    win._on_update_available({"version": "9.9.9", "url": "", "download": "",
                              "highlights": _MANY})
    box = win._update_box
    try:
        text = box.features.text()
        assert "Feature number 1<" in text and "Feature number 5" in text
        assert "Feature number 6" not in text
        assert "and 7 more" in text
        assert not box.features.isHidden()
        win._on_update_available({"version": "9.9.9", "url": "",
                                  "download": "",
                                  "highlights": _MANY[:2]})
        assert "more" not in box.features.text()
        win._on_update_available({"version": "9.9.9", "url": "",
                                  "download": ""})
        assert box.features.isHidden()
    finally:
        box.close()


def test_the_welcome_band_ends_with_how_many_did_not_fit(tmp_path):
    from blackbyrd3d.ui.welcome import WelcomeScreen
    short = [f"Feature {i}" for i in range(1, 41)]
    win = _welcome_window(tmp_path)
    win._welcome = WelcomeScreen(win)
    win._welcome.show()
    # wide, as the test fonts are much wider than a real one
    win._welcome.setFixedWidth(1600)
    QApplication.processEvents()
    try:
        win._on_update_available({"version": "9.9.9", "url": "",
                                  "download": "", "highlights": short})
        band = win._welcome.findChild(QFrame, "update")
        text = band.findChild(QLabel, "newsText").text()
        shown = sum(f">Feature {i}<" in text for i in range(1, 41))
        assert 1 <= shown < 40
        assert f"and {40 - shown} more" in text

        win._welcome.setFixedWidth(1600)
        QApplication.processEvents()
        win._on_update_available({"version": "9.9.9", "url": "",
                                  "download": "",
                                  "highlights": short[:1]})
        text = band.findChild(QLabel, "newsText").text()
        assert ">Feature 1<" in text and "more" not in text
    finally:
        win._welcome.close()
