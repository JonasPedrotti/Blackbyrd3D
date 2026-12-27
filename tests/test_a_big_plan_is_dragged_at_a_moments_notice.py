"""Dragging a plan of sixteen thousand curves took seconds a mouse move, and
letting go of it or of a copy as long again. What is worked out once for a
drag or for all the panes, and that none of it goes stale."""

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import soundness
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene, SceneObject
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui import structure_panel, theme
from blackbyrd3d.ui import viewport as vp_mod
from tests.test_alike_objects_share_a_draw_call import (
    _batches, _drawn_order, _items, _matrices, _sync, _view, gl)

__all__ = ["gl"]


def _carry(view, ids, by=(5.0, 0.0, 0.0)):
    matrix = np.eye(4)
    matrix[:3, 3] = by
    view.selection.live_preview = {i: matrix for i in ids}
    view.selection.live_from = set(ids)


def _pane_beside(view):
    other = vp_mod.Viewport(view.scene, view.selection)
    other.resize(800, 600)
    other._mesh_prog, other._line_prog = 11, 12
    other._thick_prog, other._point_prog = 13, 14
    other._max_line_width = 1.0
    other._sync_gpu()
    return other


# -- the outlines left where a drag began --

def test_a_carried_plan_leaves_its_outlines_without_gathering_them(
        gl, monkeypatch):
    view = _view(40)
    ids = [o.id for o in view.scene.all()]
    view.selection.set(ids)
    _carry(view, ids)
    view._preview = object()
    _drawn_order(gl, view)
    drawn = []
    monkeypatch.setattr(view, "_draw_edge_lines",
                        lambda gpu, _mvp, color, _w: drawn.append(color))
    monkeypatch.setattr(view, "_draw_lines",
                        lambda *a: pytest.fail("put together again"))
    view._draw_origin_ghost(_matrices(view)[0])
    assert drawn and set(drawn) == {theme.ORIGIN_GHOST_COLOR}
    assert view._origin_ghost is None


def test_a_matrix_is_judged_once_not_once_per_object(gl, monkeypatch):
    view = _view(40)
    ids = [o.id for o in view.scene.all()]
    _carry(view, ids)
    asked, real = [], np.allclose
    monkeypatch.setattr(vp_mod.np, "allclose",
                        lambda *a, **k: asked.append(1) or real(*a, **k))
    assert view._moved_from() == set(ids)
    assert _pane_beside(view)._moved_from() == set(ids)
    assert len(asked) == 1
    _carry(view, ids, (0.0, 0.0, 0.0))
    assert not view._moved_from()


# -- one pane works it out, the others take it --

def test_a_second_pane_asks_no_object_what_it_looks_like(gl, monkeypatch):
    view = _view(40)
    first = _items(view)
    other = _pane_beside(view)
    for name in ("_batch_look", "_spans"):
        monkeypatch.setattr(other, name, lambda *a, _n=name, **k:
                            pytest.fail(_n))
    second = _items(other)
    assert [b.key for b in _batches(second)] == [
        b.key for b in _batches(first)]
    assert not set(map(id, _batches(second))) & set(map(id, _batches(first)))
    for obj, gpu, _look in other._batch_plan_kept[2]:
        assert gpu is other._gpu[obj.id]


def test_a_second_pane_follows_a_move_a_colour_and_a_delete(gl):
    view = _view(40)
    other = _pane_beside(view)
    scene = view.scene

    def both():
        _sync(view)
        other._sync_gpu()
        one, two = _batches(_items(view)), _batches(_items(other))
        assert [b.key for b in one] == [b.key for b in two]
        assert [b.look for b in one] == [b.look for b in two]
        assert set(other._gpu) == {o.id for o in scene.all()}
        for obj in scene.all():
            assert other._gpu[obj.id].mesh_key == obj.mesh.uid
        return two

    was = both()[0].look
    scene.move([o.id for o in scene.all()], (0.0, 4.0, 0.0))
    both()
    for obj in scene.all():
        obj.color = (1.0, 0.0, 0.0)
    assert both()[0].look != was
    scene.remove(scene.all()[7].id)
    both()


