"""The Structure panel draws the drawing's blocks and groups as a tree.

A placed block is a group whose own pieces belong to one definition and
a sub-assembly is a group inside it, so an assembly read from a STEP file
shows here as the CAD program's tree. A row selects what it stands for,
a selection made in a pane lights up its rows, and the eye and the
padlock hide and lock every object under a row.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from blackbyrd3d.commands.base import resolve
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import GROUP_SEP, Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.structure_panel import StructurePanel


def _assembly():
    """A base block holding two placed screws, and a curve beside it."""
    scene = Scene()
    scene.block_defs["base"] = {"name": "Base", "shapes": []}
    scene.block_defs["screw"] = {"name": "Screw", "shapes": []}

    def add(name, group=None, block=None):
        obj = scene.add(g.make_box((0, 0, 0), 1, 1, 1), name=name)
        return scene.update(obj.id, group_id=group, block_id=block)

    objs = {
        "plate": add("Plate", "A", "base"),
        "screw1": add("Shank 1", "A" + GROUP_SEP + "S1", "screw"),
        "screw2": add("Shank 2", "A" + GROUP_SEP + "S2", "screw"),
        "curve": add("Curve"),
    }
    selection = SelectionManager(scene)
    panel = StructurePanel(scene, History(scene), selection)
    panel.resize(300, 400)
    panel.show()
    QApplication.processEvents()
    return scene, selection, panel, objs


def _tree(panel) -> list:
    panel._all_items()              # rows of folded groups are made on demand

    def walk(item):
        return (item.text(0), [walk(item.child(i))
                               for i in range(item.childCount())])
    return [walk(panel.tree.topLevelItem(i))
            for i in range(panel.tree.topLevelItemCount())]


def _row(panel, text):
    return next(item for item in panel._all_items() if item.text(0) == text)


def test_assemblies_nest_and_copies_are_numbered():
    _scene, _selection, panel, _objs = _assembly()
    assert _tree(panel) == [
        ("Base", [("Plate", []),
                  ("Screw #1", [("Shank 1", [])]),
                  ("Screw #2", [("Shank 2", [])])]),
        ("Curve", []),
    ]


def test_a_row_selects_all_it_holds():
    _scene, selection, panel, objs = _assembly()
    _row(panel, "Base").setSelected(True)
    assert set(selection.ids) == {objs["plate"].id, objs["screw1"].id,
                                  objs["screw2"].id}


def test_a_pick_in_a_pane_lights_up_its_row():
    _scene, selection, panel, objs = _assembly()
    selection.set([objs["screw2"].id])
    picked = [item.text(0) for item in panel.tree.selectedItems()]
    assert picked == ["Screw #2"]
    assert _row(panel, "Base").isExpanded()


def test_a_pick_lights_up_a_row_added_since_the_last_one():
    scene, selection, panel, objs = _assembly()
    selection.set([objs["curve"].id])
    extra = scene.add(g.make_box((5, 0, 0), 1, 1, 1), name="Extra")
    QApplication.processEvents()
    selection.set([extra.id])
    assert [item.text(0) for item in panel.tree.selectedItems()] == ["Extra"]


def test_the_eye_hides_everything_under_a_row():
    scene, _selection, panel, objs = _assembly()
    _row(panel, "Screw #1").setCheckState(1, Qt.CheckState.Unchecked)
    QApplication.processEvents()
    assert not scene.get(objs["screw1"].id).visible
    assert scene.get(objs["screw2"].id).visible
    base = _row(panel, "Base")
    # part of the assembly hidden: the eye says so, and a click shows all
    assert base.checkState(1) == Qt.CheckState.Unchecked
    base.setCheckState(1, Qt.CheckState.Checked)
    QApplication.processEvents()
    assert all(o.visible for o in scene.all())


def test_the_padlock_locks_and_undo_unlocks():
    scene, _selection, panel, objs = _assembly()
    history = panel.history
    _row(panel, "Base").setCheckState(2, Qt.CheckState.Checked)
    QApplication.processEvents()
    assert scene.get(objs["plate"].id).locked
    assert not scene.get(objs["curve"].id).locked
    history.undo()
    assert not scene.get(objs["plate"].id).locked


def test_the_filter_keeps_a_match_and_the_rows_above_it():
    _scene, _selection, panel, _objs = _assembly()
    panel.search.setText("shank 2")
    shown = [item.text(0) for item in panel._all_items(fill=False)
             if not item.isHidden()]
    assert sorted(shown) == ["Base", "Screw #2", "Shank 2"]


def test_select_all_copies_of_a_block():
    _scene, selection, panel, objs = _assembly()
    panel.select_instances("screw")
    assert set(selection.ids) == {objs["screw1"].id, objs["screw2"].id}


def test_a_part_is_renamed_in_place():
    scene, _selection, panel, objs = _assembly()
    row = _row(panel, "Plate")
    row.setText(0, "Base plate")
    QApplication.processEvents()
    assert scene.get(objs["plate"].id).name == "Base plate"


def test_structure_and_blockmanager_open_the_panel():
    assert resolve("structure").name == "structure"
    assert resolve("blockmanager").name == "structure"
    assert resolve("blocklist").name == "blocklist"


def test_a_block_row_lets_properties_change_layer_and_colour_of_all():
    from blackbyrd3d.ui.properties import PropertiesPanel
    scene, selection, panel, objs = _assembly()
    other = scene.layers.create("Other")
    props = PropertiesPanel(scene, selection, panel.history)
    _row(panel, "Screw #1").setSelected(True)
    _row(panel, "Screw #2").setSelected(True)
    assert props.layer_combo.isEnabled()
    props.layer_combo.setCurrentIndex(props.layer_combo.findData(other.id))
    props._set_color((1.0, 0.0, 0.0))
    for key in ("screw1", "screw2"):
        assert scene.get(objs[key].id).layer_id == other.id
        assert scene.get(objs[key].id).color == (1.0, 0.0, 0.0)
    assert scene.get(objs["plate"].id).layer_id != other.id
    props._reset_color()
    assert scene.get(objs["screw1"].id).color is None


def test_rename_from_the_row_menu_opens_the_name():
    _scene, _selection, panel, _objs = _assembly()
    row = _row(panel, "Plate")
    panel.edit_name(row)
    assert panel.tree.isPersistentEditorOpen(row, 0) or \
        panel.tree.state() == panel.tree.State.EditingState
    group = _row(panel, "Base")
    assert not group.flags() & Qt.ItemFlag.ItemIsEditable


def test_a_dropped_object_joins_the_group_and_undo_takes_it_back():
    scene, _selection, panel, objs = _assembly()
    panel.move_rows([_row(panel, "Curve")], _row(panel, "Screw #1"))
    curve = scene.get(objs["curve"].id)
    assert curve.group_id == "A" + GROUP_SEP + "S1"
    assert ("Screw #1", [("Shank 1", []), ("Curve", [])]) in _tree(panel)[0][1]
    panel.history.undo()
    assert scene.get(objs["curve"].id).group_id is None
    assert _tree(panel)[-1] == ("Curve", [])


def test_a_part_dragged_out_of_a_block_is_its_own_object():
    scene, _selection, panel, objs = _assembly()
    panel.move_rows([_row(panel, "Plate")], None)
    plate = scene.get(objs["plate"].id)
    assert plate.group_id is None and plate.block_id is None
    # the base's own part gone, what is left is a group of screws
    assert [row[0] for row in _tree(panel)] == ["Group", "Curve", "Plate"]


def test_a_block_moves_with_all_it_holds():
    scene, _selection, panel, objs = _assembly()
    panel.move_rows([_row(panel, "Screw #2")], None,
                    before=_row(panel, "Base"))
    assert scene.get(objs["screw2"].id).group_id == "S2"
    assert scene.get(objs["screw2"].id).block_id == "screw"
    assert [row[0] for row in _tree(panel)] == ["Screw #1", "Base", "Curve"]


def test_the_arrows_change_the_order():
    _scene, _selection, panel, _objs = _assembly()
    _row(panel, "Curve").setSelected(True)
    panel.move_step(-1)
    assert [row[0] for row in _tree(panel)] == ["Curve", "Base"]
    _row(panel, "Base").setSelected(True)
    panel.move_step(-1)
    assert [row[0] for row in _tree(panel)] == ["Curve", "Base"]


def test_a_block_is_renamed_in_the_tree_for_every_copy():
    scene, _selection, panel, _objs = _assembly()
    row = _row(panel, "Screw #2")
    panel.edit_name(row)
    assert row.text(0) == "Screw"
    row.setText(0, "Bolt")
    QApplication.processEvents()
    assert scene.block_defs["screw"]["name"] == "Bolt"
    assert _row(panel, "Bolt #1") and _row(panel, "Bolt #2")
    panel.history.undo()
    assert scene.block_defs["screw"]["name"] == "Screw"


def test_a_block_takes_no_name_another_block_has():
    scene, _selection, _panel, _objs = _assembly()
    assert not scene.rename_block("screw", "Base")
    assert scene.block_defs["screw"]["name"] == "Screw"


def test_properties_renames_the_picked_block():
    from blackbyrd3d.ui.properties import PropertiesPanel
    scene, selection, panel, _objs = _assembly()
    props = PropertiesPanel(scene, selection, panel.history)
    _row(panel, "Base").setSelected(True)
    assert props.name_edit.isEnabled()
    assert props.name_edit.text() == "Base"
    props.name_edit.setText("Frame")
    props._rename()
    assert scene.block_defs["base"]["name"] == "Frame"


def test_a_rename_still_shows_in_the_tree():
    scene, _selection, panel, objs = _assembly()
    scene.update(objs["curve"].id, name="Rail")
    QApplication.processEvents()
    assert _row(panel, "Rail")


def test_undoing_a_rename_brings_the_old_name_back():
    scene, _selection, panel, objs = _assembly()
    history = panel.history
    history.checkpoint("rename")
    scene.update(objs["curve"].id, name="Rail")
    QApplication.processEvents()
    history.undo()
    QApplication.processEvents()
    assert _row(panel, "Curve")


def test_a_moved_shape_does_not_walk_the_whole_tree(monkeypatch):
    scene, _selection, panel, objs = _assembly()
    walks = []
    real = panel._structure_signature
    monkeypatch.setattr(panel, "_structure_signature",
                        lambda: walks.append(1) or real())
    obj = scene.get(objs["curve"].id)
    scene.replace_shape(obj.id, g.make_box((5, 0, 0), 1, 1, 1))
    QApplication.processEvents()
    assert walks == []


def _made(panel):
    return {item.text(0) for item in panel._all_items(fill=False)}


def test_a_folded_group_makes_its_rows_when_they_are_wanted():
    scene, selection, panel, objs = _assembly()
    assert _made(panel) == {"Base", "Curve"}
    selection.set([o.id for o in list(objs.values())[:3]])
    assert _made(panel) == {"Base", "Curve"}, "Picked whole it stays folded"
    base = panel.tree.topLevelItem(0)
    base.setExpanded(True)
    assert _made(panel) == {"Base", "Curve", "Plate", "Screw #1", "Screw #2"}
    base.setExpanded(False)
    panel.rebuild()
    assert _made(panel) == {"Base", "Curve"}
    selection.set([objs["screw2"].id])
    assert "Shank 2" not in _made(panel) and "Screw #2" in _made(panel)
    assert panel.tree.topLevelItem(0).isExpanded()


def test_the_filter_finds_what_a_folded_group_holds():
    _scene, _selection, panel, _objs = _assembly()
    panel.search.setText("shank 2")
    shown = {item.text(0) for item in panel._all_items(fill=False)
             if not item.isHidden()}
    assert shown == {"Base", "Screw #2", "Shank 2"}
    panel.search.setText("")
    assert not any(item.isHidden() for item in panel._all_items())
