"""A drawing written to .3dm opens in Rhino with every object as the kind
of object Rhino has for it.

Asked for: everything but a point cloud has to arrive in Rhino as what it
is. A solid went as a mesh, a line and a circle as NURBS, a dimension as
its lines and a block as loose copies. Now a solid or a surface is a
Brep, a line a line, a circle an arc, a dimension a dimension, a dot a
TextDot, a block a definition placed, a picture Rhino's picture frame
and a clipping plane a clipping plane. A level mark is its lines, fills
and text, grouped. The texts and hatches have their own test,
test_a_3dm_keeps_hatches_and_texts_as_rhino_objects.py.
"""

from __future__ import annotations

import os
import struct
import zlib

import numpy as np
import pytest
import rhino3dm as r3

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.dimension import (AngularDimensionShape,
                                        DiameterDimensionShape,
                                        DimensionShape,
                                        RadialDimensionShape)
from blackbyrd3d.core.level import LevelShape
from blackbyrd3d.core.picture import PictureShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import rhino

BLOCKS = os.path.join(os.path.dirname(__file__), "data", "blocks.3dm")


@pytest.fixture(autouse=True)
def qt_app():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])


def _written(tmp_path, scene):
    path = str(tmp_path / "out.3dm")
    rhino.export_3dm(scene, path)
    return path, r3.File3dm.Read(path)


def _kinds(model):
    return [type(o.Geometry).__name__ for o in model.Objects]


def _back(path):
    return rhino.import_3dm(path)


# --- solids and surfaces ----------------------------------------------------

@pytest.mark.parametrize("make", [
    lambda: g.make_box((0, 0, 0), 10, 20, 30),
    lambda: g.make_cylinder((0, 0, 0), 6, 30),
    lambda: g.make_sphere((0, 0, 0), 8),
], ids=["box", "cylinder", "sphere"])
def test_a_solid_is_a_closed_brep(tmp_path, make):
    scene = Scene()
    solid = make()
    scene.add(solid)

    path, model = _written(tmp_path, scene)

    assert _kinds(model) == ["Brep"]
    brep = model.Objects[0].Geometry
    assert brep.IsValid and brep.IsSolid
    ((_n, back, _m),) = _back(path)
    assert g.volume(back) == pytest.approx(g.volume(solid), rel=1e-4)


def test_a_box_with_a_hole_keeps_its_trimmed_faces(tmp_path):
    scene = Scene()
    box = g.make_box((0, 0, 0), 40, 40, 10)
    solid = g.boolean_difference(
        box, g.make_cylinder((20, 20, -1), 5, 12))
    scene.add(solid)

    path, model = _written(tmp_path, scene)

    brep = model.Objects[0].Geometry
    assert isinstance(brep, r3.Brep) and brep.IsSolid
    ((_n, back, _m),) = _back(path)
    assert g.volume(back) == pytest.approx(g.volume(solid), rel=1e-4)


# --- curves and points ------------------------------------------------------

@pytest.mark.parametrize("make, kind", [
    (lambda: g.make_polyline([(0, 0, 0), (10, 0, 0)]), "LineCurve"),
    (lambda: g.make_polyline([(0, 0, 0), (10, 0, 0), (10, 5, 0), (0, 5, 0)],
                             closed=True), "PolylineCurve"),
    (lambda: g.make_circle((0, 0, 0), 5), "ArcCurve"),
    (lambda: g.make_interp_curve([(0, 0, 0), (5, 3, 0), (10, 0, 0),
                                  (15, 4, 0)]), "NurbsCurve"),
], ids=["line", "polyline", "circle", "spline"])
def test_a_curve_is_rhinos_curve_of_its_kind(tmp_path, make, kind):
    scene = Scene()
    curve = make()
    scene.add(curve)

    path, model = _written(tmp_path, scene)

    assert _kinds(model) == [kind]
    back = [shape for _n, shape, _m in _back(path)]
    assert sum(g.curve_length(e) for b in back for e in g.edges_of(b)) \
        == pytest.approx(g.curve_length(curve), rel=1e-6)


def test_a_point_is_a_point_and_a_labelled_one_a_text_dot(tmp_path):
    scene = Scene()
    scene.add(g.make_point((1, 2, 3)), "plain")
    dot = scene.add(g.make_point((4, 5, 6)), "dot")
    scene.update(dot.id, annotation={"text": "A1"})

    path, model = _written(tmp_path, scene)

    kinds = {o.Attributes.Name: o.Geometry for o in model.Objects}
    assert isinstance(kinds["plain"], r3.Point)
    assert isinstance(kinds["dot"], r3.TextDot)
    assert kinds["dot"].Text == "A1"
    back = {name: meta for name, _shape, meta in _back(path)}
    assert back["dot"]["annotation"]["text"] == "A1"


# --- dimensions -------------------------------------------------------------

def test_dimensions_are_rhino_dimensions(tmp_path):
    scene = Scene()
    dims = [DimensionShape((0, 0, 0), (100, 0, 0), (50, 20, 0),
                           text_height=5, decimals=0, arrow="tick"),
            DimensionShape((0, 0, 0), (100, 50, 0), (0, 80, 0),
                           direction=(0, 1, 0), text_height=3.5, decimals=1),
            RadialDimensionShape((10, 10, 0), (30, 10, 0), (40, 30, 0),
                                 text_height=4),
            DiameterDimensionShape((10, 10, 0), (30, 10, 0), (40, 30, 0),
                                   text_height=4),
            AngularDimensionShape((0, 0, 0), (10, 0, 0), (0, 10, 0),
                                  (5, 5, 0), text_height=4, decimals=0)]
    for dim in dims:
        scene.add(dim)

    path, model = _written(tmp_path, scene)

    assert all(isinstance(o.Geometry, r3.Dimension) for o in model.Objects)
    assert len(model.Objects) == 5
    back = [shape for _n, shape, _m in _back(path)]
    for dim, came in zip(dims, back):
        assert type(came) is type(dim)
        assert came.label == dim.label
        assert came.style["text_height"] == pytest.approx(
            dim.style["text_height"])
        assert came.style["arrow"] == dim.style["arrow"]


