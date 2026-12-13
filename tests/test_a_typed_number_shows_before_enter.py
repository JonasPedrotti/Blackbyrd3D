"""A number typed at a point prompt shows where it lands before Enter.

Once the program knows what the number means, the band and the ghost go
there: along a Tab lock for a line or polyline, and for a rectangle or box
as the first side, with the cursor still setting the width.
"""

import numpy as np
import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from tests.conftest import shown


@pytest.fixture
def win():
    w = MainWindow()
    w.resize(1000, 700)
    yield w
    w._save_changes_first = lambda: True
    w.close()


def _type(w, text):
    w.command_line.input.setText(text)
    w._live_preview(text)


def _band_end(w):
    data = np.asarray(w.viewport._preview_data, float)
    return data.reshape(-1, 3)[-1]


def _lock(w, base, direction):
    vp = w.viewport
    vp.snap_base = base
    vp.dir_lock = (base, direction)
    vp._lock_owner = base


@pytest.mark.parametrize("command", ["line", "polyline"])
def test_a_length_along_a_tab_lock_moves_the_band(win, command):
    win.run_command(command)
    win.processor.provide_text("0,0,0")
    win._mouse_world = (3.0, 7.0, 0.0)
    _lock(win, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    _type(win, "25")
    assert _band_end(win) == pytest.approx((0.0, 25.0, 0.0), abs=1e-6)


def test_clearing_the_number_gives_the_band_back_to_the_cursor(win):
    win.run_command("line")
    win.processor.provide_text("0,0,0")
    win._mouse_world = (3.0, 7.0, 0.0)
    _lock(win, (0.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    _type(win, "25")
    _type(win, "")
    assert _band_end(win) == pytest.approx((3.0, 7.0, 0.0), abs=1e-6)


def _aim_at(w, cursor):
    ctx = w.processor.ctx
    ctx.cursor_point = lambda: cursor
    d = np.asarray(cursor, float)
    ctx.aim_direction = lambda: ((0.0, 0.0, 0.0), tuple(d / np.linalg.norm(d)))


@pytest.mark.parametrize("command", ["rectangle", "box"])
def test_a_typed_side_shows_the_frame_without_tab(win, command):
    win.run_command(command)
    win.processor.provide_text("0,0,0")
    _aim_at(win, (-30.0, 12.0, 0.0))
    ghost = win.processor.preview_shape("40")
    assert ghost is not None
    lo, hi = g.bbox(ghost)
    assert lo[0] == pytest.approx(-40.0, abs=1e-6)
    assert hi[0] == pytest.approx(0.0, abs=1e-6)
    assert hi[1] == pytest.approx(12.0, abs=1e-6)


@pytest.mark.parametrize("command", ["rectangle", "box"])
def test_a_typed_side_from_the_center_shows_the_frame(win, command):
    win.run_command(command)
    win.processor.provide_text("Center")
    win.processor.provide_text("0,0,0")
    _aim_at(win, (5.0, 8.0, 0.0))
    ghost = win.processor.preview_shape("40")
    assert ghost is not None
    lo, hi = g.bbox(ghost)
    assert (lo[0], hi[0]) == pytest.approx((-20.0, 20.0), abs=1e-6)
    assert (lo[1], hi[1]) == pytest.approx((-8.0, 8.0), abs=1e-6)


def test_the_rectangle_readout_follows_the_typed_side(win):
    win.run_command("rectangle")
    win.processor.provide_text("0,0,0")
    _aim_at(win, (30.0, 12.0, 0.0))
    win._mouse_world = (30.0, 12.0, 0.0)
    _type(win, "40")
    assert "40" in win.viewport._draw_readout.text()


def _turned_box(w, command, *points):
    box = w.scene.add(g.make_box((0, 0, 0), 10, 4, 2))
    w.processor.run(command)
    w.processor.click_object(box.id)
    w.processor.finish_selection()
    for p in points:
        w.processor.provide(p)
    return box


@pytest.mark.parametrize("command, points", [
    ("rotate", [(0.0, 0.0, 0.0)]),
    ("rotate3d", [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)]),
])
def test_a_typed_angle_shows_the_turn_before_a_reference(win, command,
                                                         points):
    _turned_box(win, command, *points)
    ghost = shown(win.processor, win.processor.preview_shape("90"))
    assert ghost is not None
    lo, hi = g.bbox(ghost)
    assert (lo[0], hi[0]) == pytest.approx((-4.0, 0.0), abs=1e-6)
    assert (lo[1], hi[1]) == pytest.approx((0.0, 10.0), abs=1e-6)


@pytest.mark.parametrize("command, points", [
    ("rotate", [(0.0, 0.0, 0.0)]),
    ("rotate3d", [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)]),
])
def test_the_cursor_alone_turns_nothing_at_the_first_prompt(win, command,
                                                            points):
    _turned_box(win, command, *points)
    assert win.processor.preview_for((5.0, 5.0, 0.0)) is None


@pytest.mark.parametrize("command, option", [
    ("rectangle", "3Point"), ("plane", "3Points"), ("plane3pt", None)])
@pytest.mark.parametrize("cursor_y, side", [(9.0, 1.0), (-30.0, -1.0)])
def test_a_typed_width_stands_square_off_the_edge(win, command, option,
                                                  cursor_y, side):
    """Wherever the cursor is, the width is the number typed; the cursor
    only picks the side of the edge it goes to."""
    win.run_command(command)
    if option:
        win.processor.provide_text(option)
    win.processor.provide_text("0,0,0")
    win.processor.provide_text("40,0,0")
    win.processor.ctx.cursor_point = lambda: (70.0, cursor_y, 0.0)
    win._mouse_world = (70.0, cursor_y, 0.0)
    _type(win, "14")
    assert _band_end(win) == pytest.approx((40.0, 14.0 * side, 0.0),
                                           abs=1e-6)
    lo, hi = g.bbox(win.processor.preview_shape("14"))
    assert (lo[0], hi[0]) == pytest.approx((0.0, 40.0), abs=1e-6)
    assert hi[1] - lo[1] == pytest.approx(14.0, abs=1e-6)


def test_the_typed_width_is_what_the_plane_gets(win):
    win.run_command("plane3pt")
    win.processor.provide_text("0,0,0")
    win.processor.provide_text("40,0,0")
    win.processor.ctx.cursor_point = lambda: (10.0, 5.0, 0.0)
    win.processor.provide_text("14")
    (obj,) = win.scene.all()
    lo, hi = g.bbox(obj.shape)
    assert (hi[0] - lo[0], hi[1] - lo[1]) == pytest.approx((40.0, 14.0),
                                                           abs=1e-6)
