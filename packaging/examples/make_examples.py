"""Builds the example models in blackbyrd3d/examples and their README
screenshots in assets/examples.

Needs a display, since the thumbnails and screenshots are taken from the
real window. From the repository root:

    .venv/Scripts/python packaging/examples/make_examples.py

--only NAME builds one example, --shots-only retakes the screenshots of
the .byrd files as they are, without building or saving them, and
--reframe keeps a .byrd as it was drawn but sets its view again, saves it
and retakes its screenshots.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp(prefix="byrd_examples_")
os.environ["BYRD3D_CONFIG"] = os.path.join(_TMP, "settings.json")
os.environ["BYRD3D_JOURNAL_DIR"] = os.path.join(_TMP, "journals")
os.environ["BYRD3D_AUTOSAVE_DIR"] = os.path.join(_TMP, "autosave")
os.environ["BYRD3D_NO_WELCOME"] = "1"
os.environ["BYRD3D_NO_RPC"] = "1"

from PySide6.QtCore import QBuffer, QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

EXAMPLES_DIR = os.path.join(ROOT, "blackbyrd3d", "examples")
SHOTS_DIR = os.path.join(ROOT, "assets", "examples")
ICONS_DIR = os.path.join(ROOT, "assets", "icons")


def _layer(scene, name, color):
    found = scene.layers.find_by_name(name)
    return (found or scene.layers.create(name, color=color)).id


def build_flange(scene, geo):
    """A workshop drawing of a flanged hub in millimetres, drawn flat: the
    square flange seen from the front on the left, with four countersunk
    holes, the bore and its keyway, and on the right section A-A, cut
    diagonally through two of the holes."""
    from blackbyrd3d.core.dimension import (AngularDimensionShape,
                                            DiameterDimensionShape,
                                            DimensionShape,
                                            RadialDimensionShape)
    from blackbyrd3d.core.hatch import HatchShape
    from blackbyrd3d.core.text import TextShape
    scene.units = "mm"
    layers = scene.layers

    def pen(name, color, width, linetype="Continuous"):
        layer_id = _layer(scene, name, color)
        layers.set_print_width(layer_id, width)
        layers.set_linetype(layer_id, linetype)
        return layer_id

    edge_l = pen("Visible edges", (0.93, 0.93, 0.95), 0.5)
    hidden_l = pen("Hidden edges", (0.55, 0.72, 0.95), 0.25, "Hidden")
    axis_l = pen("Centre lines", (0.95, 0.55, 0.40), 0.18, "Center")
    cut_l = pen("Section hatch", (0.58, 0.62, 0.70), 0.13)
    plane_l = pen("Section plane", (0.95, 0.55, 0.40), 0.7)
    dim_l = pen("Dimensions", (0.55, 0.85, 0.78), 0.18)
    note_l = pen("Annotation", (0.93, 0.93, 0.95), 0.25)

    def pts3(pts):
        return [(x, y, 0) for x, y in pts]

    def line(pts, layer, name):
        scene.add(geo.make_polyline(pts3(pts), closed=False), name=name,
                  layer_id=layer)

    def circle(x, y, r, layer, name):
        scene.add(geo.make_circle((x, y, 0), r), name=name, layer_id=layer)

    def arc(cx, cy, r, a0, a1, n=8):
        return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
                 cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
                for i in range(n + 1)]

    def cut(pts, name):
        curve = geo.make_polyline(pts3(pts), closed=True)
        scene.add(curve, name=name, layer_id=edge_l)
        scene.add(HatchShape(geo.planar_face(curve), "lines", angle=45,
                             spacing=3, xdir=(1, 0, 0)),
                  name=f"{name} hatch", layer_id=cut_l)

    def solid(pts, layer, name):
        region = geo.planar_face(geo.make_polyline(pts3(pts), closed=True))
        scene.add(HatchShape(region, "solid", angle=0, spacing=1,
                             xdir=(1, 0, 0)), name=name, layer_id=layer)

    def text(s, size, x, y, align="left", layer=note_l):
        scene.add(TextShape(s, size, origin=(x, y, 0), alignment=align),
                  name=s, layer_id=layer)

    # the front view: the flange face, the holes in it, the bore with its
    # keyway and, behind the flange, the hub
    half, corner, pitch = 70.0, 15.0, 50.0
    bore, key_w, key_top = 15.0, 4.0, 18.3
    hole, sink, hub = 5.5, 10.0, 35.0
    scene.add(geo.fillet_corners(geo.make_rectangle(
        (-half, -half, 0), (half, half, 0)), corner),
        name="Flange", layer_id=edge_l)
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = sx * pitch, sy * pitch
            circle(x, y, hole, edge_l, "Hole")
            circle(x, y, sink, edge_l, "Countersink")
            line([(x - 14, y), (x + 14, y)], axis_l, "Hole centre")
            line([(x, y - 14), (x, y + 14)], axis_l, "Hole centre")
    a = math.degrees(math.asin(key_w / bore))
    side = bore * math.cos(math.radians(a))
    line([(key_w, side), (key_w, key_top), (-key_w, key_top),
          (-key_w, side)] + arc(0, 0, bore, 90 + a, 450 - a, 40)[1:],
         edge_l, "Bore with keyway")
    circle(0, 0, hub, hidden_l, "Hub behind the flange")
    line([(-82, 0), (82, 0)], axis_l, "Axis")
    line([(0, -82), (0, 82)], axis_l, "Axis")

    # where the section is cut: a chain line, thick at its ends, clear
    # of the part, and an arrow at each looking the way the section is seen
    d = (math.sqrt(0.5), math.sqrt(0.5))
    look = (-d[0], d[1])
    line([(-103 * d[0], -103 * d[1]), (103 * d[0], 103 * d[1])], axis_l,
         "Section plane")
    for s in (1, -1):
        e0 = (s * 103 * d[0], s * 103 * d[1])
        e1 = (s * 113 * d[0], s * 113 * d[1])
        line([e0, e1], plane_l, "Section plane end")
        base = (e1[0] + 6 * look[0], e1[1] + 6 * look[1])
        tip = (e1[0] + 12 * look[0], e1[1] + 12 * look[1])
        line([e1, base], plane_l, "Section arrow")
        solid([tip, (base[0] + 2.8 * d[0], base[1] + 2.8 * d[1]),
               (base[0] - 2.8 * d[0], base[1] - 2.8 * d[1])], plane_l,
              "Section arrowhead")
        text("A", 7, tip[0] + s * 7 * d[0], tip[1] + s * 7 * d[1] - 3.5,
             "center")

    # section A-A: flange face at x0, the hub out to its end, the bore
    # through; s, the height, runs along the cut
    x0, flange, length = 150.0, 18.0, 55.0
    x1, x2 = x0 + flange, x0 + length
    reach = pitch * math.sqrt(2) + corner * (1 - math.sqrt(2)) + \
        corner * math.sqrt(2) - corner
    reach = math.hypot(half - corner, half - corner) + corner
    at = pitch * math.sqrt(2)
    deep = sink - hole
    fillet = 3.0
    for s in (1, -1):
        def flip(pts):
            return [(x, s * y) for x, y in pts]
        cut(flip([(x0, bore), (x2, bore), (x2, hub - 1.5),
                  (x2 - 1.5, hub), (x1 + fillet, hub)]
                 + arc(x1 + fillet, hub + fillet, fillet, 270, 180)[1:-1]
                 + [(x1, hub + fillet), (x1, at - hole),
                    (x0 + deep, at - hole), (x0, at - sink)]),
            "Hub in section")
        cut(flip([(x0, at + sink), (x0 + deep, at + hole), (x1, at + hole),
                  (x1, reach), (x0, reach)]), "Flange rim in section")
        line([(x0 - 6, s * at), (x1 + 6, s * at)], axis_l, "Hole axis")
    line([(x0 - 10, 0), (x2 + 10, 0)], axis_l, "Axis")
    text("A-A", 8, (x0 + x2) / 2, reach + 22, "center")

    # dimensions, in the style of a workshop drawing
    style = dict(text_height=4.5, arrow_size=3.5, decimals=0,
                 trailing_zeros=False)

    def dim(shape, name):
        scene.add(shape, name=f"{name} dimension", layer_id=dim_l)

    dim(DimensionShape((-half, -half + corner, 0), (half, -half + corner, 0),
                       (0, -half - 22, 0), direction=(1, 0, 0), **style),
        "Flange width")
    dim(DimensionShape((half - corner, -half, 0), (half - corner, half, 0),
                       (half + 22, 0, 0), direction=(0, 1, 0), **style),
        "Flange height")
    dim(DimensionShape((-pitch, pitch, 0), (pitch, pitch, 0),
                       (0, half + 16, 0), direction=(1, 0, 0), **style),
        "Hole pitch")
    dim(RadialDimensionShape((-half + corner, half - corner, 0),
                             (-half + corner - corner * d[0],
                              half - corner + corner * d[1], 0),
                             (-half - 12, half + 12, 0), **style),
        "Flange corner")
    dim(DiameterDimensionShape((-pitch, pitch, 0),
                               (-pitch - hole, pitch, 0),
                               (-half - 16, pitch - 28, 0), text="4x <>",
                               **style), "Holes")
    dim(DimensionShape((-key_w, key_top, 0), (key_w, key_top, 0),
                       (0, 44, 0), direction=(1, 0, 0), **style), "Keyway")
    dim(DimensionShape((0, -bore, 0), (key_w, key_top, 0), (24, 0, 0),
                       direction=(0, 1, 0),
                       **dict(style, decimals=1)), "Keyway depth")
    dim(DimensionShape((x0, reach, 0), (x1, reach, 0), ((x0 + x1) / 2, reach + 12, 0),
                       direction=(1, 0, 0), **style), "Flange thickness")
    dim(DimensionShape((x0, -reach, 0), (x2, -hub, 0), ((x0 + x2) / 2, -reach - 12, 0),
                       direction=(1, 0, 0), **style), "Length")
    dim(DimensionShape((x2, -bore, 0), (x2, bore, 0), (x2 + 14, 0, 0),
                       direction=(0, 1, 0), text="\u00d8<>", **style), "Bore")
    dim(DimensionShape((x2, -hub, 0), (x2, hub, 0), (x2 + 28, 0, 0),
                       direction=(0, 1, 0), text="\u00d8<>", **style), "Hub")
    dim(AngularDimensionShape((x0 + sink, at, 0), (x0, at + sink, 0),
                              (x0, at - sink, 0), (x0 - 14, at, 0),
                              normal=(0, 0, 1), **style), "Countersink")

    # the title block
    tx, ty, tw, th = 120.0, -158.0, 135.0, 36.0
    line([(tx, ty), (tx + tw, ty), (tx + tw, ty + th), (tx, ty + th),
          (tx, ty)], note_l, "Title block")
    line([(tx, ty + 14), (tx + tw, ty + 14)], note_l, "Title block")
    line([(tx + 70, ty), (tx + 70, ty + 14)], note_l, "Title block")
    text("Flanged hub", 8, tx + 5, ty + 21)
    text("S235JR", 4.5, tx + 5, ty + 5)
    text("Scale 1:1  mm", 4.5, tx + 75, ty + 5)
    text("Unspecified edges 1.5 x 45\u00b0, fillets R3", 4, -half,
         ty + 30)
    text("General tolerances ISO 2768-m", 4, -half, ty + 22)


def build_arm(scene, geo):
    """An excavator arm on its console, moved by hydraulic cylinders through
    joints, and its drawing with dimensions on an A3 sheet."""
    import arm
    from blackbyrd3d.core import joints
    from blackbyrd3d.core.layout import (DetailView, Layout, LinearDim,
                                         TextNote)
    scene.units = "mm"
    at = arm.build(scene, geo, {name: _layer(scene, name, color)
                                for name, color in (
        ("Structure", (0.80, 0.81, 0.82)), ("Console", (0.30, 0.32, 0.35)),
        ("Bucket", (0.42, 0.44, 0.47)), ("Teeth", (0.62, 0.64, 0.67)),
        ("Cylinders", (0.17, 0.18, 0.20)), ("Rods", (0.82, 0.84, 0.87)),
        ("Pins", (0.66, 0.68, 0.71)), ("Logo", (0.04, 0.045, 0.055)))})

    lay = Layout(name="Workshop drawing", paper_w=420.0, paper_h=297.0)
    front, above = math.radians(-90), math.radians(89.9)

    def view(x, y, w, h, target, scale, title, elevation=0.0):
        detail = DetailView(
            x=x, y=y, w=w, h=h, azimuth=front, elevation=elevation,
            target=list(target), scale_denom=scale, label_title=title,
            display_mode="technical")
        lay.details.append(detail)
        return detail
    side = view(20, 112, 272, 165, (2420, 0, 1700), 25.0, "Side view")
    view(20, 20, 272, 84, (2420, 0, 1700), 25.0, "Top view", above)
    view(300, 152, 100, 125, (4900, 0, 1020), 18.0, "Bucket linkage")
    lo, hi = scene.bbox()
    lay.details.append(DetailView(
        x=300, y=50, w=100, h=94, azimuth=math.radians(-60),
        elevation=math.radians(20),
        target=[(a + b) / 2 for a, b in zip(lo, hi)], perspective=True,
        perspective_distance=8800.0, display_mode="shaded",
        show_border=False, show_label=False))

    def dim(p, q, offset):
        lay.dims.append(LinearDim(
            offset=offset, scale_denom=side.scale_denom, detail_id=side.id,
            m1=[float(p[0]), 0.0, float(p[1])],
            m2=[float(q[0]), 0.0, float(q[1])]))
    dim(at["foot"], at["knee"], -26)
    dim(at["knee"], at["wrist"], 26)
    dim((0, 0), at["foot"], 26)
    strokes = [(j.name, j.high - j.low) for j in scene.joints
               if j.kind == joints.SLIDER]
    lay.notes.append(TextNote(
        x=112, y=128, height=3.0, text="\n".join(
            f"{name}, stroke {stroke:.0f}" for name, stroke in strokes)))
    lay.title_block = {"template": "standard", "fields": {
        "project": "Example", "title": "Excavator arm",
        "author": "Blackbyrd3D"}}
    scene.layouts.append(lay)


# The stacked boxes: storey height, slab and wall, the turn of the core,
# whose stair runs along the cut, how far in front of the core the cut
# stands, and each box from the ground up as its
# turn in degrees, how far it is shifted along itself and its length. No
# box runs within 45 degrees of the cut, which would run down the inside
# of its wall. A box is wide enough for the core at any turn: one whose
# inner wall the core's corner only grazed would not cut cleanly.
STACK = dict(fh=4.0, slab=0.35, wall=0.3, width=10.0, core_turn=50.0,
             cut_offset=6.0,
             boxes=((5.0, 0.0, 30.0), (-40.0, 6.0, 34.0),
                    (95.0, -5.0, 32.0), (-15.0, -7.0, 36.0),
                    (120.0, 7.0, 30.0)))


def _stack(scene, geo, centre, layers):
    """A building of long boxes stacked crosswise, each turned against the
    one below and reaching out past it: every box a floor and a roof slab
    on thin columns, glazed all round, its own object with its window
    frames and its glass beside it, threaded on a concrete core with a
    dog-leg stair and a lift shaft. Returns the ids of its objects."""
    struct_l, core_l, stair_l, glass_l, frame_l = layers
    fh, slab, wall, width = (STACK[k] for k in ("fh", "slab", "wall",
                                                "width"))
    boxes = STACK["boxes"]
    levels = len(boxes)
    z0 = 0.15
    cx, cy = centre
    turn = STACK["core_turn"]

    def placed(shape, angle):
        shape = geo.rotate(shape, (0, 0, 0), (0, 0, 1), angle)
        return geo.translate(shape, (cx, cy, 0))

    # the core, drawn with its stair running along x and turned after:
    # inside it the floor landings, two flights a storey and the half
    # landings, and the lift shaft behind a wall
    ho, cw = 3.0, 0.3
    hi = ho - cw
    top = z0 + levels * fh
    core = geo.make_box((-ho, -ho, z0), 2 * ho, 2 * ho, top + 0.6 - z0)
    cuts = [geo.make_box((-hi, -hi, z0 + slab), 2 * hi, 2 * hi,
                         top - z0 - slab)]
    for k in range(levels):
        zf = z0 + k * fh + slab
        for y0, w in ((0.4, 1.0), (-2.2, 1.1)):
            cuts.append(geo.make_box((-ho - 0.01, y0, zf), cw + 0.02, w,
                                     2.2))
    core = geo.boolean_difference(core, geo.make_compound(cuts))
    core = geo.boolean_union(core, geo.make_box(
        (-hi, -0.5, z0 + slab), 2 * hi, 0.25, top - z0 - slab))

    risers, tread, lane = 12, 0.25, 1.2
    rise = fh / (2 * risers)
    x_low = -1.5
    x_high = x_low + risers * tread
    stair = []
    for k in range(levels - 1):
        zf = z0 + k * fh + slab
        for half, (ya, sign) in enumerate(((0.2, 1), (0.2 + lane, -1))):
            zb = zf + half * fh / 2
            xs = x_low if sign > 0 else x_high
            pts = [(xs, zb)]
            for s in range(risers):
                zs = zb + (s + 1) * rise
                pts.append((xs + sign * s * tread, zs))
                pts.append((xs + sign * (s + 1) * tread, zs))
            pts.append((xs + sign * risers * tread,
                        zb + risers * rise - 0.3))
            pts.append((xs + sign * 1.5 * tread, zb))
            prof = geo.make_polyline([(x, ya, z) for x, z in pts],
                                     closed=True)
            stair.append(geo.extrude(prof, (0, 1, 0), lane, cap=True))
        stair.append(geo.make_box((x_high, 0.2, zf + fh / 2 - 0.2),
                                  hi - x_high, 2 * lane, 0.2))
        stair.append(geo.make_box((-hi, 0.2, zf + fh - 0.2),
                                  x_low + hi, 2 * lane, 0.2))
    ids = [scene.add(placed(core, turn), name="Core", layer_id=core_l).id,
           scene.add(placed(geo.make_compound(stair), turn), name="Stair",
                     layer_id=stair_l).id]

    # each box a floor and a roof slab on thin columns, glazed all round
    # behind them: mullions and a rail top and bottom, nothing solid
    # between, and room left for the core
    hole = placed(geo.make_box((-ho, -ho, 0), 2 * ho, 2 * ho, top + 1),
                  turn)
    half_w = width / 2
    inset, mull, fd, grid, col, col_bay = 0.25, 0.06, 0.14, 1.6, 0.25, 10.0

    def curtain(length, clear):
        """A glazed wall along x from 0, `clear` high, standing on z=0 and
        centred on y=0: rails top and bottom, mullions at most `grid`
        apart, and its pane."""
        parts = [geo.make_box((0, -fd / 2, 0), length, fd, mull),
                 geo.make_box((0, -fd / 2, clear - mull), length, fd, mull)]
        bays = max(1, math.ceil(length / grid))
        for i in range(bays + 1):
            x = min(i * length / bays, length - mull)
            parts.append(geo.make_box((x, -fd / 2, mull), mull, fd,
                                      clear - 2 * mull))
        return parts, geo.make_box((0, -0.01, mull), length, 0.02,
                                   clear - 2 * mull)

    for k, (angle, shift, length) in enumerate(boxes, 1):
        zb = z0 + (k - 1) * fh
        x0 = shift - length / 2
        zf = zb + slab
        clear = fh - 2 * slab
        parts = [geo.make_box((x0, -half_w, zb), length, width, slab),
                 geo.make_box((x0, -half_w, zb + fh - slab), length, width,
                              slab)]
        # two rows of columns behind the glass, clear of the core
        runs = max(1, round((length - 2.0) / col_bay))
        for i in range(runs + 1):
            x = x0 + 1.0 + i * (length - 2.0) / runs
            for y in (-half_w + 1.0, half_w - 1.0):
                if math.hypot(x, y) > ho * math.sqrt(2) + 0.6:
                    parts.append(geo.make_box(
                        (x - col / 2, y - col / 2, zf), col, col, clear))
        shell = parts[0]
        for part in parts[1:]:
            shell = geo.boolean_union(shell, part)
        # the glass a little in from the slab edges, the long sides
        # running between the two ends
        frames, panes = [], []
        lx, ly = length - 2 * inset, width - 2 * inset
        for side in (-1, 1):
            fr, pane = curtain(lx, clear)
            move = (x0 + inset, side * (half_w - inset), zf)
            frames += [geo.translate(f, move) for f in fr]
            panes.append(geo.translate(pane, move))
            fr, pane = curtain(ly, clear)
            end = x0 + inset if side < 0 else x0 + length - inset
            turned = [geo.rotate(f, (0, 0, 0), (0, 0, 1), 90) for f in fr]
            move = (end, -half_w + inset, zf)
            frames += [geo.translate(f, move) for f in turned]
            panes.append(geo.translate(
                geo.rotate(pane, (0, 0, 0), (0, 0, 1), 90), move))
        ids.append(scene.add(geo.boolean_difference(placed(shell, angle),
                                                    hole),
                             name=f"Box {k}", layer_id=struct_l).id)
        ids.append(scene.add(placed(geo.make_compound(frames), angle),
                             name=f"Box {k} window frames",
                             layer_id=frame_l).id)
        glass = scene.add(placed(geo.make_compound(panes), angle),
                          name=f"Box {k} glazing", layer_id=glass_l)
        glass.material = {"metallic": 0.0, "roughness": 0.05,
                          "opacity": 0.3}
        ids.append(glass.id)
    return ids


def build_quarter(scene, geo):
    """A city quarter in metres, three by three blocks between streets:
    perimeter buildings round courtyards, a tower, a park with trees and a
    pond, and on the corner a building of long boxes stacked crosswise,
    worked out inside. A clipping plane opens it up in the perspective
    view, and a sheet draws it in plan and section. Each layer
    has its own colour, which plaster colour shows; the trees are
    instances of one block, each scaled to its own size."""
    import uuid
    import random
    from blackbyrd3d.core.layout import DetailView, Layout
    scene.units = "m"
    rnd = random.Random(7)
    street_l = _layer(scene, "Streets", (0.72, 0.72, 0.73))
    walk_l = _layer(scene, "Pavement", (0.86, 0.86, 0.85))
    build_l = _layer(scene, "Buildings", (1.0, 1.0, 1.0))
    lawn_l = _layer(scene, "Lawn", (0.55, 0.70, 0.42))
    tree_l = _layer(scene, "Trees", (0.33, 0.52, 0.30))
    water_l = _layer(scene, "Water", (0.45, 0.64, 0.80))
    stack_layers = (_layer(scene, "Boxes", (0.93, 0.91, 0.87)),
                    _layer(scene, "Core", (0.78, 0.77, 0.74)),
                    _layer(scene, "Stairs", (0.78, 0.62, 0.46)),
                    _layer(scene, "Glass", (0.62, 0.78, 0.88)),
                    _layer(scene, "Window frames", (0.24, 0.25, 0.27)))

    block, street, n = 44.0, 14.0, 3
    span = n * block + (n + 1) * street
    scene.add(geo.make_box((0, 0, -0.4), span, span, 0.4),
              name="Streets", layer_id=street_l)
    buildings, walks, trees = [], [], []
    # a tree of size 1, standing on its base point
    tree_id = uuid.uuid4().hex[:8]
    scene.block_defs[tree_id] = {"name": "Tree", "shapes": [
        geo.make_cylinder((0, 0, 0), 0.25, 2.2),
        geo.make_sphere((0, 0, 3.8), 1.9)]}

    def tree(x, y, size):
        trees.append((x, y, size))

    corner = street + 2 * (block + street) + block / 2, street + block / 2
    kerb = 3.0
    # where the clipping plane will stand: through `on`, along `along`,
    # taking away what lies toward `away`
    r = math.radians(STACK["core_turn"])
    along = (math.cos(r), math.sin(r))
    away = (along[1], -along[0])
    on = (corner[0] + STACK["cut_offset"] * away[0],
          corner[1] + STACK["cut_offset"] * away[1], 0.0)
    for i in range(n):
        for j in range(n):
            x0 = street + i * (block + street)
            y0 = street + j * (block + street)
            # the block and the pavement round it, which leaves a
            # carriageway down the middle of each street
            walks.append(geo.make_box((x0 - kerb, y0 - kerb, 0),
                                      block + 2 * kerb, block + 2 * kerb,
                                      0.15))
            if (i, j) == (2, 0):
                continue
            if (i, j) == (1, 1):
                scene.add(geo.make_box((x0 + 3, y0 + 3, 0.15), block - 6,
                                       block - 6, 0.1),
                          name="Park", layer_id=lawn_l)
                scene.add(geo.make_cylinder((x0 + 27, y0 + 17, 0.15), 7,
                                            0.12),
                          name="Pond", layer_id=water_l)
                for _ in range(16):
                    while True:
                        tx = x0 + rnd.uniform(6, block - 6)
                        ty = y0 + rnd.uniform(6, block - 6)
                        if math.hypot(tx - x0 - 27, ty - y0 - 17) > 10:
                            break
                    tree(tx, ty, rnd.uniform(0.8, 1.25))
                continue
            if (i, j) == (2, 2):
                buildings.append(geo.make_box((x0 + 10, y0 + 10, 0.15), 22,
                                              22, 62))
                buildings.append(geo.make_box((x0 + 4, y0 + 4, 0.15), 36,
                                              36, 7))
                continue
            # a perimeter block: four wings round a courtyard, each its own
            # height
            d = 12.0
            wings = ((x0 + 2, y0 + 2, block - 4, d),
                     (x0 + 2, y0 + block - 2 - d, block - 4, d),
                     (x0 + 2, y0 + 2 + d, d, block - 4 - 2 * d),
                     (x0 + block - 2 - d, y0 + 2 + d, d, block - 4 - 2 * d))
            for wx, wy, ww, wd in wings:
                h = rnd.choice((12.5, 15.5, 18.5, 21.5))
                buildings.append(geo.make_box((wx, wy, 0.15), ww, wd, h))
            for _ in range(3):
                tree(x0 + rnd.uniform(18, block - 18),
                     y0 + rnd.uniform(18, block - 18), rnd.uniform(0.7, 1.0))
    # the two streets either side of the park are avenues: a row of trees
    # down the pavement on each side, along each block and stopping short
    # of the crossings
    for k in (1, 2):
        edge = street + k * (block + street)
        for x in (edge - street + kerb / 2, edge - kerb / 2):
            for j in range(n):
                y0 = street + j * (block + street)
                for t in range(5):
                    tree(x, y0 + 3 + t * (block - 6) / 4, 0.8)
    scene.add(geo.make_compound(walks), name="Pavement", layer_id=walk_l)
    scene.add(geo.make_compound(buildings), name="Buildings",
              layer_id=build_l)
    stack_ids = _stack(scene, geo, corner, stack_layers)
    shape = geo.make_compound(scene.block_defs[tree_id]["shapes"])
    # no tree the plane would cut in half
    trees = [(x, y, size) for x, y, size in trees
             if (x - on[0]) * away[0] + (y - on[1]) * away[1] < -2.5]
    for k, (x, y, size) in enumerate(trees, 1):
        placed = geo.translate(geo.scale(shape, (0, 0, 0), size),
                               (x, y, 0.15))
        inst = scene.add(placed, name=f"Tree {k:02d}", layer_id=tree_l)
        scene.update(inst.id, block_id=tree_id)

    # A sheet of the stacked boxes alone: a plan cut at sill height in the
    # second box, and a section along the stair, where the clipping plane
    # cuts.
    shown = set(stack_ids)
    others = [o.id for o in scene.all() if o.id not in shown]
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for oid in shown:
        b = geo.bbox(scene.get(oid).shape)
        lo = [min(a, v) for a, v in zip(lo, b[0])]
        hi = [max(a, v) for a, v in zip(hi, b[1])]
    target = [corner[0], corner[1], (lo[2] + hi[2]) / 2]
    plan_z = 0.15 + STACK["fh"] + STACK["slab"] + 1.2
    turn = STACK["core_turn"]
    lay = Layout(name="Plan and section", paper_w=420.0, paper_h=297.0)
    for x, w, az, el, cut in (
            (20, 190, -90.0, 89.9, plan_z - target[2]),
            (220, 180, turn - 90.0, 0.0, 0.0)):
        lay.details.append(DetailView(
            x=x, y=45, w=w, h=235, azimuth=math.radians(az),
            elevation=math.radians(el), target=list(target),
            scale_denom=0.25, display_mode="hidden", section_offset=cut,
            hidden_objects=list(others)))
    lay.title_block = {"template": "standard", "fields": {
        "project": "Example", "title": "Stacked boxes",
        "author": "Blackbyrd3D"}}
    scene.layouts.append(lay)

    # Made after the sheet, which keeps its own cuts. The plane stands in
    # front of the core, parallel to the stair, and takes away the ends of
    # the boxes that reach out toward the camera, in the perspective view
    # alone: the stack keeps its shape and the cut ends show inside.
    # Nothing else stands on that side of it but a few street trees. Its
    # frame stands on the ground beside them, in the plane of the cut, so
    # it shows without hiding the section.
    pts = []
    for s, z in ((-27.0, 0.6), (-19.0, 0.6), (-19.0, 7.0), (-27.0, 7.0)):
        pts.append((on[0] + s * along[0], on[1] + s * along[1], z))
    plane = geo.planar_face(geo.make_polyline(pts, closed=True))
    # the normal points at the half it takes away
    nrm = geo.face_normal(next(iter(geo.faces_of(plane))))
    if nrm[0] * away[0] + nrm[1] * away[1] < 0:
        plane = geo.mirror(plane, on, (*away, 0))
    clip_l = _layer(scene, "Section", (0.62, 0.42, 0.85))
    section = scene.add(plane, name="Section", layer_id=clip_l)
    scene.update(section.id, clip_plane={"enabled": True,
                                         "on_in": ["perspective"]})
    for detail in lay.details:
        detail.hidden_objects.append(section.id)


# Open data from swisstopo, swissSURFACE3D lidar and the SWISSIMAGE 10 cm
# orthophoto of the same square kilometre, in LV95 metres
SCAN_TILE = (2761, 1134)
SCAN_LAS = ("https://data.geo.admin.ch/ch.swisstopo.swisssurface3d/"
            "swisssurface3d_2020_2761-1134/"
            "swisssurface3d_2020_2761-1134_2056_5728.las.zip")
SCAN_ORTHO = ("https://data.geo.admin.ch/ch.swisstopo.swissimage-dop10/"
              "swissimage-dop10_2022_2761-1134/"
              "swissimage-dop10_2022_2761-1134_0.1_2056.tif")
# the church of Soglio and the village round it, every point the scan has
SCAN_CROP = ((2761625.0, 1134300.0), (2761775.0, 1134450.0))
SCAN_MAX_POINTS = 1_200_000
SCAN_CACHE = os.path.join(tempfile.gettempdir(), "byrd_example_data")


def _fetched(url):
    import urllib.request
    import zipfile
    os.makedirs(SCAN_CACHE, exist_ok=True)
    path = os.path.join(SCAN_CACHE, url.rsplit("/", 1)[1])
    if not os.path.exists(path):
        print(f"downloading {url}")
        urllib.request.urlretrieve(url, path + ".part")
        os.replace(path + ".part", path)
    if path.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.endswith(".las"))
            out = os.path.join(SCAN_CACHE, name)
            if not os.path.exists(out):
                z.extract(name, SCAN_CACHE)
        return out
    return path


def build_scan(scene, geo):
    """A lidar scan of a mountain village, coloured from the orthophoto,
    where swisstopo measured it: nearly three million metres from the
    origin."""
    import struct
    import numpy as np
    from PIL import Image
    from blackbyrd3d.core.pointcloud import PointCloudShape
    scene.units = "m"
    las = _fetched(SCAN_LAS)
    with open(las, "rb") as f:
        head = f.read(227)
    offset, = struct.unpack("<I", head[96:100])
    fmt = head[104] & 0x3F
    scale = struct.unpack("<3d", head[131:155])
    shift = struct.unpack("<3d", head[155:179])
    if fmt != 1:
        raise RuntimeError(f"expected LAS point format 1, got {fmt}")
    rec = np.dtype([("x", "<i4"), ("y", "<i4"), ("z", "<i4"),
                    ("intensity", "<u2"), ("flags", "u1"), ("cls", "u1"),
                    ("angle", "i1"), ("user", "u1"), ("source", "<u2"),
                    ("time", "<f8")])
    pts = np.memmap(las, rec, "r", offset=offset)
    x = pts["x"] * scale[0] + shift[0]
    y = pts["y"] * scale[1] + shift[1]
    (x0, y0), (x1, y1) = SCAN_CROP
    keep = (x >= x0) & (x < x1) & (y >= y0) & (y < y1) & (pts["cls"] != 7)
    idx = np.flatnonzero(keep)
    if len(idx) > SCAN_MAX_POINTS:
        idx = np.sort(np.random.default_rng(7).choice(
            idx, SCAN_MAX_POINTS, replace=False))
    xyz = np.column_stack((x[idx], y[idx],
                           pts["z"][idx] * scale[2] + shift[2]))

    Image.MAX_IMAGE_PIXELS = None
    ortho = Image.open(_fetched(SCAN_ORTHO))
    left, top = SCAN_TILE[0] * 1000.0, (SCAN_TILE[1] + 1) * 1000.0
    box = (int((x0 - left) * 10), int((top - y1) * 10),
           int((x1 - left) * 10), int((top - y0) * 10))
    img = np.asarray(ortho.crop(box).convert("RGB"))
    col = np.clip(((xyz[:, 0] - x0) * 10).astype(int), 0, img.shape[1] - 1)
    row = np.clip(((y1 - xyz[:, 1]) * 10).astype(int), 0, img.shape[0] - 1)
    rgb = img[row, col]
    cloud = PointCloudShape(xyz, rgb, provenance={
        "source": "swisstopo swissSURFACE3D 2020, SWISSIMAGE 10 cm 2022",
        "crs": "EPSG:2056"})
    scene.add(cloud, name="Soglio")


# azimuth and elevation in degrees, where the standard view will not do
CAMERAS = {"arm": (-62.0, 18.0), "quarter": (-40.0, 25.27),
           "scan": (-125.0, 22.0)}
# how much closer than Zoom Extents
ZOOM = {"arm": 0.68, "scan": 0.6}
# an exact frame where Zoom Extents will not do, for a parallel view: the
# left and right edge in view and the bottom edge; the height follows from
# the pane's shape
FRAME = {"flange": (-118.0, 292.0, -163.0)}
# the height the camera aims at instead of the middle of the bounds, so a
# tall part does not push the rest down the picture
AIM_Z = {}
# the point the camera aims at and how far it stands from it, for a view
# of one part of a larger model
FOCUS = {"quarter": ((146.04, 38.19, 13.87), 65.2)}
# shown without the construction grid
NO_GRID = {"flange", "arm", "quarter", "scan"}
# a second display mode shown right of a slanting cut through the
# screenshot, which runs from SPLIT_TOP to SPLIT_BOTTOM of the pane's width
SPLIT = {"quarter": "ghosted"}
SPLIT_TOP, SPLIT_BOTTOM = 0.71, 0.43
# the drawing pane's size in the screenshots
SHOT_SIZE = (1440, 900)

EXAMPLES = (
    ("flange", build_flange, "top", "shaded"),
    ("arm", build_arm, "perspective", "shaded"),
    ("quarter", build_quarter, "perspective", "plastercolor"),
    ("scan", build_scan, "perspective", "shaded"),
)


def _wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _png(img) -> bytes:
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def _shot(window):
    """The drawing alone, without the window's menus, panels and the
    labels and tabs that float over the pane."""
    from PySide6.QtGui import QCursor
    QCursor.setPos(window.screen().geometry().bottomRight())
    window.selection.clear()
    window.viewport.world_axes_visible = False
    window.viewport.update()
    _wait(400)
    return window.viewport.grabFramebuffer()


def _split_shot(window, name, img):
    """`img` with the viewport right of a slanting cut in the display
    mode SPLIT names: two modes in one picture."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor
    if name not in SPLIT:
        return img
    vp = window.viewport
    before = vp.display_mode
    vp.set_display_mode(SPLIT[name])
    _wait(1500)
    other = _shot(window)
    vp.set_display_mode(before)
    _wait(500)
    out = img.copy()
    out.setDevicePixelRatio(1.0)
    other.setDevicePixelRatio(1.0)
    w, h = out.width(), out.height()
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    top = QPointF(w * SPLIT_TOP, 0)
    bottom = QPointF(w * SPLIT_BOTTOM, h)
    right = QPainterPath(top)
    right.lineTo(w, 0)
    right.lineTo(w, h)
    right.lineTo(bottom)
    right.closeSubpath()
    p.setClipPath(right)
    p.drawImage(0, 0, other)
    p.setClipping(False)
    p.setPen(QPen(QColor(255, 255, 255, 200), 2 * img.devicePixelRatio()))
    p.drawLine(top, bottom)
    p.end()
    out.setDevicePixelRatio(img.devicePixelRatio())
    return out


