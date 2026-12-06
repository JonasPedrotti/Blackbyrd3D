"""Concatenate, Text Tag and Level: lettering placed in the model."""

from __future__ import annotations

import numpy as np

from ... import geometry as g
from . import COMPONENTS, Component
from ..kinds import WyrmError, Port, Vector, as_text, coordinates


def _concatenate(A, B):
    return as_text(A) + as_text(B)


COMPONENTS["concatenate"] = Component(
    "concatenate", "Concatenate", "Text",
    inputs=(Port("A", "any", label="Text or number",
                 description="What comes first; a number is written as it "
                             "is, without trailing zeros"),
            Port("B", "any", "", label="Text or number",
                 description="What comes after, such as \" m\" or "
                             "\" m above sea level\"")),
    outputs=(Port("T", "text", label="Text", description="A and B joined"),),
    icon="concatenate", solve=_concatenate,
    description="A and B joined into one text: a height and its unit, a "
                "name and its number")


def _text_tag(P, T, H, D):
    from ...text_object import TextShape
    text = as_text(T)
    if not text.strip():
        raise WyrmError("There is no text to show")
    if H <= 0:
        raise WyrmError("Height must be more than 0")
    # it lies flat and reads along D seen from above, never upside down
    along = np.array([*D.components[:2], 0.0], float)
    if np.linalg.norm(along) < 1e-12:
        along = np.array([1.0, 0.0, 0.0])
    along /= np.linalg.norm(along)
    if along[0] < -1e-9 or (abs(along[0]) <= 1e-9 and along[1] < 0):
        along = -along
    up = np.array([0.0, 0.0, 1.0])
    side = np.cross(up, along)
    frame = np.eye(4)
    frame[:3, 0], frame[:3, 1], frame[:3, 2] = along, side, up
    # centred on P, across as well as along
    frame[:3, 3] = np.asarray(coordinates(P), float) - side * H / 2
    return g.apply_matrix(TextShape(text, H, alignment="center"), frame)


COMPONENTS["text_tag"] = Component(
    "text_tag", "Text Tag", "Text",
    inputs=(Port("P", "point", label="Point",
                 description="Where the text stands, its middle"),
            Port("T", "any", label="Text or number",
                 description="What it says; a number is written without "
                             "trailing zeros"),
            Port("H", "number", 1.0, label="Height",
                 description="How tall its capitals are"),
            Port("D", "vector", Vector((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
                 label="Direction",
                 description="Which way it reads, as along a curve; along X "
                             "unless set, and never upside down")),
    outputs=(Port("Tag", "geometry", label="Text",
                  description="The lettering, cast into the model as text "
                              "to edit"),),
    icon="texttag", solve=_text_tag,
    description="Text lying flat at P, H tall, reading along D: a label "
                "on a plan, such as a contour's height")


def _level(P, R, H, S, D, Side, units):
    from ...level import LevelShape
    if H <= 0:
        raise WyrmError("Size must be more than 0")
    along = np.array([*D.components[:2], 0.0], float)
    if np.linalg.norm(along) < 1e-12:
        along = np.array([1.0, 0.0, 0.0])
    kind = "side" if Side else "plan"
    return LevelShape(coordinates(P), tuple(along), (0.0, 0.0, 1.0),
                      kind=kind, text_height=float(H),
                      reference=float(R), suffix=as_text(S),
                      model_units=units)


COMPONENTS["level"] = Component(
    "level", "Level", "Text",
    inputs=(Port("P", "point", label="Point",
                 description="The point whose height it writes"),
            Port("R", "number", 0.0, label="Reference",
                 description="The height that reads ±0, in model units"),
            Port("H", "number", 1.0, label="Size",
                 description="How tall its figures are; the symbol grows "
                             "with them"),
            Port("S", "any", "", label="Suffix",
                 description="Written after the height, such as OKFF"),
            Port("D", "vector", Vector((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
                 label="Direction",
                 description="Which way its text reads, along X unless set"),
            Port("Side", "boolean", False, label="Side",
                 description="False for a plan mark, a quartered circle on "
                             "the floor; True for a side mark, a triangle "
                             "under a line standing upright along D")),
    outputs=(Port("L", "geometry", label="Level",
                  description="The level mark, cast into the model as one "
                              "that keeps its height up to date"),),
    icon="level", solve=_level, model_units=True,
    description="A level mark (Kote) at P writing its height above R in "
                "metres, as the Level command draws it")
