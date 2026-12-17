from blackbyrd3d import launcher
from blackbyrd3d.utils import file_assoc


def test_the_window_class_matches_the_desktop_entry(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "linux")
    monkeypatch.setattr(launcher.sys, "argv",
                        ["/opt/blackbyrd3d/__main__.py", "part.byrd"])
    argv = launcher._qt_argv()
    assert argv[1:] == ["part.byrd"]
    assert f"StartupWMClass={argv[0]}\n" in file_assoc.desktop_entry("x %F")


def test_other_systems_keep_their_arguments(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    assert launcher._qt_argv() is launcher.sys.argv
