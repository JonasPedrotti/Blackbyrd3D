"""Text stands on its anchor at its top, middle or bottom, as well as
being set left, centred or right, in the model and on a sheet alike.

Before there was a choice the first baseline sat on the anchor, and text
saved then keeps standing so (vertical None)."""

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QToolButton

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.layout import TextNote
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.text import text_path
from blackbyrd3d.core.text_object import TextShape
from blackbyrd3d.fileio import rhino


def _box(text, vertical, height=10.0):
    rect = text_path(text, height, vertical=vertical).boundingRect()
    return rect.top(), rect.bottom()         # Y down from the anchor


def test_bottom_stands_the_last_baseline_on_the_anchor():
    top, bottom = _box("HEH", "bottom")
    assert bottom == pytest.approx(0.0, abs=0.05)
    assert top == pytest.approx(-10.0, abs=0.3)
    two_top, two_bottom = _box("HEH\nHEH", "bottom")
    assert two_bottom == pytest.approx(0.0, abs=0.05)
    assert two_top < top - 10.0, "the first line stands above the last"


def test_top_hangs_the_first_capitals_from_the_anchor():
    top, bottom = _box("HEH\nHEH", "top")
    assert top == pytest.approx(0.0, abs=0.3)
    assert bottom > 10.0


def test_middle_centres_the_block_on_the_anchor():
    top, bottom = _box("HEH", "middle")
    assert (top + bottom) / 2 == pytest.approx(0.0, abs=0.3)


def test_text_from_before_the_choice_keeps_its_first_baseline():
    top, bottom = _box("HEH\nHEH", None)
    assert top == pytest.approx(-10.0, abs=0.3)
    assert bottom > 10.0


def test_model_text_keeps_its_anchor_when_it_changes_how_it_stands():
    text = TextShape("HEH", 10.0, vertical="bottom", origin=(5., 5., 0.))
    hung = text.edited(vertical="top")
    assert hung.origin == text.origin
    (lo, hi) = g.bbox(hung)
    assert hi[1] == pytest.approx(5.0, abs=0.3)
    assert lo[1] == pytest.approx(-5.0, abs=0.3)


def test_how_text_stands_survives_its_encoding():
    for vertical in ("top", "middle", "bottom", None):
        text = TextShape("A\nB", 5.0, vertical=vertical)
        back = TextShape.from_bytes(text.to_bytes())
        assert back.vertical == vertical


def test_text_from_before_the_choice_is_written_as_it_was():
    """An older release reads typography by name and stops at one it does
    not know."""
    import json
    data = TextShape("A", 5.0).to_bytes()
    assert b'"vertical"' not in data
    assert json.loads(data[9:9 + int.from_bytes(data[5:9], "little")])


def test_a_drawing_with_standing_text_asks_for_a_release_that_reads_it(
        tmp_path):
    from blackbyrd3d.fileio import native
    for vertical, version in ((None, 4), ("top", 11)):
        scene = Scene()
        scene.add(TextShape("A", 5.0, vertical=vertical), name="Text")
        path = str(tmp_path / f"{vertical}.byrd")
        native.save_scene(scene, path)
        assert native.read_meta(path)["version"] == version


def test_a_note_stands_on_its_anchor_as_it_says():
    from blackbyrd3d.core.layout import annotation_bounds
    low = TextNote(x=0, y=0, text="HEH", height=5.0, font_family="sans",
                   vertical="bottom")
    hung = TextNote(x=0, y=0, text="HEH", height=5.0, font_family="sans",
                    vertical="top")
    assert annotation_bounds("note", low)[1] == pytest.approx(0.0, abs=0.1)
    assert annotation_bounds("note", hung)[3] == pytest.approx(0.0, abs=0.2)


@pytest.fixture
def window():
    from blackbyrd3d.app import MainWindow
    result = MainWindow()
    result.resize(1200, 850)
    result.show()
    QApplication.processEvents()
    yield result
    result.processor.cancel()
    result.viewport.end_inline_text()
    result.hide()


def test_properties_sets_how_selected_text_stands(window):
    obj = window.scene.add(TextShape("HEH", 5.0, vertical="bottom"),
                           name="Text")
    window.selection.set([obj.id])
    QApplication.processEvents()
    button = window.properties.findChild(QToolButton, "text_vertical_top")
    assert button is not None and button.isEnabled()
    assert window.properties.findChild(
        QToolButton, "text_vertical_bottom").isChecked()
    button.click()
    QApplication.processEvents()
    assert window.scene.get(obj.id).shape.vertical == "top"
    window.history.undo()
    assert window.scene.get(obj.id).shape.vertical == "bottom"


def test_the_alignment_buttons_have_icons_of_their_own():
    from blackbyrd3d.ui.text_editor import TextAlignment
    buttons = TextAlignment().findChildren(QToolButton)
    assert {b.objectName() for b in buttons} == {
        f"text_{kind}_{v}" for kind, values in (
            ("align", ("left", "center", "right")),
            ("vertical", ("top", "middle", "bottom"))) for v in values}
    images = {bytes(b.icon().pixmap(22, 22).toImage().constBits())
              for b in buttons}
    assert len(images) == 6, "each button is drawn differently"


def test_a_rhino_text_standing_on_its_bottom_stands_above_its_anchor(
        monkeypatch):
    """Petersbergkirche's levels: 0.12 m, Bottom in Rhino's Properties."""
    from pathlib import Path

    import rhino3dm as r3

    from blackbyrd3d import fileio
    data = Path(__file__).parent / "data" / "rhino_model_text_v7.3dm"
    model = r3.File3dm.Read(str(data))
    index, geo = next((i, o.Geometry) for i, o in enumerate(model.Objects)
                      if isinstance(o.Geometry, r3.Text))
    own = {"text_height": 0.12, "font_family": "Arial", "bold": False,
           "italic": False, "mask": False, "vertical": "bottom"}
    monkeypatch.setattr(rhino, "text_overrides", lambda path: {index: own})
    scene = Scene()
    fileio.import_file(scene, str(data))
    text = next(o.shape for o in scene.all() if isinstance(o.shape, TextShape))
    assert text.vertical == "bottom"
    frame = text.frame
    local = (np.linalg.inv(frame)
             @ np.c_[text.frame_box(), np.ones(4)].T).T
    assert local[:, 1].min() == pytest.approx(0.0, abs=5.0)   # mm
    assert local[:, 1].max() == pytest.approx(120.0, abs=10.0)
    origin = np.array([geo.Plane.Origin.X, geo.Plane.Origin.Y]) * 1000
    assert np.asarray(text.origin)[:2] == pytest.approx(origin, abs=0.01)


def test_rhinos_ways_of_justifying_text_map_onto_ours():
    blob = bytearray(400)
    at = len(blob) - 166
    blob[at:at + 2] = b""
    seen = []
    for value in range(7):
        blob[at + 72] = value
        seen.append(rhino.style_justification(bytes(blob))["vertical"])
    assert seen == ["top", "middle", None, "middle", "middle", "bottom",
                    "bottom"]
    seen = []
    for value in range(4):
        blob[at + 76] = value
        seen.append(rhino.style_justification(bytes(blob))["alignment"])
    assert seen == ["left", "center", "right", "left"]
    blob[at + 76] = 9
    assert rhino.style_justification(bytes(blob)) == {}, "not trusted"
    blob[at + 76] = 0
    blob[at] = 0
    assert rhino.style_justification(bytes(blob)) == {}

