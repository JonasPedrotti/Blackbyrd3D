"""Makes the Blackbyrd3D video. From the repository root:

    .venv/Scripts/python packaging/video/make_video.py out.mp4

Names of scenes after it film only those, as in "out.mp4 arm scan".
"""

from __future__ import annotations

import math
import os
import sys

import numpy as np
from PySide6.QtCore import QPoint, QPointF, Qt

from studio import Studio, polar

COLOUR = (0.36, 0.56, 0.66)         # the part's, for Plaster Color to show


def modelling(s: Studio):
    """A flanged hub from an empty window, typed and clicked."""
    layers = s.window.scene.layers
    layers.set_color(layers.find_by_name("Default").id, COLOUR)
    s.window.scene.notify()
    cam = s.vp.camera
    cam.target[:] = (0, 0, 16)
    cam.distance = 265
    cam.azimuth, cam.elevation = math.radians(-60), math.radians(32)
    s.vp.update()
    s.settle(0.5)
    near = math.degrees(cam.azimuth)

    s.intro()
    s.wait(0.3)
    s.say("Type what you know")
    s.type("circle", per_key=4)
    s.click((0, 0, 0), 0.5)
    s.move((60, 0, 0), 0.4)                 # along the red axis
    s.type("60")
    s.unsay()

    s.pace = 1
    s.click(polar(60, near + 20), 0.3)
    # above the middle first, or the preview would start out downwards
    s.move((3, 0, 8), 0.4)
    s.type("extrude")
    s.move((3, 0, 20), 0.4)
    s.type("12")

    s.type("cylinder")
    s.type("0,0", per_key=1, hold=0.1)
    s.type("30", hold=0.1)
    s.move(s.at((20, 0, 60)), 0.4)
    s.type("45")

    s.type("booleanunion")
    s.click(polar(52, near, 12), 0.35)
    s.click((0, 0, 45), 0.35)
    s.enter()

    s.type("cylinder")
    s.type("39,22.5", per_key=1, hold=0.1)
    s.type("5", hold=0.1)
    s.type("45", hold=0.1)
    s.type("arraypolar")
    s.click(polar(45, 30, 45), 0.35)
    s.enter()
    s.type("0,0", per_key=1, hold=0.1)
    s.type("6", hold=0.3)
    s.enter()
    s.type("cylinder")
    s.type("0,0", per_key=1, hold=0.1)
    s.type("18", hold=0.1)
    s.type("60", hold=0.1)

    s.type("booleandifference")
    s.click(polar(57, near - 8, 12), 0.35)
    s.enter()
    s.window.processor.set_option("DeleteInput", "Yes")
    # a box round the bolts and the bore; the flange reaches out of it
    seen = [s.at(polar(51, a, z)) for a in range(0, 360, 10)
            for z in (0, 45)] + [s.at(polar(18, a, 60))
                                 for a in range(0, 360, 10)]
    xs, ys = [p.x() for p in seen], [p.y() for p in seen]
    s.drag([QPointF(min(xs), min(ys) - 12), QPointF(max(xs), max(ys) + 4)],
           0.7, reach=0.4)
    s.wait(0.3)
    s.enter()
    s.click(polar(100, near - 60), 0.4)

    s.type("filletedge")
    s.click(polar(30, near + 10, 12), 0.4)
    s.enter()
    s.type("6")
    s.wait(0.5)
    solids = [o.name for o in s.window.scene.all() if o.kind == "solid"]
    if len(solids) != 1:
        raise RuntimeError(f"A click missed, these are left: {solids}")


DISPLAY_KEYS = (("F5", "Wireframe"), ("F6", "Ghosted"), ("F7", "Shaded"),
                ("F8", "Plaster"), ("F9", "Plaster Color"))


def display_modes(s: Studio):
    """The same part in one look after the other, turning slowly."""
    s.say("See it your way", 0.3)
    s.move(polar(130, math.degrees(s.vp.camera.azimuth) + 35), 0.4)
    s.turn = -0.8
    s.caps = DISPLAY_KEYS
    s.wait(0.3)
    for key, what in DISPLAY_KEYS:
        s.press(key)
        s.wait(0.65)
        if s.vp.display_mode != what.lower().replace(" ", ""):
            raise RuntimeError(f"{key} showed {s.vp.display_mode}")
    s.turn, s.caps, s.lit = 0.0, (), ""
    s.unsay()


