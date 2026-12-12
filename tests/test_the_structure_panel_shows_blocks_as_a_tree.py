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
        ("Base", [("Screw #1", [("Shank 1", [])]),
                  ("Screw #2", [("Shank 2", [])]),
                  ("Plate", [])]),
        ("Loose objects", [("Curve", [])]),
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
    shown = [item.text(0) for item in panel._all_items()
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
