"""Rhino draws text in model space at its height times the style's model
space scale, which rhino3dm does not offer; and SelText picks text."""

from __future__ import annotations

import base64
import struct

import pytest
import rhino3dm as r3

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.text_object import TextShape
from blackbyrd3d.fileio.rhino import style_dim_scale


def _encoded(scale: float | None = None):
    style = r3.DimensionStyle()
    style.BaselineSpacing = 7.25
    blob = bytearray(base64.b64decode(style.Encode()["data"]))
    if scale is not None:
        at = blob.find(struct.pack("<d", 7.25))
        struct.pack_into("<d", blob, at + 17, scale)
    return bytes(blob), style


def test_a_plain_style_keeps_its_height():
    blob, style = _encoded()
    assert style_dim_scale(blob, style) == 1.0


def test_the_model_space_scale_is_read_from_the_style():
    blob, style = _encoded(0.001)
    assert style_dim_scale(blob, style) == 0.001


def test_an_unreadable_scale_is_one():
    blob, style = _encoded(float("nan"))
    assert style_dim_scale(blob, style) == 1.0
    assert style_dim_scale(b"", style) == 1.0


def test_seltext_selects_every_text(env):
    scene, sel, _hist, _ctx, proc = env
    texts = [scene.add(TextShape(word, 10.0, "sans"))
             for word in ("Zimmer", "Bad")]
    scene.add(g.make_line((0, 0, 0), (1, 0, 0)))
    proc.run("seltext")
    assert sel.ids == [o.id for o in texts]


@pytest.mark.parametrize("family", ["Arial", "NoSuchFontXYZ"])
def test_a_style_gives_its_justification_whatever_its_font(family):
    # On Linux without Arial the font's PANOSE bytes differ from Windows'
    from blackbyrd3d.fileio.rhino import style_justification
    from blackbyrd3d.fileio.rhino_write import patched_style
    style = r3.DimensionStyle()
    style.Font = r3.Font(family)
    blob = patched_style(base64.b64decode(style.Encode()["data"]),
                         {"vertical": 5, "horizontal": 0})
    assert style_justification(blob) == {
        "vertical": "bottom", "alignment": "left"}
