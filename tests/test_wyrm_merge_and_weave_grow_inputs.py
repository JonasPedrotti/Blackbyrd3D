from blackbyrd3d.core.wyrm.graph import Graph


class _Scene:
    units = "mm"

    def get(self, _ref):
        return None


def _graph():
    g = Graph()
    g.add_node("panel", params={"text": "a\nb\nc"}, node_id="abc")
    g.add_node("panel", params={"text": "1\n2"}, node_id="nums")
    return g


def _inputs(g, nid):
    return [p.name for p in g.nodes[nid].component.inputs]


def test_merge_shows_one_free_input_after_the_last_taken():
    g = _graph()
    g.add_node("merge", node_id="m")
    g.solve(_Scene())
    assert _inputs(g, "m") == ["D1", "D2"]
    g.connect("abc", "Out", "m", "D1")
    g.connect("nums", "Out", "m", "D2")
    g.solve(_Scene())
    assert _inputs(g, "m") == ["D1", "D2", "D3"]
    g.connect("abc", "Out", "m", "D3")
    results = g.solve(_Scene())
    assert _inputs(g, "m") == ["D1", "D2", "D3", "D4"]
    assert results["m"].outputs["R"].items == [
        "a", "b", "c", "1", "2", "a", "b", "c"]
    g.wires = [w for w in g.wires if w.input != "D3"]
    g.solve(_Scene())
    assert _inputs(g, "m") == ["D1", "D2", "D3"]


def test_weave_takes_the_streams_in_turn_or_by_pattern():
    g = _graph()
    g.add_node("weave", node_id="w")
    g.connect("abc", "Out", "w", "0")
    g.connect("nums", "Out", "w", "1")
    results = g.solve(_Scene())
    assert _inputs(g, "w") == ["P", "0", "1", "2"]
    assert results["w"].outputs["W"].items == ["a", "1", "b", "2", "c"]
    g.add_node("panel", params={"text": "0\n1\n1"}, node_id="pattern")
    g.connect("pattern", "Out", "w", "P")
    results = g.solve(_Scene())
    assert results["w"].outputs["W"].items == ["a", "1", "2", "b", "c"]