def _sheet_shot(window, name):
    """The first sheet, when there is one."""
    if not window.scene.layouts:
        return
    window.switch_space(window.scene.layouts[0].id)
    _wait(2500)
    _shot(window).save(os.path.join(SHOTS_DIR, f"{name}-sheet.png"))
    window.switch_space("model")
    _wait(500)


def _centre(vp, scene, geo):
    """Aim the camera so that the drawing as seen lies in the middle of the
    pane: in perspective the middle of its bounds does not."""
    import numpy as np
    pts = np.array([p for o in scene.all() if o.kind == "solid"
                    for e in geo.edges_of(o.shape)
                    for p in geo.sample_curve(e, 6)])
    cam = vp.camera
    az, el = cam.azimuth, cam.elevation
    right = np.array([-math.sin(az), math.cos(az), 0.0])
    up = np.array([-math.sin(el) * math.cos(az),
                   -math.sin(el) * math.sin(az), math.cos(el)])
    w, h = vp.width(), vp.height()
    for _ in range(6):
        seen = np.asarray(cam.project(pts, w, h))[:, :2]
        x, y = (seen.min(axis=0) + seen.max(axis=0)) / 2
        size = 2 * cam.distance * math.tan(math.radians(cam.fov) / 2) / h
        cam.target[:] = (np.asarray(cam.target) + right * (x - w / 2) * size
                         - up * (y - h / 2) * size)
    vp.update()


