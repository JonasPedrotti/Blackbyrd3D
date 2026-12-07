"""A selected picture shows its image and opacity in Properties.

The image can be swapped in its frame, a preview for the full orthophoto
say, and how much shows through set from 0 to 100 %, each one undo step.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from blackbyrd3d.core.picture import PictureShape


@pytest.fixture
def panel():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from blackbyrd3d.core.history import History
    from blackbyrd3d.core.scene import Scene
    from blackbyrd3d.core.selection import SelectionManager
    from blackbyrd3d.ui.properties import PropertiesPanel
    scene = Scene()
    scene.units = "m"
    selection = SelectionManager(scene)
    history = History(scene)
    p = PropertiesPanel(scene, selection, history)
    try:
        yield p, scene, selection, history
    finally:
        p._measure_timer.stop()
        p.deleteLater()
        QApplication.processEvents()


def _image(path, size):
    Image.new("RGB", size, (120, 90, 60)).save(path)
    return str(path)


def _picture(scene, path, origin=(0, 0, 5), u=(40, 0, 0), v=(0, 20, 0)):
    with open(path, "rb") as handle:
        data = handle.read()
    return scene.add(PictureShape({
        "path": path, "origin": list(origin), "u": list(u), "v": list(v),
        "alpha": 1.0, "image_data": data}), name=path.rsplit("\\", 1)[-1]
        .rsplit("/", 1)[-1])


def test_the_rows_show_for_a_picture_only(panel, tmp_path):
    from blackbyrd3d.core import geometry as g
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    assert p.form.isRowVisible(p.picture_image)
    assert p.picture_image.text() == "Change image"
    assert p.picture_image.toolTip() == "Shows a.png"
    assert p.picture_opacity.value() == 100
    box = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    sel.set([box.id])
    assert not p.form.isRowVisible(p.picture_opacity)


def test_opacity_is_set_in_percent_and_undone_in_one_step(panel, tmp_path):
    p, scene, sel, history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    p.picture_opacity.setValue(60)
    p.picture_opacity.setValue(35)
    assert scene.get(pic.id).shape.plane["alpha"] == pytest.approx(0.35)
    history.undo()
    assert scene.get(pic.id).shape.plane["alpha"] == pytest.approx(1.0)


def test_opacity_reaches_every_selected_picture(panel, tmp_path):
    p, scene, sel, _history = panel
    a = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    b = _picture(scene, _image(tmp_path / "b.png", (40, 20)))
    sel.set([a.id, b.id])
    assert p.picture_image.toolTip() == "Shows 2 images"
    p.picture_opacity.setValue(50)
    assert {scene.get(i).shape.plane["alpha"] for i in (a.id, b.id)} == {0.5}


def test_a_new_image_keeps_the_frame_and_takes_its_proportions(
        panel, tmp_path):
    p, scene, sel, history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    new = _image(tmp_path / "b.png", (40, 40))
    assert p.replace_picture_image(new)
    plane = scene.get(pic.id).shape.plane
    assert plane["path"] == new
    assert np.allclose(plane["origin"], (0, 0, 5))
    assert np.allclose(plane["u"], (40, 0, 0))
    assert np.allclose(plane["v"], (0, 40, 0))
    assert scene.get(pic.id).name == "b.png"
    assert plane["image_data"] == open(new, "rb").read()
    history.undo()
    assert scene.get(pic.id).shape.plane["path"].endswith("a.png")


def test_a_new_image_with_a_world_file_goes_to_its_map_position(
        panel, tmp_path):
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    new = _image(tmp_path / "full.jpg", (80, 40))
    (tmp_path / "full.jgw").write_text("0.25\n0\n0\n-0.25\n100.125\n209.875\n")
    p.replace_picture_image(new)
    plane = scene.get(pic.id).shape.plane
    assert np.allclose(plane["origin"], (100, 200, 5))
    assert np.allclose(plane["u"], (20, 0, 0))
    assert np.allclose(plane["v"], (0, 10, 0))


def test_the_button_offers_another_image(panel, tmp_path, monkeypatch):
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    asked = []
    monkeypatch.setattr(p, "_choose_picture_image", lambda: asked.append(1))
    p.picture_image.clicked.disconnect()
    p.picture_image.clicked.connect(p._choose_picture_image)
    p.picture_image.click()
    assert asked == [1]


def test_an_unreadable_image_changes_nothing(panel, tmp_path):
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    assert not p.replace_picture_image(str(bad))
    assert scene.get(pic.id).shape.plane["path"].endswith("a.png")


def test_a_long_file_name_is_shortened_rather_than_widening_the_panel(
        panel, tmp_path):
    p, scene, sel, _history = panel
    short = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([short.id])
    narrow = p.minimumSizeHint().width()
    name = "deponie-mittewald-251126-orthophoto-2p5cm4p21cm-preview" * 2
    pic = _picture(scene, _image(tmp_path / f"{name}.png", (40, 20)))
    sel.set([pic.id])
    p.resize(300, 600)
    p.show()
    from PySide6.QtWidgets import QApplication
    QApplication.processEvents()
    assert p.minimumSizeHint().width() <= narrow
    assert p.picture_image.text() == "Change image"
    assert p.picture_image.toolTip() == f"Shows {name}.png"
    assert p.object_head.title.toolTip() == f"{name}.png"
    assert p.name_edit.cursorPosition() == 0


def test_dragging_the_opacity_moves_in_fives(panel, tmp_path):
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    slider = p.picture_opacity.slider
    slider.setSliderDown(True)
    for dragged, kept in ((22, 20), (23, 25), (78, 80), (8, 10), (14, 15),
                          (12, 10), (99, 100)):
        slider.setValue(dragged)
        assert p.picture_opacity.value() == kept
        assert slider.value() == kept
        assert scene.get(pic.id).shape.plane["alpha"] == \
            pytest.approx(kept / 100)
    slider.setSliderDown(False)


def test_an_arrow_key_or_a_typed_number_is_not_caught(panel, tmp_path):
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    p.picture_opacity.slider.setValue(51)
    assert p.picture_opacity.value() == 51
    p.picture_opacity.box.setValue(23)
    assert p.picture_opacity.slider.value() == 23
    assert scene.get(pic.id).shape.plane["alpha"] == pytest.approx(0.23)


def test_info_tells_the_image_s_pixels(panel, tmp_path):
    p, scene, sel, _history = panel
    pic = _picture(scene, _image(tmp_path / "a.png", (40, 20)))
    sel.set([pic.id])
    assert p.measure_label.text() == "40 × 20 px"
    p.replace_picture_image(_image(tmp_path / "b.png", (64, 48)))
    assert p.measure_label.text() == "64 × 48 px"
