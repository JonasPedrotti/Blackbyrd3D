"""Save As opened in the program's own working folder. It starts where the
open file is: the saved .byrd itself, or a .3dm's folder with its name as a
.byrd."""

import os

import pytest

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry


@pytest.fixture
def win(monkeypatch):
    from blackbyrd3d import app as app_mod
    w = app_mod.MainWindow()
    asked = []

    def pick(**kw):
        asked.append(kw)
        return ""                                   # the user cancels
    monkeypatch.setattr(w, "_pick_file", pick)
    w.asked = asked
    yield w
    w.close()


def _model(tmp_path, ext):
    from blackbyrd3d.core.scene import Scene
    scene = Scene()
    scene.add(geometry.make_point((1.0, 2.0, 3.0)), name="p")
    folder = tmp_path / "Kunde"
    folder.mkdir()
    path = str(folder / f"Deponie{ext}")
    fileio.export_file(scene, path)
    return path


def _start(win):
    win._file_save(force_dialog=True)
    kw = win.asked[-1]
    return os.path.normcase(kw["directory"]), kw["name"]


def test_a_saved_file_starts_in_its_folder_with_its_name(win, tmp_path):
    path = _model(tmp_path, ".byrd")
    win._open_path(path)
    assert _start(win) == (os.path.normcase(os.path.dirname(path)),
                           "Deponie.byrd")


def test_an_opened_rhino_file_offers_its_folder_and_a_byrd_name(win, tmp_path):
    path = _model(tmp_path, ".3dm")
    win._open_path(path)
    assert win.ctx.current_path is None
    assert _start(win) == (os.path.normcase(os.path.dirname(path)),
                           "Deponie.byrd")


def test_a_new_model_forgets_the_folder(win, tmp_path):
    win._open_path(_model(tmp_path, ".3dm"))
    win.start_new()
    assert _start(win) == ("", "untitled.byrd")
