"""Typing the new length in scale1d moves the band to where that length
ends on the reference axis, not where the cursor happens to be."""

import numpy as np
import pytest

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g


@pytest.fixture
def window():
    w = MainWindow()
    w.resize(1200, 800)
    yield w
    w._save_changes_first = lambda: True
    w.close()


def _at_the_new_length_prompt(w):
    box = w.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    w.processor.run("scale1d")
    w.processor.click_object(box.id)
    w.processor.finish_selection()
    w.processor.provide((0.0, 0.0, 0.0))
    w.processor.provide((10.0, 0.0, 0.0))
    return box


def _band_end(w):
    data = np.asarray(w.all_viewports()[0]._preview_data, float)
    return data.reshape(-1, 3)[-1]


def test_a_typed_length_moves_the_band(window):
    _at_the_new_length_prompt(window)
    window._mouse_world = (3.0, 7.0, 0.0)
    window.command_line.input.setText("25")
    window._live_preview("25")
    assert _band_end(window) == pytest.approx((25.0, 0.0, 0.0))


def test_clearing_the_text_gives_the_band_back_to_the_cursor(window):
    _at_the_new_length_prompt(window)
    window._mouse_world = (3.0, 7.0, 0.0)
    window.command_line.input.setText("25")
    window._live_preview("25")
    window.command_line.input.setText("")
    window._live_preview("")
    assert _band_end(window) == pytest.approx((3.0, 7.0, 0.0))


def test_the_typed_length_is_what_it_stretches_to(window):
    box = _at_the_new_length_prompt(window)
    window.processor.provide_text("25")
    (_lo, hi) = g.bbox(window.scene.get(box.id).shape)
    assert hi[0] == pytest.approx(25.0, abs=1e-6)


@pytest.mark.parametrize("command", ["scale", "scale1d", "scale2d"])
def test_a_typed_factor_after_the_base_point_has_a_preview(window, command):
    box = window.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    window.processor.run(command)
    window.processor.click_object(box.id)
    window.processor.finish_selection()
    window.processor.provide((0.0, 0.0, 0.0))
    window.processor.preview_shape("2")
    assert window.selection.live_preview
    window.processor.preview_shape("0")
    assert not window.selection.live_preview


@pytest.mark.parametrize("command", ["scale", "scale2d"])
def test_a_typed_number_after_the_reference_is_the_new_length(window,
                                                               command):
    box = window.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    window.processor.run(command)
    window.processor.click_object(box.id)
    window.processor.finish_selection()
    window.processor.provide((0.0, 0.0, 0.0))
    window.processor.provide((10.0, 0.0, 0.0))
    window.processor.provide_text("25")
    (_lo, hi) = g.bbox(window.scene.get(box.id).shape)
    assert hi[0] == pytest.approx(25.0, abs=1e-6)
    assert hi[1] == pytest.approx(25.0, abs=1e-6)
