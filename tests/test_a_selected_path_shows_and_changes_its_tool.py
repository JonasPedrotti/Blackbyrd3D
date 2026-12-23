"""A path is one to pick out and to set: SelPath takes every path,
Properties calls a picked one a Path with its tool angles to change, and
its tools are there to draw while it is picked."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QDoubleSpinBox

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core import toolpath


def _path(scene):
    scene.add(g.make_box((0, 0, 0), 40, 40, 5))
    line = scene.add(g.make_line((5, 20, 5), (35, 20, 5)),
                     user_text={toolpath.KEY: toolpath.VALUE})
    scene.add(g.make_line((0, 0, 30), (10, 0, 30)))
    return line


def test_selseam_takes_every_seam_and_nothing_else(env):
    scene, sel, _, _, proc = env
    line = _path(scene)
    proc.run("selpath")
    assert sel.ids == [line.id]


def test_a_seam_has_heads_to_draw():
    scene_line = g.make_line((5, 20, 5), (35, 20, 5))
    along = toolpath.ways(scene_line, [g.make_box((0, 0, 0), 40, 40, 5)])
    segs = toolpath.tool_segments(along, 10, 0, toolpath.TOOL_LENGTH)
    assert len(segs) and len(segs) % 2 == 0


@pytest.fixture
def window():
    w = MainWindow()
    yield w
    w.mark_saved()
    w.close()


def test_properties_calls_it_a_seam_and_sets_its_angles(window):
    w = window
    line = _path(w.scene)
    w.selection.set([line.id])
    w.properties.refresh()
    lead = w.properties.findChild(QDoubleSpinBox, "lead_angle")
    tilt = w.properties.findChild(QDoubleSpinBox, "tilt_angle")
    assert lead.value() == toolpath.LEAD and tilt.value() == toolpath.TILT
    lead.setValue(-7.5)
    tilt.setValue(4.0)
    assert toolpath.angles(w.scene.get(line.id)) == (-7.5, 4.0)
    assert w.properties._describe_selection().detail.startswith("Path")


def test_the_cam_tools_go_straight_to_finding_where_parts_meet(window):
    window.run_command("path Touching")
    req = window.processor.request
    assert req is not None and "parts that meet" in req.prompt