def sheet(s: Studio):
    """A drawing of it: two details are there, the third is drawn, then
    dimensions, a scale bar and the title block."""
    from blackbyrd3d.core import layout
    s.window.run_command("layout")
    for text in ("New", "Flanged hub", "A3", "Landscape"):
        s.window.processor.provide_text(text)
    s.settle(0.5)
    s.window.viewport.layout_view.fit()
    # side by side, out to the margin of the sheet, 10 mm in
    for texts in (("scale", "1:1", "10,287", "200,127"),
                  ("view", "front", "10,127", "200,10")):
        s.window.run_command("detail")
        for text in texts:
            s.window.processor.provide_text(text)
    s.settle(0.5)
    made = [(d.x, d.y, d.w, d.h, d.scale_denom)
            for d in s.vp.layout_view.layout.details]
    if made != [(10, 127, 190, 160, 1), (10, 10, 190, 117, 1)]:
        raise RuntimeError(f"The details came out as {made}")

    s.window.run_command("detail")
    for text in ("view", "perspective", "fit"):
        s.window.processor.provide_text(text)
    s.settle(0.2)
    s.say("From model to sheet", 0.3)
    s.click(s.on_paper(200, 287), 0.35)
    s.click(s.on_paper(410, 42), 0.6)
    s.unsay()
    s.double_click(s.on_paper(305, 170), 0.4)
    s.type("detailmode", hold=0.1)
    s.type("shaded", hold=0.1)
    s.click(s.on_paper(300, 25), 0.3)

    s.type("dimdiameter", hold=0.1)
    s.click(s.on_paper(105, 207), 0.4)
    s.click(s.on_paper(135, 207), 0.4)
    s.type("dim", hold=0.1)
    s.click(s.on_paper(45, 46), 0.4)
    s.click(s.on_paper(165, 46), 0.4)
    s.click(s.on_paper(165, 30), 0.6)
    plain = layout.ScaleBar.__init__

    def larger(bar, *args, **kw):
        plain(bar, *args, **kw)
        bar.divisions, bar.height, bar.text_height = 10, 4.0, 4.0

    layout.ScaleBar.__init__ = larger
    s.type("scalebar", hold=0.1)
    s.click(s.on_paper(208, 18), 0.4)
    layout.ScaleBar.__init__ = plain
    s.move(s.on_paper(435, 60), 0.4)        # off what is typed next
    s.type("titleblock", hold=0.1)
    s.type("Blackbyrd3D", hold=0.1)
    s.type("Flanged hub", hold=0.1)
    s.type("Byrdie", hold=0.1)
    s.click(s.on_paper(435, 150), 0.5)
    s.wait(2.6)


def mates(s: Studio):
    """Screws into the holes of the hub, with one mate."""
    from blackbyrd3d.core import geometry as geo
    s.fade_out(0.4)
    s.keys_alpha = 0.0
    s.window.switch_space("model")
    s.window.show_perspective_alone()
    s.settle(0.8)
    s.vp = s.hand_on = s.window.viewport
    s.vp.set_display_mode("shaded")
    cam = s.vp.camera
    cam.target[:] = (8, -8, 14)
    cam.distance = 265
    cam.azimuth, cam.elevation = math.radians(-60), math.radians(32)
    at = polar(92, -42)
    back = (0, 1, 0)                        # it lies, its head to the back
    rim = (at[0], at[1] + 16, 8.5)
    screw = geo.boolean_union(
        geo.make_cylinder((at[0], at[1], 8.5), 4.8, 16, back),
        geo.make_cylinder(rim, 8.5, 6, back))
    s.window.scene.add(screw, name="Screw").color = (0.90, 0.74, 0.40)
    s.window.scene.notify()
    s.settle(0.5)
    s.fade_in()
    s.say("Put it together", 0.3)
    s.type("mate", per_key=3)
    s.window.processor.set_option("Copy", "Yes")
    near = math.degrees(cam.azimuth)
    s.click((rim[0], rim[1], 17), 0.5)
    before = len(s.window.scene.all())
    for degrees in (210, 270, 330, 30):
        hole, side = polar(45, degrees, 12), polar(5, near + 180)
        s.click((hole[0] + side[0], hole[1] + side[1], 12), 0.3)
    s.enter()
    got = len(s.window.scene.all()) - before
    if got != 4:
        raise RuntimeError(f"{got} screws in 4 holes")
    for o in s.window.scene.all()[-4:]:
        low, high = (p[2] for p in o.bbox())
        if abs(low + 4) > 0.01 or abs(high - 18) > 0.01:
            raise RuntimeError(f"A screw stands from {low} to {high}")
    s.unsay()
    s.wait(1.0)


