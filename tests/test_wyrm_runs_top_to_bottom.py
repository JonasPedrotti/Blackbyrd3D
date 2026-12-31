"""Wyrm: a graph runs left to right, or, chosen in the View menu, top to
bottom, with its inputs along the top and its outputs along the bottom."""

from __future__ import annotations

from itertools import combinations

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.wyrm import COMPONENTS, Graph
from blackbyrd3d.ui.wyrm.start import graph_preview


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    win = MainWindow()
    win.resize(1400, 900)
    win.show()
    yield win
    win.processor.cancel()
    win.mark_saved()
    win.close()
    QApplication.processEvents()


def _wired(win):
    editor = win.show_wyrm()
    curve = editor.add_component("curve", (0, 0))
    rotate = editor.add_component("rotate", (200, 0))
    editor.connect(curve.id, "Curve", rotate.id, "Geometry")
    QApplication.processEvents()
    return editor, curve, rotate


def _boxes(editor):
    return [QRectF(i.x(), i.y(), i.width, i.height)
            for i in editor.canvas.node_items.values()]


def test_horizontal_is_the_default_and_old_files_stay_so(win):
    editor, _curve, _rotate = _wired(win)
    assert not editor.graph.vertical
    assert "flow" not in editor.graph.to_dict()
    assert not Graph.from_dict({"nodes": []}).vertical


def test_the_view_menu_turns_the_graph(win):
    editor, curve, rotate = _wired(win)
    editor.flow_actions[True].trigger()
    QApplication.processEvents()
    items = editor.canvas.node_items
    item = items[rotate.id]
    assert all(p.y() == 0 for p in item.inputs)
    assert all(p.y() == item.height for p in item.outputs)
    xs = [p.x() for p in item.inputs]
    assert xs == sorted(xs) and 0 < xs[0] and xs[-1] < item.width
    assert rotate.y >= curve.y + items[curve.id].height
    [wire] = editor.canvas.wire_items
    path = wire.path()
    assert path.pointAtPercent(0) == items[curve.id].outputs[0].scenePos()
    assert abs(path.angleAtPercent(0) - 270) < 1      # it leaves downwards
    for port in item.inputs:
        assert item.port_at(QPointF(port.x(), 12)) is port


def test_it_is_saved_undone_and_kept_for_new_graphs(win):
    editor, _curve, _rotate = _wired(win)
    before = editor.graph.to_dict()
    editor.set_vertical(True)
    assert Graph.from_dict(editor.graph.to_dict()).vertical
    editor.undo()
    assert editor.graph.to_dict() == before
    editor.redo()
    assert editor.graph.vertical
    editor.new_graph()
    assert editor.graph.vertical


def test_turned_back_it_is_as_it_was(win):
    editor, _curve, _rotate = _wired(win)
    before = editor.graph.to_dict()
    editor.set_vertical(True)
    editor.set_vertical(False)
    assert editor.graph.to_dict() == before


def test_turning_the_example_overlaps_nothing(win):
    editor = win.show_wyrm()
    editor.open_path(str(_example_path()))
    editor.set_vertical(True)
    assert not any(a.intersects(b) for a, b in combinations(_boxes(editor), 2))
    editor._turned = None                # laid out anew, not put back
    editor.set_vertical(False)
    assert not any(a.intersects(b) for a, b in combinations(_boxes(editor), 2))


def _example_path():
    import blackbyrd3d.examples as examples
    from pathlib import Path
    return Path(examples.__file__).parent / "example_file.wyrm"


def test_every_component_is_drawn_vertical(win):
    editor = win.show_wyrm()
    editor.set_vertical(True)
    for k, key in enumerate(COMPONENTS):
        node = editor.graph.add_node(key, (k % 8) * 300, (k // 8) * 200)
        editor.canvas.add_item(node)
    editor.solve()
    for item in editor.canvas.node_items.values():
        for port in item.inputs:
            editor.set_flag(port, "graft")
        for port in item.outputs:
            editor.set_flag(port, "flatten")
    editor.canvas.fit_all()
    assert not editor.canvas.grab().isNull()
    assert not graph_preview(editor.graph.to_dict(), 210, 118).isNull()