def test_a_held_selection_is_dimmed_and_gold_again(gl):
    view = _view(9)
    view.selection.set([o.id for o in view.scene.all()])
    gold = _batches(_items(view))[0].look
    view.selection.set_held(True)
    dimmed = _batches(_items(view))[0].look
    assert dimmed != gold
    view.selection.set_held(False)
    assert _batches(_items(view))[0].look == gold


# -- the selection --

def test_the_selection_lets_go_of_what_is_gone():
    scene = Scene()
    ids = [scene.add(g.make_line((i, 0, 0), (i, 1, 0))).id for i in range(4)]
    sel = SelectionManager(scene)
    sel.set(ids)
    assert sel.ids == ids
    scene.remove(ids[1])
    scene.add(g.make_line((9, 0, 0), (9, 1, 0)))    # as many as before
    assert sel.ids == [ids[0], ids[2], ids[3]]
    sel.toggle(ids[0])
    assert sel.ids == [ids[2], ids[3]]
    sel.ids.clear()                                 # a list of the caller's
    assert sel.ids == [ids[2], ids[3]]
    scene.clear()
    assert sel.ids == []


# -- copies --

def test_a_copy_is_not_searched_for_faults_its_original_had(monkeypatch):
    scene = Scene()
    box = scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    before = soundness.shapes_of(scene)
    asked = []
    monkeypatch.setattr(soundness.geometry, "defect",
                        lambda s: asked.append(s) or "a fault")
    scene.copy([box], (5.0, 0.0, 0.0))
    assert soundness.unsound_change(scene, before) is None
    assert asked == []
    made = scene.add(g.make_line((0, 0, 0), (2, 0, 0)), name="New")
    assert soundness.unsound_change(scene, before) == (made.name, "a fault")


def test_an_added_object_is_whole_and_noticed():
    scene = Scene()
    epoch = SceneObject.structure_epoch
    obj = scene.add(g.make_line((0, 0, 0), (1, 0, 0)), color=(1, 0, 0))
    assert SceneObject.structure_epoch > epoch
    want = SceneObject(id=obj.id, name=obj.name, _shape=obj._shape,
                       kind=obj.kind, layer_id=obj.layer_id, color=(1, 0, 0))
    assert vars(obj) == {**vars(want), "_scene": scene}
    with pytest.raises(TypeError):
        scene.add(g.make_line((0, 0, 0), (1, 0, 0)), no_such_field=1)


# -- the Structure panel --

@pytest.fixture
def panel(monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(structure_panel, "LATER_FROM", 3)
    scene = Scene()
    for i in range(4):
        obj = scene.add(g.make_line((i, 0, 0), (i, 1, 0)), name=f"L{i}")
        scene.update(obj.id, group_id="G")
    out = structure_panel.StructurePanel(scene, History(scene),
                                         SelectionManager(scene))
    yield out
    out.deleteLater()


def _rows(panel):
    return [i.text(0) for i in panel._all_items()]


def test_a_big_tree_follows_a_moment_later(panel):
    panel.show()
    scene = panel.scene
    new = scene.add(g.make_line((8, 0, 0), (8, 1, 0)), name="New")
    panel.selection.set([new.id])
    assert "New" not in _rows(panel)
    panel.catch_up()
    assert "New" in _rows(panel)
    assert [i.text(0) for i in panel.tree.selectedItems()] == ["New"]


def test_a_tree_out_of_sight_waits_until_it_is_shown(panel):
    panel.scene.add(g.make_line((8, 0, 0), (8, 1, 0)), name="New")
    assert not panel._later.isActive()
    panel.show()
    assert panel._later.isActive()


def test_the_rows_show_what_each_object_is(panel):
    scene = panel.scene
    ids = [o.id for o in scene.all()]
    scene.update(ids[1], locked=True)
    scene.update(ids[2], visible=False)
    panel._follow_scene()
    rows = {i.text(0): i for i in panel._all_items()}
    from PySide6.QtCore import Qt
    on = Qt.CheckState.Checked
    states = [(rows[f"L{i}"].checkState(1) == on,
               rows[f"L{i}"].checkState(2) == on) for i in range(4)]
    assert states == [(True, False), (True, True), (False, False),
                      (True, False)]
    assert [panel.objects_of(rows[f"L{i}"])[0].id for i in range(4)] == ids
