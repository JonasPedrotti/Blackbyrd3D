"""Wyrm: the wires into an input can be drawn faint or hidden, chosen from
the input's menu once a wire runs into it."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.wyrm import Graph


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    win = MainWindow()
    win.resize(1400, 900)
    yield win
    win.processor.cancel()
    win.mark_saved()
    win.close()
    QApplication.processEvents()


def _wired(win):
    win.show()
    editor = win.show_wyrm()
    QApplication.processEvents()
    curve = editor.add_component("curve", (0, 0))
    rotate = editor.add_component("rotate", (200, 0))
    editor.connect(curve.id, "Curve", rotate.id, "Geometry")
    QApplication.processEvents()
    return editor, curve, rotate


def _display_menu(editor, port):
    menu = editor.port_menu(port)
    found = [a.menu() for a in menu.actions() if a.text() == "Wire Display"]
    return found[0] if found else None


def _choose(editor, port, name):
    [action] = [a for a in _display_menu(editor, port).actions()
                if a.text() == name]
    action.trigger()
    QApplication.processEvents()


def test_the_menu_is_offered_only_on_a_wired_input(win):
    editor, curve, rotate = _wired(win)
    items = editor.canvas.node_items
    wired = items[rotate.id].port("Geometry", False)
    assert [a.text() for a in _display_menu(editor, wired).actions()] == [
        "Normal", "Faint", "Hidden"]
    assert _display_menu(editor, items[curve.id].port("Curve", True)) is None
    free = next(p for p in rotate.component.inputs if p.name != "Geometry")
    assert _display_menu(editor,
                         items[rotate.id].port(free.name, False)) is None


def test_faint_and_hidden_are_kept_with_the_input_and_saved(win):
    editor, _curve, rotate = _wired(win)
    port = editor.canvas.node_items[rotate.id].port("Geometry", False)
    _choose(editor, port, "Faint")
    [wire] = editor.canvas.wire_items
    assert wire.display == "faint"
    assert [a.isChecked() for a in _display_menu(editor, port).actions()] == [
        False, True, False]
    _choose(editor, port, "Hidden")
    kept = Graph.from_dict(editor.graph.to_dict())
    assert kept.nodes[rotate.id].wire_display("Geometry") == "hidden"
    _choose(editor, port, "Normal")
    assert "wire_display" not in rotate.params
    assert editor.canvas.wire_items[0].display is None


def test_a_hidden_wire_shows_while_an_end_is_chosen(win):
    editor, curve, rotate = _wired(win)
    port = editor.canvas.node_items[rotate.id].port("Geometry", False)
    _choose(editor, port, "Hidden")
    [wire] = editor.canvas.wire_items
    assert not wire.isVisible()
    editor.canvas.node_items[curve.id].setSelected(True)
    assert wire.isVisible()
    editor.canvas.scene().clearSelection()
    assert not wire.isVisible()


def test_choosing_a_display_is_undone_with_ctrl_z(win):
    editor, _curve, rotate = _wired(win)
    port = editor.canvas.node_items[rotate.id].port("Geometry", False)
    _choose(editor, port, "Faint")
    editor.undo()
    QApplication.processEvents()
    assert editor.graph.nodes[rotate.id].wire_display("Geometry") is None
    assert editor.canvas.wire_items[0].display is None


def test_a_wired_port_is_filled_white(win):
    editor, curve, rotate = _wired(win)
    items = editor.canvas.node_items
    into = items[rotate.id].port("Geometry", False)
    out = items[curve.id].port("Curve", True)
    assert into.is_wired() and out.is_wired()
    _choose(editor, into, "Hidden")
    assert into.is_wired() and out.is_wired()
    free = next(p for p in rotate.component.inputs if p.name != "Geometry")
    assert not items[rotate.id].port(free.name, False).is_wired()
    editor.disconnect(editor.graph.wires[0])
    assert not into.is_wired() and not out.is_wired()


def test_choosing_a_hidden_wire_and_deleting_it_does_not_crash(win):
    editor, curve, rotate = _wired(win)
    port = editor.canvas.node_items[rotate.id].port("Geometry", False)
    _choose(editor, port, "Hidden")
    editor.canvas.node_items[rotate.id].setSelected(True)
    [wire] = editor.canvas.wire_items
    wire.setSelected(True)
    QApplication.processEvents()
    editor.remove_selected()
    QApplication.processEvents()
    assert editor.graph.wires == []
