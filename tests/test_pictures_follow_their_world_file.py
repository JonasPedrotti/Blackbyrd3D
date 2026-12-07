"""An orthophoto with a world file lands at its map position, not by clicks."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from blackbyrd3d.fileio import worldfile
from blackbyrd3d.scripting import Document

# 0.5 m pixels, a little turned, as a drone orthophoto writes them
WORLD = (0.5, 0.01, 0.01, -0.5, 694000.25, 5187800.75)
W, H = 40, 20


@pytest.fixture
def ortho(tmp_path):
    path = tmp_path / "ortho.jpg"
    Image.new("RGB", (W, H), (90, 120, 60)).save(path)
    (tmp_path / "ortho.JGW").write_text("\n".join(map(str, WORLD)) + "\n")
    return str(path)


def _doc(units="m"):
    doc = Document()
    doc.scene.units = units
    return doc


def _corners():
    a, d, b, e, c, f = WORLD
    return [(a * col + b * row + c, d * col + e * row + f)
            for col, row in ((-0.5, H - 0.5), (W - 0.5, H - 0.5),
                             (W - 0.5, -0.5), (-0.5, -0.5))]


def _of(doc, kind):
    return [o for o in doc.objects() if o.kind == kind]


def test_the_world_file_beside_the_image_is_found_whatever_its_case(ortho):
    assert worldfile.find_world_file(ortho).endswith("ortho.JGW")


def test_the_picture_covers_the_pixels_outer_edges(ortho):
    doc = _doc()
    doc.run("pictureframe", [ortho, "Picture", "12.5"])
    (pic,) = _of(doc, "picture")
    plane = pic.shape.plane
    origin, u, v = (np.array(plane[k]) for k in ("origin", "u", "v"))
    expected = np.array(_corners())
    assert np.allclose(origin[:2], expected[0])
    assert np.allclose((origin + u)[:2], expected[1])
    assert np.allclose((origin + u + v)[:2], expected[2])
    assert np.allclose((origin + v)[:2], expected[3])
    assert origin[2] == pytest.approx(12.5)


def test_frame_draws_only_the_outline(ortho):
    doc = _doc()
    doc.run("pictureframe", [ortho, "Frame", "0"])
    assert not _of(doc, "picture")
    (frame,) = _of(doc, "curve")
    lo, hi = doc.bbox(frame.name)
    xs, ys = zip(*_corners())
    assert np.allclose([lo[0], lo[1], hi[0], hi[1]],
                       [min(xs), min(ys), max(xs), max(ys)])


def test_both_places_the_picture_and_its_frame(ortho):
    doc = _doc()
    doc.run("import", [ortho, "Both", "0"])
    assert len(_of(doc, "picture")) == 1
    assert len(_of(doc, "curve")) == 1


def test_map_metres_become_document_millimetres(ortho):
    doc = _doc("mm")
    doc.run("pictureframe", [ortho, "Picture", "0"])
    (pic,) = _of(doc, "picture")
    assert np.allclose(pic.shape.plane["origin"][:2],
                       np.array(_corners()[0]) * 1000)


def test_manual_still_places_by_two_corners(ortho):
    doc = _doc()
    doc.run("pictureframe", [ortho, "Manual", "0,0,0", "40,20,0"])
    (pic,) = _of(doc, "picture")
    assert np.allclose(pic.shape.plane["origin"], [0, 0, 0])


def test_an_image_without_world_file_asks_for_corners_as_before(tmp_path):
    path = tmp_path / "plain.png"
    Image.new("RGB", (W, H), (0, 0, 0)).save(path)
    doc = _doc()
    doc.run("pictureframe", [str(path), "0,0,0", "40,20,0"])
    assert len(_of(doc, "picture")) == 1


def test_a_broken_world_file_falls_back_to_corners(tmp_path):
    path = tmp_path / "broken.png"
    Image.new("RGB", (W, H), (0, 0, 0)).save(path)
    (tmp_path / "broken.pgw").write_text("not\na\nworld file\n")
    doc = _doc()
    doc.run("pictureframe", [str(path), "0,0,0", "40,20,0"])
    assert len(_of(doc, "picture")) == 1