# --- blocks -----------------------------------------------------------------

def test_a_block_is_a_definition_placed(tmp_path):
    scene = Scene()
    fileio.import_file(scene, BLOCKS, replace=True)

    path, model = _written(tmp_path, scene)

    assert len(model.InstanceDefinitions) == len(scene.block_defs)
    assert "InstanceReference" in _kinds(model)
    again = Scene()
    fileio.import_file(again, path, replace=True)

    def placed(s):
        return sorted((o.name, tuple(np.round(np.ravel(g.bbox(o.shape)), 4)))
                      for o in s.all())
    assert placed(again) == placed(scene)
    assert sum(again.instance_base(o) is not None for o in again.all()) \
        == sum(scene.instance_base(o) is not None for o in scene.all())


# --- pictures, clipping planes, level marks ---------------------------------

def _png():
    def part(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))
    return (b"\x89PNG\r\n\x1a\n"
            + part(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
            + part(b"IEND", b""))


def test_a_picture_is_a_picture_frame_with_its_image_inside(tmp_path):
    scene = Scene()
    data = _png()
    scene.add(PictureShape({"origin": [0, 0, 0], "u": [40, 0, 0],
                            "v": [0, 30, 0], "alpha": 1.0,
                            "path": "plan.png", "image_data": data}))

    path, model = _written(tmp_path, scene)

    assert _kinds(model) == ["Brep"]
    assert len(model.EmbeddedFiles) == 1
    material = model.Materials[model.Objects[0].Attributes.MaterialIndex]
    assert os.path.basename(material.GetBitmapTexture().FileName) \
        == "plan.png"
    ((_n, back, _m),) = _back(path)
    assert isinstance(back, PictureShape)
    assert back.plane["image_data"] == data
    for key, value in (("origin", [0, 0, 0]), ("u", [40, 0, 0]),
                       ("v", [0, 30, 0])):
        assert np.allclose(back.plane[key], value, atol=1e-6)


@pytest.mark.parametrize("setting, on_in", [
    ({"enabled": True}, {"top", "front", "right", "perspective"}),
    ({"enabled": True, "off_in": ["top"]}, {"front", "right", "perspective"}),
    ({"enabled": False, "on_in": ["front"]}, {"front"}),
])
def test_a_clipping_plane_is_a_rhino_clipping_plane(tmp_path, setting, on_in):
    scene = Scene()
    face = g.planar_face(g.make_polyline(
        [(0, 0, 5), (60, 0, 5), (60, 40, 5), (0, 40, 5)], closed=True))
    plane = scene.add(face)
    scene.update(plane.id, clip_plane=setting)

    path, model = _written(tmp_path, scene)

    assert {v.Name for v in model.Views} >= {"Top", "Front", "Right",
                                             "Perspective"}
    ((_n, back, meta),) = _back(path)
    assert meta["clip_plane"]["enabled"] == setting["enabled"]
    assert set(meta["clip_plane"]["on_in"]) == on_in
    normal = g.face_normal(g.faces_of(back)[0])
    assert np.allclose(normal, g.face_normal(face), atol=1e-9)
    assert np.allclose(g.bbox(back), g.bbox(face), atol=1e-5)


def test_a_clipping_plane_is_where_rhino_draws_it(tmp_path):
    """Rhino can leave the ON_ClippingPlane inside a moved or flipped
    copy as the original's; the plane surface it draws is the one."""
    from blackbyrd3d.fileio.rhino_clipping import clipping_planes
    scene = Scene()
    face = g.planar_face(g.make_polyline(
        [(0, 0, 5), (60, 0, 5), (60, 40, 5), (0, 40, 5)], closed=True))
    scene.update(scene.add(face).id, clip_plane={"enabled": True})
    path, _model = _written(tmp_path, scene)
    data = open(path, "rb").read()
    first = data.index(struct.pack("<3d", 0, 0, 5))
    copy = data.index(struct.pack("<3d", 0, 0, 5), first + 1)
    stale = struct.pack("<16d", 0, 0, -3, 1, 0, 0, 0, -1, 0, 0, 0, -1,
                        0, 0, -1, -3)
    with open(path, "wb") as f:
        f.write(data[:copy] + stale + data[copy + 128:])

    ((plane),) = clipping_planes(path).values()

    assert np.allclose(plane["origin"], (0, 0, 5))
    assert np.allclose(plane["normal"], -np.asarray(g.face_normal(face)))


def test_a_level_mark_is_its_lines_fills_and_text_grouped(tmp_path):
    scene = Scene()
    scene.add(LevelShape((0.0, 0.0, 2800.0), (1.0, 0.0, 0.0),
                         model_units="mm"), "level")

    _path, model = _written(tmp_path, scene)

    kinds = _kinds(model)
    assert "Text" in kinds and "Hatch" in kinds
    (text,) = [o.Geometry for o in model.Objects
               if isinstance(o.Geometry, r3.Text)]
    assert text.PlainText == "+2.80"
    assert len(model.Groups) == 1
    assert all(o.Attributes.GroupCount == 1 for o in model.Objects)
