"""A file with many layers needs scrolling, and toggling a layer far down
the list must not throw the view back to the top: the list redraws on
every change, and the user's place in it has to survive the redraw."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.ui.layers_panel import LayersPanel


def test_hiding_a_layer_down_the_list_keeps_the_list_where_it_was():
    scene = Scene()
    made = [scene.layers.create(f"Layer {i:02d}") for i in range(60)]
    panel = LayersPanel(scene, History(scene))
    panel.resize(300, 200)
    panel.show()
    QApplication.processEvents()

    bar = panel.tree.verticalScrollBar()
    assert bar.maximum() > 0, "the list is too short to scroll"
    bar.setValue(bar.maximum())
    where = bar.value()

    scene.layers.set_visible(made[-1].id, False)
    scene.notify("layers")
    QApplication.processEvents()

    assert bar.value() == where, (bar.value(), where)


def test_a_click_on_a_visibility_box_down_the_list_keeps_the_list_where_it_was():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from blackbyrd3d.ui.layers_panel import _VISIBLE_COL

    scene = Scene()
    for i in range(60):
        scene.layers.create(f"Layer {i:02d}")
    panel = LayersPanel(scene, History(scene))
    panel.resize(300, 200)
    panel.show()
    QApplication.processEvents()

    tree = panel.tree
    bar = tree.verticalScrollBar()
    bar.setValue(bar.maximum())
    where = bar.value()
    item = tree.itemAt(10, tree.viewport().height() - 15)
    spot = tree.visualItemRect(item).center()
    spot.setX(tree.header().sectionViewportPosition(_VISIBLE_COL)
              + tree.columnWidth(_VISIBLE_COL) // 2)

    QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=spot)
    for _ in range(3):
        QApplication.processEvents()

    assert not all(la.visible for la in scene.layers.all()), "the click missed"
    assert bar.value() == where, (bar.value(), where)
