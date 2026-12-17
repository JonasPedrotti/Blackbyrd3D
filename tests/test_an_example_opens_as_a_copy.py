"""An example from the welcome screen opens as a copy to work on.

It is a file shipped with the program, in a folder that may not even be
writable, so Save has to ask where to put it, and it never takes a place
among your own recent documents.
"""

from __future__ import annotations

import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.examples import examples, wyrm_examples


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setenv("BYRD3D_NO_RPC", "1")
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    w = MainWindow()
    yield w
    w.mark_saved()
    w.close()


@pytest.mark.parametrize("path", [p for p, _t, _a in examples()])
def test_an_example_opens_unnamed_and_off_the_recent_list(window, path):
    window._open_path(path)
    assert window.scene.all()
    assert window.ctx.current_path is None
    assert path not in window.recent_files()



def test_a_drawing_opens_in_the_display_it_was_saved_in(window, tmp_path):
    from blackbyrd3d import fileio
    from blackbyrd3d.core import geometry
    window.scene.add(geometry.make_box((0, 0, 0), 10, 10, 10))
    window.viewport.set_display_mode("plastercolor")
    window.store_view_settings()
    path = str(tmp_path / "kept.byrd")
    fileio.export_file(window.scene, path)
    window.viewport.set_display_mode("wireframe")
    window._open_path(path)
    assert window.viewport.display_mode == "plastercolor"


def test_an_older_drawing_leaves_the_display_as_it_is(window):
    from blackbyrd3d.core.view_settings import from_json
    settings = from_json({"panes": {"perspective": {"look": {"grid": True}}}})
    window.viewport.set_display_mode("ghosted")
    window.viewport.apply_pane_settings(settings.panes["perspective"])
    assert window.viewport.display_mode == "ghosted"


def test_saving_from_the_window_keeps_a_preview(window, tmp_path,
                                                 monkeypatch):
    """Save from the menu, not only the save command, keeps the picture the
    welcome screen shows of the file."""
    from blackbyrd3d.commands import file as file_cmds
    from blackbyrd3d.core import geometry
    from blackbyrd3d.fileio.native import read_thumbnail
    monkeypatch.setattr(file_cmds, "_thumbnail", lambda ctx, only_ids=None: b"preview")
    window.scene.add(geometry.make_box((0, 0, 0), 10, 10, 10))
    path = str(tmp_path / "saved.byrd")
    window._export_showing_progress(path)
    assert read_thumbnail(path) == b"preview"


def _menu_action(window, text):
    return next(a for a in window._examples_menu.actions()
                if a.text() == text)


def test_the_help_menu_lists_every_example(window):
    shown = [a.text() for a in window._examples_menu.actions()
             if not a.isSeparator()]
    assert shown == [t for _p, t, _a in examples()] + [
        f"Wyrm: {t}" for _p, t, _a in wyrm_examples()]


def test_the_help_menu_opens_a_model_as_a_copy(window):
    _menu_action(window, "Flanged hub").trigger()
    assert window.scene.all()
    assert window.ctx.current_path is None


def test_the_help_menu_asks_before_it_replaces_unsaved_work(window,
                                                            monkeypatch):
    from blackbyrd3d.core import geometry
    from blackbyrd3d.ui import save_prompt
    box = window.scene.add(geometry.make_box((0, 0, 0), 10, 10, 10))
    monkeypatch.setattr(save_prompt, "ask_save_changes",
                        lambda *_a: save_prompt.CANCEL)
    _menu_action(window, "Flanged hub").trigger()
    assert window.scene.all() == [box]


def test_the_help_menu_opens_the_graph_and_leaves_the_model(window,
                                                            monkeypatch):
    from blackbyrd3d.core import geometry
    box = window.scene.add(geometry.make_box((0, 0, 0), 10, 10, 10))
    _menu_action(window, "Wyrm: Example file").trigger()
    assert window.wyrm.graph.nodes and window.wyrm.path is None
    assert window.scene.all() == [box]
    nodes = len(window.wyrm.graph.nodes)
    monkeypatch.setattr(window.wyrm, "save_changes_first", lambda: False)
    monkeypatch.setattr(window.wyrm, "open_path",
                        lambda _p: pytest.fail("opened over unsaved work"))
    _menu_action(window, "Wyrm: Example file").trigger()
    assert len(window.wyrm.graph.nodes) == nodes
