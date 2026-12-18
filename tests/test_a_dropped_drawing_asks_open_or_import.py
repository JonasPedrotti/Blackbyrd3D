"""A drawing dropped on the window asks whether to open it, add its
objects to the drawing that is open or attach it, and is opened at once
when nothing is. A scan asks whether to import or attach it; other files
are imported as before."""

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


def _drop(window, monkeypatch, path, answer, offered=None):
    asked = []

    def ask(parent, p, choices=None, default=None):
        asked.append(p)
        if offered is not None:
            offered.append((choices, default))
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


def _scan_ply(path):
    import numpy as np
    from blackbyrd3d.core.pointcloud import PointCloudShape
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d import fileio
    scene = Scene()
    scene.add(PointCloudShape(np.random.default_rng(3).random((500, 3))))
    fileio.export_file(scene, str(path))
    return str(path)


def test_a_dropped_scan_asks_import_or_attach_even_with_nothing_open(
        window, monkeypatch, tmp_path):
    path = _scan_ply(tmp_path / "scan.ply")
    window.start_new("mm")
    offered = []

    assert _drop(window, monkeypatch, path, drop_prompt.ATTACH,
                 offered) == [path]

    assert offered == [((drop_prompt.IMPORT, drop_prompt.ATTACH),
                        drop_prompt.ATTACH)]
    (obj,) = window.scene.all()
    assert window.scene.block_defs[obj.block_id]["link"]["path"] == path


def test_a_dropped_scan_can_still_be_imported(window, monkeypatch, tmp_path):
    path = _scan_ply(tmp_path / "scan.ply")

    _drop(window, monkeypatch, path, drop_prompt.IMPORT)

    (obj,) = window.scene.all()
    assert obj.block_id is None


def test_a_drawing_can_be_attached_from_the_drop(window, monkeypatch,
                                                 tmp_path):
    path = _drawing_in_metres(window, tmp_path / "block.byrd")
    window.scene.add(g.make_box((5, 5, 5), 1, 1, 1))

    _drop(window, monkeypatch, path, drop_prompt.ATTACH)

    linked = [o for o in window.scene.all() if o.block_id]
    assert len(linked) == 1
    assert window.scene.block_defs[linked[0].block_id]["link"]


def test_the_prompt_for_a_scan_starts_on_attach(_qapp):
    prompt = drop_prompt.DropPrompt(
        None, "C:/somewhere/scan.e57",
        (drop_prompt.IMPORT, drop_prompt.ATTACH), drop_prompt.ATTACH)
    assert prompt.choice() == drop_prompt.ATTACH
