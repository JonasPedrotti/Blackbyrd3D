"""A detail shows the model's pictures, an orthophoto under a site plan
above all, on the sheet and on paper, the right way round, and leaves out
the ones it hides."""

from __future__ import annotations

import pytest
from PIL import Image

from blackbyrd3d.core.layout import DetailView, Layout
from blackbyrd3d.core.picture import PictureShape
from blackbyrd3d.ui.camera import STANDARD_VIEWS

GREEN, RED, BLUE = (0, 200, 0), (220, 0, 0), (0, 0, 220)


def _photo(path):
    """Left quarter green, the rest red on top and blue below."""
    img = Image.new("RGB", (200, 100), BLUE)
    for x in range(200):
        for y in range(100):
            if x < 50:
                img.putpixel((x, y), GREEN)
            elif y < 50:
                img.putpixel((x, y), RED)
    img.save(path)
    with open(path, "rb") as handle:
        return handle.read()


@pytest.fixture
def window(_qapp, tmp_path):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.resize(1200, 800)
    path = str(tmp_path / "ortho.png")
    pic = w.scene.add(PictureShape({
        "path": path, "origin": [0.0, 0.0, 0.0], "u": [100.0, 0.0, 0.0],
        "v": [0.0, 50.0, 0.0], "alpha": 1.0,
        "image_data": _photo(path)}), name="ortho")
    az, el = STANDARD_VIEWS["top"]
    det = DetailView(x=50, y=50, w=100, h=50, azimuth=az, elevation=el,
                     target=[50.0, 25.0, 0.0], scale_denom=1.0,
                     display_mode="hidden")
    lay = Layout(name="Sheet")
    lay.details.append(det)
    w.scene.layouts.append(lay)
    yield w, lay, det, pic
    w.mark_saved()
    w.close()


def _sheet_colour(tmp_path, w, lay, mx, my):
    """The exported sheet's colour where the detail shows model (mx, my)."""
    from PySide6.QtGui import QImage

    from blackbyrd3d.fileio.pdf import export_layout_image
    out = str(tmp_path / "sheet.png")
    width, _h = export_layout_image(w, lay, out, dpi=100)
    img = QImage(out)
    k = width / lay.paper_w
    px, py = 50 + mx, 50 + my
    return img.pixelColor(int(px * k), int((lay.paper_h - py) * k)) \
        .getRgb()[:3]


def _near(rgb, want) -> bool:
    return all(abs(c - t) < 40 for c, t in zip(rgb, want))


def test_the_picture_lands_on_paper_the_right_way_round(window, tmp_path):
    w, lay, det, _pic = window
    assert _near(_sheet_colour(tmp_path, w, lay, 10, 40), GREEN)
    assert _near(_sheet_colour(tmp_path, w, lay, 70, 40), RED)
    assert _near(_sheet_colour(tmp_path, w, lay, 70, 10), BLUE)


def test_a_picture_the_detail_hides_is_left_off_paper(window, tmp_path):
    w, lay, det, pic = window
    det.hidden_objects = [pic.id]
    assert _near(_sheet_colour(tmp_path, w, lay, 70, 40), (255, 255, 255))


def test_the_picture_keeps_its_opacity_on_paper(window, tmp_path):
    w, lay, det, pic = window
    w.scene.replace_shape(pic.id, pic.shape.with_alpha(0.25))
    r, g, b = _sheet_colour(tmp_path, w, lay, 70, 10)
    assert b > 230 and 150 < r < 230


def test_a_shaded_detail_draws_the_picture_too(window):
    from PySide6.QtWidgets import QApplication
    w, lay, det, _pic = window
    if QApplication.instance().platformName() == "offscreen":
        pytest.skip("no real GL surface offscreen (CI runs offscreen)")
    vp = w.viewport
    w.show()
    vp.grabFramebuffer()
    if not (vp.isValid() and getattr(vp, "_mesh_prog", 0)):
        pytest.skip("no GL 3.3 to draw with here")
    det.display_mode = "shaded"
    img = vp.render_detail_image(det, 200, 100)
    assert img is not None
    assert _near(img.pixelColor(140, 20).getRgb()[:3], RED)
    assert _near(img.pixelColor(140, 80).getRgb()[:3], BLUE)
