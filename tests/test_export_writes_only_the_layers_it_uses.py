"""An export of picked objects writes only the layers they sit on.

A few lines and texts out of a survey went out with every layer of the
survey, most of them empty. The layers above a used one go along too, so
a nested layer keeps its place.
"""

from __future__ import annotations

import ezdxf
import pytest
import rhino3dm

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene


def _survey():
    scene = Scene()
    layers = scene.layers
    lines = layers.create("Lines")
    two = layers.create("2D")
    text = layers.create("Text", parent=two.id)
    layers.create("Empty")
    terrain = layers.create("Terrain")
    picked = []
    for layer, x in ((lines, 0), (text, 5), (terrain, 10)):
        obj = scene.add(g.make_line((x, 0, 0), (x + 1, 0, 0)))
        scene.update(obj.id, layer_id=layer.id)
        picked.append(obj.id)
    return scene, picked[:2]


def _dxf_layers(path):
    return {la.dxf.name for la in ezdxf.readfile(path).layers} - {
        "0", "Defpoints"}


def _3dm_layers(path):
    return {la.Name for la in rhino3dm.File3dm.Read(path).Layers}


def _byrd_layers(path):
    back = Scene()
    fileio.import_file(back, path, replace=True)
    return {la.name for la in back.layers.all()}


@pytest.mark.parametrize("ext, read", [(".dxf", _dxf_layers),
                                       (".3dm", _3dm_layers),
                                       (".byrd", _byrd_layers)])
def test_only_the_used_layers_and_those_above_them_go(ext, read, tmp_path):
    scene, picked = _survey()
    path = str(tmp_path / f"out{ext}")

    fileio.export_file(scene, path, only_ids=picked)

    assert read(path) - {"Default"} == {"Lines", "2D", "Text"}


def test_exporting_everything_keeps_every_layer(tmp_path):
    scene, _ = _survey()
    path = str(tmp_path / "out.dxf")

    fileio.export_file(scene, path)

    assert _dxf_layers(path) == {"Lines", "2D", "Text", "Empty", "Terrain"}


def test_a_dxf_without_dimensions_has_no_defpoints(tmp_path):
    scene, picked = _survey()
    path = str(tmp_path / "out.dxf")

    fileio.export_file(scene, path, only_ids=picked[:1])

    # ezdxf adds Defpoints back as it reads, so the file itself is asked
    with open(path, encoding="utf8") as f:
        assert "Defpoints" not in f.read()