def _icon_tiles():
    """The Assembly tools' icons for the README, each on a dark tile so
    that it reads on a light page as well."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter, QPixmap
    from blackbyrd3d.ui.icons import command_icon
    os.makedirs(ICONS_DIR, exist_ok=True)
    for name in ("mate", "hinge", "slider", "pose"):
        tile = QPixmap(128, 128)
        tile.fill(Qt.GlobalColor.transparent)
        p = QPainter(tile)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#26272b"))
        p.drawRoundedRect(QRectF(0, 0, 128, 128), 24, 24)
        command_icon(name).paint(p, 20, 20, 88, 88)
        p.end()
        tile.save(os.path.join(ICONS_DIR, f"{name}.png"))


def _joints_shot(window, name):
    """The whole window with the Joints panel and the Assembly tools, while
    Pose holds the stick."""
    from blackbyrd3d.core import geometry as geo
    from blackbyrd3d.commands.joint import light
    from blackbyrd3d.core import joints
    if name != "arm":
        return
    _icon_tiles()
    size = window.size()
    window.resize(1600, 900)
    window._set_toolbar_category_shown("assembly", True)
    window.show_joints()
    _wait(500)
    for dock in window._panel_docks:    # room for the joints' names
        dock.setMinimumWidth(330)
    _wait(300)
    window._set_lists_height(405)
    vp = window.viewport
    vp.world_axes_visible = True
    _wait(800)
    vp.zoom_extents()
    _wait(800)
    vp.camera.distance *= 0.88
    _centre(vp, window.scene, geo)
    window.run_command("pose")
    light(window.ctx, joints.find(window.scene, "Stick").id)
    _wait(800)
    window.grab().save(os.path.join(SHOTS_DIR, f"{name}-joints.png"))
    window.processor.cancel()
    window._set_toolbar_category_shown("assembly", False)
    for dock in window._panel_docks:
        dock.setMinimumWidth(0)
    window.resize(size)
    _wait(500)


def main():
    app = QApplication(sys.argv)
    import blackbyrd3d.commands  # noqa: F401
    from OCP.BRepTools import BRepTools
    from blackbyrd3d import fileio
    from blackbyrd3d.app import MainWindow
    from blackbyrd3d.core import geometry as geo
    from blackbyrd3d.ui import theme
    app.setStyleSheet(theme.stylesheet())

    os.makedirs(EXAMPLES_DIR, exist_ok=True)
    os.makedirs(SHOTS_DIR, exist_ok=True)
    window = MainWindow()
    window.resize(1440, 900)
    window.show()
    _wait(800)
    # grow the window until the drawing pane itself is SHOT_SIZE
    vp = window.viewport
    window.show_perspective_alone()
    _wait(300)
    window.resize(window.width() + SHOT_SIZE[0] - vp.width(),
                  window.height() + SHOT_SIZE[1] - vp.height())
    _wait(800)
    args = sys.argv[1:]
    shots_only = "--shots-only" in args
    reframe = "--reframe" in args
    only = args[args.index("--only") + 1] if "--only" in args else None
    for name, build, view, mode in EXAMPLES:
        if only and name != only:
            continue
        path = os.path.join(EXAMPLES_DIR, f"{name}.byrd")
        if shots_only:
            window.start_new("mm")
            fileio.import_file(window.scene, path, replace=True)
            window.scene.notify()
            window.show_perspective_alone()
            vp = window.viewport
            vp.set_view(view)           # its name; the camera comes after
            if not window.apply_view_settings():
                vp.set_view(view)
                vp.zoom_extents()
            _wait(1500)
            window.ctx.current_path = path
            window.mark_saved()
            _wait(300)
            _split_shot(window, name, _shot(window)).save(
                os.path.join(SHOTS_DIR, f"{name}.png"))
            _sheet_shot(window, name)
            _joints_shot(window, name)
            print(f"{name}: screenshot of {path}")
            continue
        window.start_new("mm")
        if reframe:
            # the drawing as someone left it; only its view is set again
            fileio.import_file(window.scene, path, replace=True)
        else:
            build(window.scene, geo)
        window.scene.notify()
        window.show_perspective_alone()
        vp = window.viewport
        vp.set_view(view)
        if name in CAMERAS:
            az, el = CAMERAS[name]
            vp.camera.azimuth = math.radians(az)
            vp.camera.elevation = math.radians(el)
        vp.set_display_mode(mode)
        if name in NO_GRID:
            vp.grid_visible = False
            vp.grid_axes_visible = False
        vp.zoom_extents()
        _wait(1500)
        land = getattr(vp, "land_flight", None)
        if land is not None:
            land()
        if name in ZOOM:
            vp.camera.distance *= ZOOM[name]
        if name == "arm":
            _centre(vp, window.scene, geo)
        if name in AIM_Z:
            vp.camera.target[2] = AIM_Z[name]
        if name in FOCUS:
            aim, dist = FOCUS[name]
            vp.camera.target[:] = aim
            vp.camera.distance = dist
        if name in FRAME:
            left, right, bottom = FRAME[name]
            half = (right - left) / 2 * vp.height() / max(vp.width(), 1)
            vp.camera.target[0] = (left + right) / 2
            vp.camera.target[1] = bottom + half
            vp.camera.distance = half / math.tan(
                math.radians(vp.camera.fov) / 2)
        vp.update()
        _wait(500)
        for obj in window.scene.all():      # not their triangles as well
            if obj.kind in ("solid", "surface"):
                BRepTools.Clean_s(obj.shape)
        thumb = vp.grabFramebuffer().scaled(
            512, 512, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
        window.store_view_settings()
        fileio.export_file(window.scene, path, thumbnail=_png(thumb))
        window.ctx.current_path = path
        window.mark_saved()
        _wait(300)
        _split_shot(window, name, _shot(window)).save(
                os.path.join(SHOTS_DIR, f"{name}.png"))
        _sheet_shot(window, name)
        _joints_shot(window, name)
        print(f"{name}: {len(window.scene.all())} objects -> {path}")
    window.close()


if __name__ == "__main__":
    main()
