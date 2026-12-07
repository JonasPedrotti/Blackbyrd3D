import pytest

from blackbyrd3d.core.wyrm.graph import Graph, Wire, WyrmError
from blackbyrd3d.ui.wyrm.keys import wiring_mode
from PySide6.QtCore import Qt


def _graph():
    g = Graph()
    g.add_node("panel", params={"text": "a"}, node_id="p1")
    g.add_node("panel", params={"text": "b"}, node_id="p2")
    g.add_node("panel", node_id="q1")
    g.add_node("panel", node_id="q2")
    g.add_node("panel", node_id="r")
    return g


def test_ctrl_shift_is_the_move_mode():
    mods = Qt.KeyboardModifier
    assert wiring_mode(mods.ControlModifier | mods.ShiftModifier) == "move"
    assert wiring_mode(mods.ShiftModifier) == "add"
    assert wiring_mode(mods.ControlModifier) == "remove"


def test_wires_into_an_input_move_together_keeping_their_order():
    g = _graph()
    g.connect("p1", "Out", "q1", "In")
    g.connect("p2", "Out", "q1", "In", add=True)
    g.connect("p1", "Out", "r", "In")
    moved = g.move_wires(g.wires_at("q1", "In", False), "q2", "In", False)
    assert moved == 2
    assert g.wires_at("q1", "In", False) == []
    assert g.wires_at("q2", "In", False) == [Wire("p1", "Out", "q2", "In"),
                                             Wire("p2", "Out", "q2", "In")]
    assert Wire("p1", "Out", "r", "In") in g.wires


def test_wires_out_of_an_output_move_together():
    g = _graph()
    g.connect("p1", "Out", "q1", "In")
    g.connect("p1", "Out", "q2", "In")
    g.move_wires(g.wires_at("p1", "Out", True), "p2", "Out", True)
    assert g.wires_at("p1", "Out", True) == []
    assert [w.target for w in g.wires_at("p2", "Out", True)] == ["q1", "q2"]


def test_a_move_that_would_loop_changes_nothing():
    g = _graph()
    g.connect("p1", "Out", "q1", "In")
    g.connect("q1", "Out", "r", "In")
    before = list(g.wires)
    with pytest.raises(WyrmError):
        g.move_wires(g.wires_at("p1", "Out", True), "r", "Out", True)
    assert g.wires == before
