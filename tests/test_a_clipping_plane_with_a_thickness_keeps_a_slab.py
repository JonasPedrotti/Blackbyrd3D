"""A clipping plane with a thickness keeps a slab and cuts both sides.

Asked for by a user: a cut through a floor that shows only that floor,
its thickness set in the plane's Properties and spread half on either
side of the plane. Rhino 7 has no depth for a clipping plane, so a .3dm
gets the slab as two planes facing away from it.
"""

from __future__ import annotations

import numpy as np
import pytest
import rhino3dm as r3
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import clipping
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native, rhino
from blackbyrd3d.ui.viewport import clip_equation, clip_plane_frames


def _add_plane(scene, z=5.0, **clip):
    face = g.planar_face(g.make_polyline(
        [(-60, -60, z), (60, -60, z), (60, 60, z), (-60, 60, z)],
        closed=True))
    obj = scene.add(face, name="Clip")
    scene.update(obj.id, clip_plane={"enabled": True, **clip})
    return scene.get(obj.id)


def _kept(frames, point) -> bool:
    return all(float(np.dot(clip_equation(o, n)[:3], point)
                     + clip_equation(o, n)[3]) >= 0
               for o, n, on in frames if on)


def test_a_plane_without_a_thickness_cuts_once():
    scene = Scene()
    _add_plane(scene)
    assert len(clip_plane_frames(scene.all())) == 1


def test_a_thickness_keeps_the_slab_half_on_either_side():
    scene = Scene()
    _add_plane(scene, thickness=2.0)
    frames = clip_plane_frames(scene.all())

    assert len(frames) == 2
    assert sorted(round(o[2], 9) for o, _n, _on in frames) == [4.0, 6.0]
    for z, kept in ((5.0, True), (5.9, True), (4.1, True),
                    (6.1, False), (3.9, False), (50, False), (-50, False)):
        assert _kept(frames, (0, 0, z)) is kept, z


def test_which_way_the_plane_faces_does_not_matter():
    up, down = Scene(), Scene()
    _add_plane(up, thickness=2.0)
    plane = _add_plane(down, thickness=2.0)
    down.replace_shape(plane.id, g.flip_surface(plane.shape))
    for z in (4.5, 5.5, 6.5, 3.5):
        assert _kept(clip_plane_frames(up.all()), (0, 0, z)) == \
            _kept(clip_plane_frames(down.all()), (0, 0, z))


@pytest.mark.parametrize("value", [None, 0, -3, "x"])
def test_no_or_a_bad_thickness_is_none(value):
    assert clipping.thickness({"enabled": True, "thickness": value}) == 0.0


def test_a_file_keeps_the_thickness(tmp_path):
    scene = Scene()
    _add_plane(scene, thickness=2.5)
    path = str(tmp_path / "slab.byrd")
    native.save_scene(scene, path)
    back = Scene()
    native.load_scene(back, path)
    (obj,) = [o for o in back.all() if o.clip_plane]
    assert obj.clip_plane["thickness"] == 2.5


def test_rhino_gets_the_slab_as_two_planes_facing_away(tmp_path):
    scene = Scene()
    _add_plane(scene, thickness=2.0)
    path = str(tmp_path / "slab.3dm")
    rhino.export_3dm(scene, path)

    assert len(r3.File3dm.Read(path).Objects) == 2
    planes = [(name, back) for name, back, meta in rhino.import_3dm(path)
              if meta.get("clip_plane")]
    assert len(planes) == 2
    back = Scene()
    for _name, shape in planes:
        obj = back.add(shape)
        back.update(obj.id, clip_plane={"enabled": True})
    frames = clip_plane_frames(back.all())
    for z, kept in ((5.0, True), (6.5, False), (3.5, False)):
        assert _kept(frames, (0, 0, z)) is kept, z


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.resize(1200, 800)
    yield w
    w.mark_saved()
    w.close()


def test_the_thickness_is_set_in_properties(window):
    w = window
    plane = _add_plane(w.scene)
    w.selection.set([plane.id])
    QApplication.processEvents()
    props = w.properties
    spin = props.clip_thickness
    assert props.form.isRowVisible(spin)
    assert spin.value() == 0.0 and spin.text() == "Off"

    spin.setValue(1.0)
    spin.setValue(3.0)
    assert w.scene.get(plane.id).clip_plane["thickness"] == 3.0
    w.history.undo()
    assert "thickness" not in w.scene.get(plane.id).clip_plane, \
        "a run of edits to one plane is one undo step"

    spin.setValue(2.0)
    spin.setValue(0.0)
    assert w.scene.get(plane.id).clip_plane == {"enabled": True}


def test_only_a_clipping_plane_has_a_thickness(window):
    w = window
    box = w.scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    w.selection.set([box.id])
    QApplication.processEvents()
    assert not w.properties.form.isRowVisible(w.properties.clip_thickness)


def test_a_rescale_to_other_units_scales_the_thickness(env):
    from blackbyrd3d.commands.view import set_units
    scene, _sel, _hist, ctx, _proc = env
    scene.units = "m"
    plane = _add_plane(scene, thickness=2.0)
    set_units(ctx, "mm", True)
    assert scene.get(plane.id).clip_plane["thickness"] == \
        pytest.approx(2000.0)


# --- while it is dragged ------------------------------------------------------

@pytest.fixture
def pane(_qapp):
    from blackbyrd3d.core.selection import SelectionManager
    from blackbyrd3d.ui.viewport import Viewport
    scene = Scene()
    return Viewport(scene, SelectionManager(scene))


def _lifted(dz):
    m = np.eye(4)
    m[2, 3] = dz
    return m


@pytest.mark.parametrize("thickness", [0.0, 2.0])
def test_a_dragged_plane_cuts_where_the_drag_shows_it(pane, thickness):
    plane = _add_plane(pane.scene, thickness=thickness)
    before = pane._clip_vectors("perspective")
    pane.selection.live_preview = {plane.id: _lifted(10.0)}

    frames = pane._clip_frames("perspective")
    assert sorted(round(o[2], 9) for o, _n, _on in frames) == (
        [14.0, 16.0] if thickness else [15.0])
    assert _kept(frames, (0, 0, 15.0))
    assert not _kept(frames, (0, 0, 30.0))
    assert len(pane._own_clips(plane)) == len(frames)

    pane.selection.live_preview = None
    assert [list(v) for v in pane._clip_vectors("perspective")] == \
        [list(v) for v in before]


def test_a_drag_keeps_the_thickness_as_it_lands(pane):
    plane = _add_plane(pane.scene, thickness=2.0)
    squash = np.diag([1.0, 1.0, 3.0, 1.0])
    pane.selection.live_preview = {plane.id: squash}
    gap = [o[2] for o, _n, _on in pane._clip_frames("perspective")]
    assert abs(gap[0] - gap[1]) == pytest.approx(2.0)


def test_only_a_dragged_slab_shows_its_middle(pane):
    slab = _add_plane(pane.scene, thickness=2.0)
    plain = _add_plane(pane.scene, z=-20.0)
    assert pane._dragged_slab_middles("perspective") == []
    pane.selection.live_preview = {slab.id: _lifted(10.0),
                                   plain.id: _lifted(1.0)}
    pane._clip_frames("perspective")
    ((obj, origin, normal),) = pane._dragged_slab_middles("perspective")
    assert obj.id == slab.id
    assert origin[2] == pytest.approx(15.0)
    assert abs(normal[2]) == pytest.approx(1.0)
