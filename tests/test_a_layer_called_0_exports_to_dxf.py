"""A layer called 0 or Defpoints exports to DXF.

Every DXF already has both. A drawing from Rhino with a layer 0 stopped
the export with "LAYER '0' already exists", and no file was written.
"""

from __future__ import annotations

import ezdxf

from blackbyrd3d import fileio
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene


def test_layers_every_dxf_has_already_export(tmp_path):
    scene = Scene()
    for x, name in enumerate(("0", "Defpoints")):
        layer = scene.layers.create(name)
        obj = scene.add(g.make_line((x, 0, 0), (x + 1, 0, 0)))
        scene.update(obj.id, layer_id=layer.id)
    path = tmp_path / "out.dxf"

    fileio.export_file(scene, str(path))

    layers = [e.dxf.layer for e in ezdxf.readfile(path).modelspace()]
    assert sorted(layers) == ["0", "Defpoints"]
