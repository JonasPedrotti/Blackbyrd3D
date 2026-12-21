"""The figures of a dimension read left to right for the one drawing it:
in Back, Left and Bottom and in a section looking that way they came out
mirrored."""

from __future__ import annotations

import json
import zipfile

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import clipping
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.dimension import DimensionShape
from blackbyrd3d.core.level import LevelShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native


@pytest.fixture(scope="module")
def _qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def win(_qapp):
    w = MainWindow()
    w.resize(1200, 800)
    w.scene.add(g.make_box((0, 0, 0), 10, 6, 4), name="House")
    yield w
    w.mark_saved()
    w.close()


def _run(win, name, *answers):
    before = set(win.scene.objects)
    win.processor.run(name)
    for a in answers:
        win.processor.provide_text(a)
    if win.processor.busy:
        win.processor.provide_text("")
    assert not win.processor.busy
    return next(o for o in win.scene.all() if o.id not in before)


def _reads(shape, vp):
    """Left to right or bottom to top, and not mirrored, on the screen."""
    _o, u, v, n = shape.frame()
    right, up = vp.camera.right_up()
    eye = np.subtract(vp.camera.position, vp.camera.target)
    along = np.array([u @ right, u @ up])
    return (np.dot(np.cross(u, v), eye) > 0
            and (along[0] > 1e-6 or abs(along[0]) <= 1e-6 < along[1]))


ENDS = {"front": ("0,0,0", "0,0,3", "-1,0,1"),
        "back": ("0,0,0", "0,0,3", "-1,0,1"),
        "left": ("0,0,0", "0,0,3", "0,-1,1"),
        "right": ("0,0,0", "0,0,3", "0,-1,1"),
        "top": ("0,0,0", "0,3,0", "-1,1,0"),
        "bottom": ("0,0,0", "0,3,0", "-1,1,0")}


@pytest.mark.parametrize("view", ENDS)
def test_in_every_straight_view(win, view):
    win.viewport.set_view(view)
    a, b, at = ENDS[view]
    assert _reads(_run(win, "dim", a, b, at).shape, win.viewport)
    # and one along the screen, its look taken from the last
    flat = {"front": ("0,0,0", "3,0,0", "1,0,-1"),
            "back": ("0,0,0", "3,0,0", "1,0,-1"),
            "left": ("0,0,0", "0,3,0", "0,1,-1"),
            "right": ("0,0,0", "0,3,0", "0,1,-1"),
            "top": ("0,0,0", "3,0,0", "1,-1,0"),
            "bottom": ("0,0,0", "3,0,0", "1,-1,0")}[view]
    assert _reads(_run(win, "dim", *flat).shape, win.viewport)
    win.viewport.set_view("front")
    assert _reads(_run(win, "dim", *ENDS["front"]).shape, win.viewport)


@pytest.mark.parametrize("side", ["20,3,0", "-20,3,0"])
def test_in_a_section_looking_either_way(win, side):
    win.viewport.set_view("top")
    section = _run(win, "sectionview", "5,-1,0", "5,7,0", side)
    vp = win.active_viewport
    assert vp.section == section.id
    dim = _run(win, "dim", "5,-1,0", "5,-1,3", "5,-1.5,1")
    angle = _run(win, "dimangle", "", "5,0,0", "5,3,0", "5,0,3", "5,1,1")
    level = _run(win, "level", "5,1,3", "")
    assert dim.in_section == angle.in_section == section.id
    assert _reads(dim.shape, vp) and _reads(angle.shape, vp)
    assert isinstance(level.shape, LevelShape)
    assert np.dot(level.shape.direction, vp.camera.right_up()[0]) > 0

    # the section turned round, its drawing still reads
    turned = g.rotate(section.shape, (5, 3, 0), (0, 0, 1), 180)
    win.scene.replace_shape(section.id, turned)
    normal = clipping.plane_of(win.scene.get(section.id))[1]
    for obj in (dim, angle):
        _o, u, v, _n = win.scene.get(obj.id).shape.frame()
        assert np.dot(np.cross(u, v), normal) > 0
        assert abs(u[2]) > 0.99 and u[2] > 0 or np.dot(
            u, np.cross((0, 0, 1), normal)) > 0


def _dim(**style):
    return DimensionShape((0, 0, 0), (0, 0, 3), (0, -1, 1),
                          normal=(-1, 0, 0), text_height=.2, **style)


def test_one_from_an_older_file_reads_as_it_did():
    assert _dim().frame()[3] == pytest.approx((1, 0, 0))
    assert b"from_normal" not in _dim().to_bytes()


def test_turning_it_changes_nothing_else():
    dim = _dim()
    behind = dim.read_from((-1, 0, 0))
    assert behind.frame()[3] == pytest.approx((-1, 0, 0))
    assert behind.label == dim.label and behind.p1 == dim.p1
    assert behind.read_from((-1, 0, 0)) is behind
    assert behind.read_from((0, 0, 1)) is behind          # edge on
    back = behind.read_from((1, 0, 0))
    assert np.allclose(back.frame(), dim.frame())
    assert b"from_normal" not in back.to_bytes()


def test_it_is_saved_and_asks_for_a_reader_that_knows_it(tmp_path):
    scene = Scene()
    scene.add(_dim().read_from((-1, 0, 0)))
    path = str(tmp_path / "d.byrd")
    native.save_scene(scene, path)
    with zipfile.ZipFile(path) as z:
        doc = json.loads(z.read("document.json"))
    assert (doc["version"], doc["requires"]) == (17, "0.22.0")
    other = Scene()
    native.load_scene(other, path)
    assert other.all()[0].shape.frame()[3] == pytest.approx((-1, 0, 0))
