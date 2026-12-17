"""A drawing dropped on the window asks whether to open it or add its
objects to the drawing that is open, and is opened at once when nothing
is; other files are imported as before."""

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.fileio import native
from blackbyrd3d.ui import drop_prompt


@pytest.fixture
def window():
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    yield w
    w.mark_saved()
    w.close()


def _drawing_in_metres(window, path):
    window.scene.units = "m"
    window.scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    native.save_scene(window.scene, str(path))
    window.scene.clear()
    window.scene.units = "mm"
    window.mark_saved()
    return str(path)


def _drop(window, monkeypatch, path, answer):
    asked = []

    def ask(parent, p):
        asked.append(p)
        return answer
    monkeypatch.setattr(drop_prompt, "ask_drop", ask)
    window._pending_import_paths = [(path, None)]
    window._continue_dropped_imports()
    return asked


def test_open_makes_the_dropped_drawing_the_document(window, monkeypatch,
                                                      tmp_path):
    path = _drawing_in_metres(window, tmp_path / "block.byrd")
    window.scene.add(g.make_box((5, 5, 5), 1, 1, 1))
    window.mark_saved()

    assert _drop(window, monkeypatch, path, drop_prompt.OPEN) == [path]

    assert len(window.scene.all()) == 1
    assert window.scene.units == "m"
    assert window.ctx.current_path == path


def test_import_adds_the_objects_in_the_open_units(window, monkeypatch,
                                                   tmp_path):
    path = _drawing_in_metres(window, tmp_path / "block.byrd")
    window.scene.add(g.make_box((5, 5, 5), 1, 1, 1))

    _drop(window, monkeypatch, path, drop_prompt.IMPORT)

    assert len(window.scene.all()) == 2
    assert window.scene.units == "mm"


def test_with_nothing_open_it_opens_without_asking(window, monkeypatch,
                                                   tmp_path):
    path = _drawing_in_metres(window, tmp_path / "block.byrd")
    window.start_new("mm")

    assert _drop(window, monkeypatch, path, None) == []

    assert len(window.scene.all()) == 1
    assert window.ctx.current_path == path
    assert _drop(window, monkeypatch, path, None) == [path]


def test_an_emptied_drawing_still_asks(window, monkeypatch, tmp_path):
    path = _drawing_in_metres(window, tmp_path / "block.byrd")
    box = window.scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    window.scene.remove(box.id)

    assert _drop(window, monkeypatch, path, None) == [path]
    assert window.scene.all() == []


def test_cancel_leaves_the_drawing_alone(window, monkeypatch, tmp_path):
    path = _drawing_in_metres(window, tmp_path / "block.byrd")
    window.scene.add(g.make_box((5, 5, 5), 1, 1, 1))

    _drop(window, monkeypatch, path, None)

    assert len(window.scene.all()) == 1
    assert window._pending_import_paths == []


def test_a_file_that_is_no_drawing_is_imported_without_asking(
        window, monkeypatch, tmp_path):
    path = tmp_path / "part.stl"
    from blackbyrd3d import fileio
    box = g.make_box((0, 0, 0), 1, 1, 1)
    window.scene.add(box)
    fileio.export_file(window.scene, str(path))
    window.scene.clear()

    assert _drop(window, monkeypatch, str(path), drop_prompt.OPEN) == []
    assert len(window.scene.all()) == 1


def test_a_drop_still_waiting_dies_with_its_window(tmp_path):
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w._pending_import_paths = [(str(tmp_path / "gone.byrd"), None)]
    w.mark_saved()
    w.close()
    QApplication.processEvents()

    assert w._pending_import_paths == []


def test_the_prompt_starts_on_open(_qapp):
    prompt = drop_prompt.DropPrompt(None, "C:/somewhere/block.byrd")
    assert prompt.heading.text() == "block.byrd"
    assert prompt.choice() == drop_prompt.OPEN