def arm(s: Studio):
    """Pose: an excavator arm, pulled by its parts, the rams following."""
    from blackbyrd3d.core import joints
    s.open("arm.byrd")
    w = s.window
    w.show_joints()
    w._set_lists_height(405)
    s.vp.set_display_mode("shaded")
    s.vp.zoom_extents()
    s.settle(1.5)
    cam = s.vp.camera
    cam.target[:] = (2500, 0, 1900)
    cam.distance *= 0.95
    cam.azimuth, cam.elevation = math.radians(-68), math.radians(14)
    s.settle(0.5)
    s.fade_in()
    s.say("Set it in motion", 0.3)
    s.type("pose", per_key=3)
    home = {j.name: j.value() for j in w.scene.joints}

    def joint(name):
        return joints.find(w.scene, name)

    def turned(p, name, degrees):
        o, a = (np.asarray(v, float) for v in joint(name).axis_now())
        a /= np.linalg.norm(a)
        r, t = np.asarray(p, float) - o, math.radians(degrees)
        return o + (r * math.cos(t) + np.cross(a, r) * math.sin(t)
                    + a * np.dot(a, r) * (1 - math.cos(t)))

    def pull(p, name, degrees, seconds):
        was = joint(name).value()
        s.drag([turned(p, name, degrees * i / 8) for i in range(9)], seconds,
               reach=0.3)
        went = joint(name).value() - was
        if abs(went) < abs(degrees) / 3:
            raise RuntimeError(f"{name} hardly moved")

    def now(p, *names):
        """Where a point of the drawing is, after what has moved so far."""
        for name in names:
            p = turned(p, name, joint(name).value() - home[name])
        return p

    pull((2260, -172, 2520), "Boom", 14, 0.9)
    pull(now((5200, -448, 700), "Boom"), "Bucket", 45, 0.8)
    pull((300, -403, 600), "Slew", 12, 0.8)
    s.enter()
    s.unsay()
    s.wait(0.8)


# points of the scan: corners of the tower's walls, its foot and its eaves
WALLS = ((2761678.81, 1134324.79, 1081.96), (2761691.09, 1134323.40, 1091.90),
         (2761692.34, 1134335.40, 1095.25))
FOOT = (2761690.51, 1134322.18, 1076.44)
EAVES = (2761691.38, 1134322.77, 1097.49)
VIEW_KEYS = (("F1", "Top"), ("F2", "Front"), ("F4", "Perspective"))


def scan(s: Studio):
    """A tower drawn on a lidar scan, its corners caught from the points."""
    s.open("scan.byrd")
    s.window._lists_title.show_page(0)
    s.window._set_lists_height(210)
    scene = s.window.scene
    for o in list(scene.all()):             # the tower is drawn again here
        if o.kind != "pointcloud":
            scene.remove(o.id)
    scene.notify()
    s.vp.grid_visible = False
    cam = s.vp.camera
    cam.target[:] = (2761690, 1134350, 1085)
    cam.distance = 215
    cam.azimuth, cam.elevation = math.radians(-140), math.radians(30)
    s.settle(1.5)
    s.fade_in()
    s.say("Draw on real places", 0.3)
    s.turn = 0.35
    s.wait(1.6)
    s.turn = 0.0
    start = (cam.target.copy(), cam.distance, cam.elevation)
    for i in range(1, 37):                  # up to the tower
        k = (i / 36) ** 2 * (3 - 2 * i / 36)
        cam.target[:] = start[0] + (
            np.array((2761686, 1134330, 1088.5)) - start[0]) * k
        cam.distance = start[1] + (72 - start[1]) * k
        cam.elevation = start[2] + (math.radians(34) - start[2]) * k
        s.vp.update()
        s.frame()
    s.unsay()
    s.caps = VIEW_KEYS
    s.wait(0.3)
    s.press("F1")
    s.wait(1.2)
    s.caps, s.lit = (), ""
    s.press_button(s.window.osnap_bar._project)
    s.type("rectangle", per_key=2)
    s.type("3point", per_key=2)
    for corner in WALLS:
        s.click(corner, 0.5)
    a, b = (np.array(p) for p in WALLS[:2])
    s.click(tuple((a + b) / 2), 0.4)
    s.press_button(s.window.osnap_bar._project)
    s.caps = VIEW_KEYS
    s.wait(0.3)
    s.press("F2")
    s.wait(1.0)
    s.caps, s.lit = (), ""
    # the pointer is in place before each command: over the cloud its
    # preview would jump from point to point
    s.move(FOOT, 0.6)
    s.type("setpt", per_key=3)
    s.move(FOOT, 0.1)
    s.wait(0.4)
    s.click()
    s.wait(0.3)
    s.caps = VIEW_KEYS
    s.press("F4")
    s.wait(1.0)
    s.caps, s.lit = (), ""
    curve = next(o for o in scene.all() if o.kind == "curve")
    s.click((*((a + b) / 2)[:2], curve.bbox()[0][2]), 0.5)
    s.move(EAVES, 0.5)
    s.type("extrude", per_key=2)
    s.move(EAVES, 0.1)
    s.wait(0.4)
    s.click()
    solids = [o for o in scene.all() if o.kind == "solid"]
    if len(solids) != 1:
        raise RuntimeError(f"{len(solids)} towers instead of one")
    low, high = (p[2] for p in solids[0].bbox())
    if abs(low - FOOT[2]) > 0.5 or abs(high - EAVES[2]) > 0.5:
        raise RuntimeError(f"The tower stands from {low} to {high}")
    s.move(QPointF(s.mouse.x() + 300, s.mouse.y()), 0.4)
    s.wait(1.2)


