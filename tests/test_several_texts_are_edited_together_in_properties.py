"""With several texts picked, Properties edits their size, alignment and the
rest for all of them at once, and only the field that was touched."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDoubleSpinBox,
                               QPlainTextEdit, QToolButton)

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core.layout import Layout, TextNote
from blackbyrd3d.core.text import TextShape
from blackbyrd3d.ui.text_editor import TextAlignment


@pytest.fixture
def window():
    result = MainWindow()
    result.resize(1200, 850)
    result.show()
    QApplication.processEvents()
    yield result
    result.processor.cancel()
    result.hide()


def _visible(window, cls, name):
    control = window.properties.findChild(cls, name)
    assert control is not None
    return control.isEnabled() and not control.isHidden()


def _two_labels(window):
    a = window.scene.add(TextShape(text="A", height=4., alignment="left",
                                   origin=(0., 0., 0.)))
    b = window.scene.add(TextShape(text="B", height=6., alignment="right",
                                   origin=(0., 20., 0.)))
    window.selection.set([a.id, b.id])
    QApplication.processEvents()
    return a.id, b.id


def test_mixed_sizes_say_so_and_one_size_goes_to_both(window):
    a, b = _two_labels(window)
    height = window.properties.findChild(QDoubleSpinBox, "text_height")
    assert _visible(window, QDoubleSpinBox, "text_height")
    assert _visible(window, TextAlignment, "text_alignment")
    assert not _visible(window, QPlainTextEdit, "text_content")
    assert height.text() == "Mixed"

    height.setValue(10.)
    QApplication.processEvents()
    assert window.scene.get(a).shape.height == pytest.approx(10.)
    assert window.scene.get(b).shape.height == pytest.approx(10.)
    # the size alone: each keeps its own alignment
    assert window.scene.get(a).shape.alignment == "left"
    assert window.scene.get(b).shape.alignment == "right"

    window.history.undo()
    assert window.scene.get(a).shape.height == pytest.approx(4.)
    assert window.scene.get(b).shape.height == pytest.approx(6.)


def test_one_alignment_goes_to_both_and_keeps_their_sizes(window):
    a, b = _two_labels(window)
    window.properties.findChild(QToolButton, "text_align_center").click()
    QApplication.processEvents()
    assert window.scene.get(a).shape.alignment == "center"
    assert window.scene.get(b).shape.alignment == "center"
    assert window.scene.get(a).shape.height == pytest.approx(4.)
    assert window.scene.get(b).shape.height == pytest.approx(6.)


def test_text_beside_other_geometry_shows_no_text_rows(window):
    from blackbyrd3d.core import geometry as g
    a = window.scene.add(TextShape(text="A", height=4., origin=(0., 0., 0.)))
    line = window.scene.add(g.make_line((0, 0, 0), (10, 0, 0)))
    window.selection.set([a.id, line.id])
    QApplication.processEvents()
    assert not _visible(window, QDoubleSpinBox, "text_height")


def test_several_notes_on_a_sheet_take_one_background(window):
    layout = Layout(name="Notes sheet")
    window.scene.layouts.append(layout)
    window.switch_space(layout.id)
    notes = [TextNote(x=10., y=10. * i, text=f"Note {i}", height=3.)
             for i in (1, 2)]
    notes[0].background = True
    layout.notes.extend(notes)
    window.scene.notify("layouts")
    window.viewport.layout_view.selected = [("note", n) for n in notes]
    window.viewport.layoutSelectionChanged.emit()
    QApplication.processEvents()

    box = window.properties.findChild(QCheckBox, "text_background")
    assert box.checkState() == Qt.CheckState.PartiallyChecked
    box.click()
    QApplication.processEvents()
    assert all(n.background for n in notes)
