"""Text exports to DXF as text, not as the outlines of its letters.

A label went out as hundreds of splines: nothing in CAD could edit it,
and its words were gone. One line now leaves as TEXT, more as MTEXT,
standing where it stood, and comes back in as editable text.
"""

from __future__ import annotations

import math

import ezdxf
import numpy as np
import pytest

from blackbyrd3d import fileio
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.text_object import TextShape


def _turned(shape, degrees, at):
    a = math.radians(degrees)
    m = np.eye(4)
    m[:2, :2] = [[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]
    m[:3, 3] = at
    return shape.transformed(m)


CASES = {
    # text, how it is made, what the DXF should hold
    "one-line": (lambda: TextShape("Deponie", 2.5),
                 "TEXT", dict(align=0, at=(0, 0), rotation=0)),
    "turned": (lambda: _turned(TextShape("Mittewald", 3.0,
                                         alignment="center", vertical="top"),
                               30, (100, 50, 0)),
               "TEXT", dict(align=("TOP_CENTER"), at=(100, 50),
                            rotation=30)),
    "two-lines": (lambda: TextShape("Zeile eins\nZeile zwei", 2.0,
                                    alignment="right", vertical="bottom",
                                    origin=(10, 20, 0)),
                  "MTEXT", dict(attachment=9, at=(10, 20))),
    "on-its-baseline": (lambda: TextShape("Oben\nUnten", 2.0,
                                          origin=(-5, 5, 0)),
                        "MTEXT", dict(attachment=1, at=(-5, 7))),
}


@pytest.mark.parametrize("case", CASES)
def test_text_goes_out_as_text_standing_where_it_stood(case, tmp_path):
    make, kind, want = CASES[case]
    shape = make()
    scene = Scene()
    scene.add(shape)
    path = str(tmp_path / "out.dxf")

    fileio.export_file(scene, path)

    (e,) = ezdxf.readfile(path).modelspace()
    assert e.dxftype() == kind
    if kind == "TEXT":
        assert e.dxf.text == shape.text
        assert e.dxf.height == pytest.approx(shape.height)
        assert e.dxf.rotation == pytest.approx(want["rotation"])
        align, at, _ = e.get_placement()
        if want["align"]:
            assert align.name == want["align"]
        assert np.allclose(tuple(at)[:2], want["at"])
    else:
        assert e.plain_text(split=False) == shape.text
        assert e.dxf.char_height == pytest.approx(shape.height)
        assert e.dxf.attachment_point == want["attachment"]
        assert np.allclose(tuple(e.dxf.insert)[:2], want["at"])

    back = Scene()
    fileio.import_file(back, path)
    (obj,) = back.all()
    assert isinstance(obj.shape, TextShape)
    assert obj.shape.text == shape.text
    assert obj.shape.height == pytest.approx(shape.height)