def wyrm(s: Studio):
    """The terrain graph: a wire pulled, a slider dragged."""
    s.fade_out(0.4)
    s.keys_alpha = 0.0
    w = s.window
    w.start_new("m")
    w.show_perspective_alone()
    s.vp = s.hand_on = w.viewport
    s.open("example_file.wyrm")
    dock, editor = w._wyrm_dock, w.wyrm
    dock.setFloating(False)
    w.resizeDocks([dock], [355], Qt.Orientation.Vertical)
    s.settle(1.0)
    canvas, nodes = editor.canvas, editor.canvas.node_items
    height, every = nodes["467d9b9d"], nodes["da613130"]

    def on_rail(item, t):
        x0, x1 = item._rail()
        return item.mapToScene(QPointF(
            x0 + (x1 - x0) * t, item.boundingRect().center().y()))

    def on_canvas(at):
        return QPointF(canvas.viewport().mapTo(
            w, QPoint(canvas.mapFromScene(at))))

    # room for the terrain to grow: 120 m square, up to 60 m high
    cam = s.vp.camera
    cam.target[:] = (13, -11, 20)
    cam.distance = 185
    cam.azimuth, cam.elevation = math.radians(-40), math.radians(26)
    wire = ("63e0953a", "G", "ab3d9bcd", "P")
    editor.remove_wire(*wire)
    for name in (wire[0], "ade6e0c8"):      # points that would hide the land
        nodes[name].node.preview = False
    editor.changed()
    canvas.resetTransform()
    canvas.scale(0.72, 0.72)
    canvas.centerOn(QPointF(20, 870))
    s.settle(1.0)
    s.fade_in()
    s.say("Or let a graph draw it", 0.3)
    s.wait(0.6)
    s.hand_on = canvas.viewport()
    ends = [nodes[wire[0]].port("G", True), nodes[wire[2]].port("P", False)]
    s.drag([on_canvas(e.scenePos()) for e in ends], 1.0)
    if editor.graph.wire_between(*wire) is None:
        raise RuntimeError("The wire did not hold")
    s.unsay()
    s.wait(0.6)
    s.drag([on_canvas(on_rail(height, t)) for t in (0, 0.53)], 2.5)
    s.wait(0.3)
    s.drag([on_canvas(on_rail(every, t)) for t in (4 / 49, 1 / 49)], 1.2)
    s.hand_on = s.vp
    s.wait(0.8)


SCENES = (modelling, display_modes, sheet, mates, arm, scan, wyrm)


def main():
    s = Studio(sys.argv[1] if len(sys.argv) > 1 else "blackbyrd3d.mp4")
    only = sys.argv[2:]
    for scene in SCENES:
        if not only or scene.__name__ in only:
            scene(s)
    if not only:
        s.fade_out()
        s.logo()
    s.close()
    os._exit(0)      # the window would ask about the unsaved model


if __name__ == "__main__":
    main()
