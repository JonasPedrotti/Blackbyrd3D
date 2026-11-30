"""The first launch after an update shows what changed, from the changelog.

Once per version: a remembered version says what was last seen, and every
release section newer than it is shown. A first install has nothing to
catch up on. Settings written by a release from before this existed mean
an update, and that user sees the new release's points.

The launch stays one window: on the welcome screen the points are a band
of keywords with a link to the whole card, and the card shows by itself
only when the welcome screen does not.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from blackbyrd3d import __version__, whats_new
from blackbyrd3d.utils.config import Config

ROOT = Path(__file__).resolve().parents[1]

CHANGELOG = """# Changelog

## Unreleased

- **Not out yet.** Nobody has this.

## 0.7.0

- **Meshtobrep rebuilds real geometry.** A closed mesh becomes a solid,
  and holes come back as `cylinders`.
- **Gumball switch.** A button beside Ortho.

## 0.6.0

- **Faster saving.** Seconds instead of a minute.

## 0.5.0

- **Older.** Long ago.
"""

SECTIONS = whats_new.parse(CHANGELOG)


def test_the_changelog_is_read_by_version_with_bullets_joined():
    assert [v for v, _ in SECTIONS] == ["0.7.0", "0.6.0", "0.5.0"]
    first = SECTIONS[0][1][0]
    assert first == ("**Meshtobrep rebuilds real geometry.** A closed mesh "
                     "becomes a solid, and holes come back as `cylinders`.")
    assert len(SECTIONS[0][1]) == 2


def test_everything_since_the_last_version_seen():
    notes = whats_new.notes_since(SECTIONS, "0.5.0", "0.7.0")
    assert [v for v, _ in notes] == ["0.7.0", "0.6.0"]


def test_nothing_past_the_running_version():
    notes = whats_new.notes_since(SECTIONS, "0.5.0", "0.6.0")
    assert [v for v, _ in notes] == ["0.6.0"]


def _cfg(tmp_path, existed):
    path = tmp_path / "settings.json"
    if existed:
        path.write_text('{"show_welcome": false}', encoding="utf-8")
    return Config(str(path))


def test_a_first_install_shows_nothing_but_remembers_the_version(tmp_path):
    cfg = _cfg(tmp_path, existed=False)
    assert whats_new.due(cfg, "0.7.0", SECTIONS) == []
    assert cfg.get("last_seen_version") == "0.7.0"


def test_an_update_from_before_this_existed_shows_this_release(tmp_path):
    cfg = _cfg(tmp_path, existed=True)
    notes = whats_new.due(cfg, "0.7.0", SECTIONS)
    assert [v for v, _ in notes] == ["0.7.0"]


def test_it_shows_once(tmp_path):
    cfg = _cfg(tmp_path, existed=True)
    cfg.set("last_seen_version", "0.5.0")
    assert [v for v, _ in whats_new.due(cfg, "0.7.0", SECTIONS)] == \
        ["0.7.0", "0.6.0"]
    assert whats_new.due(cfg, "0.7.0", SECTIONS) == []
    assert Config(cfg.path).get("last_seen_version") == "0.7.0"


def test_going_back_to_an_older_version_shows_nothing(tmp_path):
    cfg = _cfg(tmp_path, existed=True)
    cfg.set("last_seen_version", "0.7.0")
    assert whats_new.due(cfg, "0.6.0", SECTIONS) == []


def test_the_real_changelog_has_this_versions_points():
    assert whats_new.changelog_path() is not None
    notes = whats_new.notes_since(whats_new.read_sections(), None,
                                  __version__)
    assert notes and notes[0][0] == __version__ and notes[0][1]


def test_every_build_carries_the_changelog():
    for spec in ("packaging/windows/byrd3d.spec",
                 "packaging/macos/byrd3d.spec"):
        assert '"CHANGELOG.md"' in (ROOT / spec).read_text(encoding="utf-8")
    appimage = (ROOT / "packaging/appimage/build-appimage.sh").read_text(
        encoding="utf-8")
    assert 'cp "$ROOT/CHANGELOG.md" "$ROOT/blackbyrd3d/CHANGELOG.md"' \
        in appimage
    assert '"CHANGELOG.md"' in (ROOT / "pyproject.toml").read_text(
        encoding="utf-8")


@pytest.fixture
def window():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    try:
        yield w
    finally:
        w.mark_saved()
        w.close()


def test_the_card_shows_the_points_in_the_house_style(window):
    from blackbyrd3d.ui.card_dialog import CardDialog
    from blackbyrd3d.ui.whats_new import WhatsNewDialog
    box = WhatsNewDialog(window, whats_new.notes_since(SECTIONS, "0.5.0",
                                                      "0.7.0"), "0.7.0")
    try:
        assert isinstance(box, CardDialog)
        assert box.heading.text() == "What's new in Blackbyrd3D 0.7.0"
        text = box.body.text()
        assert "<b" in text and "Meshtobrep rebuilds real geometry." in text
        assert "<code>cylinders</code>" in text
        assert "0.6.0" in text and "Faster saving." in text
        assert "Not out yet" not in text
    finally:
        box.close()


def test_help_opens_it_again(window):
    actions = [a.text() for a in window.menuBar().actions()[-1].menu()
               .actions()]
    assert "What's New" in actions
    window.show_whats_new()
    box = window._whats_new
    try:
        assert box.isVisible()
        assert __version__ in box.heading.text()
    finally:
        box.close()


def test_nothing_is_due_without_a_screen(window, tmp_path):
    window.cfg = _cfg(tmp_path, existed=True)
    assert window.whats_new_due() == []
    assert window.cfg.get("last_seen_version") is None


def test_the_keywords_are_the_bold_lead():
    assert whats_new.keywords(SECTIONS[0][1][0]) ==         "Meshtobrep rebuilds real geometry"
    assert whats_new.keywords("Plain words. More after.") == "Plain words"


def _welcome(window, news):
    from blackbyrd3d.ui.welcome import WelcomeScreen
    return WelcomeScreen(window, news=news)


def test_an_update_rides_on_the_welcome_screen_as_a_band(window):
    from PySide6.QtWidgets import QFrame, QLabel
    news = whats_new.notes_since(SECTIONS, "0.6.0", "0.7.0")
    screen = _welcome(window, news)
    try:
        band = screen.findChild(QFrame, "news")
        assert band is not None
        text = band.findChild(QLabel, "newsText").text()
        assert "New in 0.7.0" in text
        assert "Meshtobrep rebuilds real geometry" in text
        assert "Gumball switch" in text
        assert "A closed mesh" not in text
        link = [lab for lab in band.findChildren(QLabel)
                if "All changes" in lab.text()][0]
        link.linkActivated.emit("#")
        assert window._whats_new.isVisible()
        assert "0.7.0" in window._whats_new.heading.text()
    finally:
        window._whats_new.close()
        screen.close()


def test_no_band_on_an_ordinary_launch(window):
    from PySide6.QtWidgets import QFrame
    screen = _welcome(window, [])
    try:
        assert screen.findChild(QFrame, "news") is None
    finally:
        screen.close()


def test_the_welcome_footer_links_to_whats_new(window):
    from PySide6.QtWidgets import QLabel
    screen = _welcome(window, [])
    try:
        link = [lab for lab in screen.findChildren(QLabel)
                if "What's new" in lab.text()][0]
        link.linkActivated.emit("#")
        assert window._whats_new.isVisible()
    finally:
        window._whats_new.close()
        screen.close()
