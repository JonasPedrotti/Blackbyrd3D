"""Check for updates on startup works on Windows once it is ticked.

Ticking the installer's task did nothing when an earlier install had cleared
it, the app had no switch of its own to turn it back on, and a release found
on launch was announced in a timed status message that the next status
refresh wiped before anyone read it.
"""
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMainWindow, QPushButton, QWidget

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import viewport as vp_mod
from blackbyrd3d.ui.settings_dialog import SettingsDialog
from blackbyrd3d.utils.config import Config

ISS = (Path(__file__).resolve().parent.parent
       / "packaging" / "windows" / "installer.iss")


class _Window(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        scene = Scene()
        self.viewport = vp_mod.Viewport(scene, SelectionManager(scene),
                                        config=cfg)
        self.osnap_bar = type("_Bar", (), {"refresh": lambda self: None})()
        self.manual_checks = 0

    def apply_user_shortcuts(self):
        pass

    def apply_user_aliases(self):
        pass

    def _check_updates_manual(self):
        self.manual_checks += 1


@pytest.fixture
def dlg(tmp_path):
    cfg = Config(path=str(tmp_path / "settings.json"))
    win = _Window(cfg)
    return SettingsDialog(win), cfg, win


def test_settings_show_the_switch_as_stored(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"check_updates": false}')
    cfg = Config(path=str(path))
    d = SettingsDialog(_Window(cfg))
    assert d.cb_check_updates.isChecked() is False


def test_ticking_the_switch_turns_the_check_back_on(dlg, tmp_path):
    d, cfg, _ = dlg
    d.cb_check_updates.setChecked(False)
    assert Config(path=cfg.path).get("check_updates") is False
    d.cb_check_updates.setChecked(True)
    assert Config(path=cfg.path).get("check_updates") is True


def test_check_now_runs_the_manual_check(dlg):
    d, _, win = dlg
    btn = next(b for b in d.findChildren(QPushButton)
               if b.text() == "Check Now")
    btn.click()
    assert win.manual_checks == 1


class _Main(QMainWindow):
    _on_update_available = MainWindow._on_update_available
    _download_update = MainWindow._download_update
    _open_update_page = MainWindow._open_update_page
    _on_update_none = MainWindow._on_update_none
    UPDATE_NOTE_MS = MainWindow.UPDATE_NOTE_MS


def _buttons(box):
    return {b.text(): b for b in box.findChildren(QPushButton)
            if b.text() != "✕"}


def test_a_found_release_pops_up_with_download_and_cancel(monkeypatch):
    from PySide6.QtGui import QDesktopServices
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        staticmethod(lambda url: opened.append(url.toString())))
    win = _Main()
    win._on_update_available({"version": "9.9.9", "url": "https://notes",
                              "download": "https://setup.exe"})
    box = win._update_box
    assert box.isVisible()
    assert box.heading.text() == "Blackbyrd3D 9.9.9 is available"
    assert set(_buttons(box)) == {"Download now", "Cancel"}
    _buttons(box)["Cancel"].click()
    assert opened == [] and not box.isVisible()
    win._on_update_available({"version": "9.9.10", "url": "https://notes",
                              "download": "https://setup.exe"})
    assert win._update_box is box and "9.9.10" in box.heading.text()
    assert box.isVisible()
    _buttons(box)["Download now"].click()
    assert opened == ["https://setup.exe"]


def _welcome_window(tmp_path):
    win = _Main()
    win.cfg = Config(path=str(tmp_path / "settings.json"))
    win.recent_files = lambda: []
    return win


def test_on_the_welcome_screen_the_release_is_a_band(monkeypatch, tmp_path):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QFrame, QLabel

    from blackbyrd3d import __version__
    from blackbyrd3d.ui.welcome import WelcomeScreen
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        staticmethod(lambda url: opened.append(url.toString())))
    win = _welcome_window(tmp_path)
    win._welcome = WelcomeScreen(win)
    win._welcome.show()
    try:
        before = win._welcome.height()
        rel = {"version": "9.9.9", "url": "https://notes",
               "download": "https://setup.exe"}
        win._on_update_available(rel)
        assert getattr(win, "_update_box", None) is None
        band = win._welcome.findChild(QFrame, "update")
        assert "Blackbyrd3D 9.9.9 is available" in \
            band.findChild(QLabel, "newsText").text()
        assert __version__ in band.findChild(QLabel, "newsText").text()
        assert win._welcome.height() > before
        win._on_update_available(rel)
        assert len(win._welcome.findChildren(QFrame, "update")) == 1
        assert "Download" in band.link.text()
        band.link.linkActivated.emit("#")
        assert opened == ["https://setup.exe"]
        assert not win._welcome.isVisible()
    finally:
        win._welcome.close()


def test_without_the_welcome_screen_it_stays_a_popup(tmp_path):
    from blackbyrd3d.ui.welcome import WelcomeScreen
    win = _welcome_window(tmp_path)
    win._welcome = WelcomeScreen(win)
    win._welcome.close()
    win._on_update_available({"version": "9.9.9", "url": "", "download": ""})
    assert win._update_box.isVisible()
    win._update_box.close()


def test_installer_applies_a_ticked_task_to_an_existing_file():
    iss = ISS.read_text()
    assert "'\"check_updates\": true'" in iss
    assert "'\"check_updates\": false'" in iss
    assert "SaveStringToFile(CfgPath, Json" in iss


def test_a_check_that_finds_nothing_says_so():
    """A ticked check that found nothing newer looked exactly like one that
    never ran, so it read as the installer's choice being ignored."""
    from blackbyrd3d import __version__
    win = _Main()
    win._on_update_none(True)
    assert win._update_note.text() == f"Blackbyrd3D {__version__} is up to date"
    assert not win._update_note.isHidden()
    win._on_update_none(False)
    assert "Could not reach GitHub" in win._update_note.text()


def test_the_launch_check_reports_back_either_way(monkeypatch):
    """start_update_check emits one of its two signals, never neither."""
    import threading

    from blackbyrd3d.utils import updates
    got = []

    class _Fake:
        cfg = Config(path="nonexistent-settings.json")
        updateAvailable = type("S", (), {"emit": lambda self, r: got.append(("new", r))})()
        updateUpToDate = type("S", (), {"emit": lambda self, ok: got.append(("none", ok))})()

    class _Now(threading.Thread):
        def start(self):
            self.run()
    monkeypatch.setattr(threading, "Thread", _Now)
    monkeypatch.delenv("BYRD3D_NO_UPDATE_CHECK", raising=False)
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(QApplication, "platformName", staticmethod(lambda: "windows"))

    monkeypatch.setattr(updates, "_fetch", lambda: '{"tag_name": "v0.0.1"}')
    MainWindow.start_update_check(_Fake())
    assert got == [("none", True)]

    got.clear()

    def offline():
        raise OSError("offline")
    monkeypatch.setattr(updates, "_fetch", offline)
    MainWindow.start_update_check(_Fake())
    assert got == [("none", False)]
