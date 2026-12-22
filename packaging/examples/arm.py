"""The excavator arm of the examples: boom, stick and bucket on a slewing
console, moved by its hydraulic cylinders through joints."""

from __future__ import annotations

import math
import os

import numpy as np

Y = (0.0, 1.0, 0.0)
# millimetres: the pins of the boom and the stick apart, and how far they
# lean from level as the arm is drawn
BOOM, STICK = 3900.0, 2000.0
BOOM_AT, STICK_AT = 27.0, -45.0
FOOT = np.array([0.0, 850.0])           # the boom's pin on the console


class _Frame:
    """A part's own plane: x along the part, y square to it."""

    def __init__(self, origin, degrees):
        a = math.radians(degrees)
        self.o = np.asarray(origin, float)
        self.x = np.array([math.cos(a), math.sin(a)])
        self.y = np.array([-self.x[1], self.x[0]])

    def __call__(self, x, y):
        return self.o + x * self.x + y * self.y


def _offset(corners, by):
    """(x, y, radius) corners with every side moved out by its distance,
    in by a negative one. The corners run clockwise."""
    pts = [np.array(c[:2], float) for c in corners]
    n = len(pts)
    sides = []
    for i in range(n):
        d = pts[(i + 1) % n] - pts[i]
        d /= np.linalg.norm(d)
        out = np.array([-d[1], d[0]])
        sides.append((pts[i] + out * by[i], d))
    made = []
    for i in range(n):
        (p, d), (q, e) = sides[i - 1], sides[i]
        t = np.linalg.solve(np.array([d, -e]).T, q - p)[0]
        turn = d[0] * e[1] - d[1] * e[0]
        grow = (by[i - 1] + by[i]) / 2 * (1 if turn < 0 else -1)
        made.append((*(p + t * d), max(corners[i][2] + grow, 0.0)))
    return made


class _Maker:
    def __init__(self, scene, geo, layer):
        self.scene, self.geo, self.layer = scene, geo, layer

    # -- shapes, all of them square to the arm's plane --

    def plate(self, at, corners, y0, y1):
        """A plate from `y0` to `y1` with rounded (x, y, radius) corners."""
        geo, n = self.geo, len(corners)
        pts = [np.array(c[:2], float) for c in corners]
        runs, taken = [], [0.0] * n
        for i, c in enumerate(corners):
            a = pts[i - 1] - pts[i]
            b = pts[(i + 1) % n] - pts[i]
            a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
            half = math.acos(float(np.clip(a @ b, -1, 1))) / 2
            if c[2] < 0.5:
                runs.append((pts[i],))
                continue
            t = taken[i] = c[2] / math.tan(half)
            mid = (a + b) / np.linalg.norm(a + b)
            runs.append((pts[i] + a * t,
                         pts[i] + mid * (c[2] / math.sin(half) - c[2]),
                         pts[i] + b * t))

        for i in range(n):
            room = np.linalg.norm(pts[i] - pts[i - 1])
            if taken[i] + taken[i - 1] > room + 1e-6:
                raise ValueError(f"corners {i - 1} and {i} do not fit: "
                                 f"{taken[i - 1]:.0f} + {taken[i]:.0f} in "
                                 f"{room:.0f}")

        def up(p):
            x, z = at(*p)
            return (float(x), y0, float(z))
        curves = []
        for i, run in enumerate(runs):
            if len(run) == 3:
                curves.append(geo.make_arc_3pt(*map(up, run)))
            after = runs[(i + 1) % n][0]
            if np.linalg.norm(after - run[-1]) > 1e-6:
                curves.append(geo.make_line(up(run[-1]), up(after)))
        return geo.extrude(geo.join_curves(curves), Y, y1 - y0, cap=True)

    def disc(self, p, r, y0, y1):
        return self.geo.make_cylinder((float(p[0]), y0, float(p[1])), r,
                                      y1 - y0, Y)

    def strap(self, p, q, r, s, y0, y1):
        """A flat link round two pins, `r` about the first and `s` about the
        second."""
        p, q = np.asarray(p, float), np.asarray(q, float)
        d = float(np.linalg.norm(q - p))
        at = _Frame(p, math.degrees(math.atan2(*(q - p)[::-1])))
        a = math.asin((r - s) / d)
        c, n = math.cos(a), math.sin(a)
        body = self.plate(at, [(r * n, r * c, 0), (d + s * n, s * c, 0),
                               (d + s * n, -s * c, 0), (r * n, -r * c, 0)],
                          y0, y1)
        return self.join(body, self.disc(p, r, y0, y1),
                         self.disc(q, s, y0, y1))

    def join(self, *shapes):
        out = shapes[0]
        for s in shapes[1:]:
            out = self.geo.boolean_union(out, s)
        return out

    def cut(self, shape, *tools):
        for t in tools:
            shape = self.geo.boolean_difference(shape, t)
        return shape

    def both(self, make):
        """What `make(sign)` gives on either side of the arm."""
        return [make(1), make(-1)]

    # -- what goes into the drawing --

    def add(self, shape, name, layer, group, **fields):
        shape = self.geo.unify_same_domain(shape)
        obj = self.scene.add(shape, name=name, layer_id=self.layer[layer])
        self.scene.update(obj.id, group_id=group, **fields)
        return self.scene.get(obj.id)

    def pin(self, p, r, half, group, name, centre=0.0):
        """A pin with a collar at each end, each held by a bolt."""
        parts = [self.disc(p, r, centre - half, centre + half)]
        for s in (1, -1):
            end = centre + s * half
            parts.append(self.disc(p, r * 1.45, *sorted((end, end + 14 * s))))
            parts.append(self.disc(p, r * 0.5, *sorted(
                (end + 14 * s, end + 24 * s))))
        return self.add(self.join(*parts), name, "Pins", group)


def _slanted(p, y):
    return (float(p[0]), float(y), float(p[1]))


def _logo(geo):
    """The outlines of logo.dxf as (mark, lettering), two lists of closed
    curves."""
    from blackbyrd3d import fileio
    from blackbyrd3d.core.scene import Scene
    drawn = Scene()
    fileio.import_file(drawn, os.path.join(os.path.dirname(__file__),
                                           "logo.dxf"), replace=True)
    left = [(o.shape, *geo.curve_endpoints(o.shape)) for o in drawn.all()]
    loops = []
    while left:
        shape, start, end = left.pop(0)
        run = [shape]
        while math.dist(start, end) > 1e-3:
            gap, i, e = min((math.dist(end, c[e]), i, e)
                            for i, c in enumerate(left) for e in (1, 2))
            if gap > 1e-3:
                raise ValueError("an outline of the logo is open")
            shape, *ends = left.pop(i)
            run.append(shape)
            end = ends[2 - e]
        loops.append(geo.join_curves(run))
    spans = [_box(geo, [c]) for c in loops]
    foot = max(spans, key=lambda b: b[1][0] - b[0][0])[0][1]  # of the ring
    return ([c for c, b in zip(loops, spans) if b[0][1] >= foot],
            [c for c, b in zip(loops, spans) if b[0][1] < foot])


def _box(geo, curves):
    boxes = [geo.bbox(c) for c in curves]
    return (np.min([b[0] for b in boxes], axis=0),
            np.max([b[1] for b in boxes], axis=0))


def build(scene, geo, layer):
    """Draw the arm and join it. `layer` maps the names Structure, Console,
    Bucket, Teeth, Cylinders, Rods, Pins and Logo to layer ids."""
    from blackbyrd3d.core import joints
    m = _Maker(scene, geo, layer)
    ground = _Frame(FOOT, 0.0)
    boom = _Frame(FOOT, BOOM_AT)
    knee = boom(BOOM, 0)
    stick = _Frame(knee, STICK_AT)
    wrist = stick(STICK, 0)

    ram_foot = ground(520, -230)
    boom_eye = boom(1850, 820)
    stick_foot, stick_eye = boom(1400, 1390), stick(-580, 225)
    bucket_foot = stick(60, 440)
    rock, meet = stick(1590, 10), stick(1550, 500)
    ear = stick(STICK + 110, 330)

    # -- the console on its slewing ring --
    def bolts(r, n, size, z0, z1, off=0.0):
        return [geo.make_cylinder((r * math.cos(a), r * math.sin(a), z0),
                                  size, z1 - z0)
                for a in (2 * math.pi * (i + off) / n for i in range(n))]
    ring = m.join(geo.make_cylinder((0, 0, 0), 760, 45),
                  geo.make_cylinder((0, 0, 45), 560, 75))
    base = m.add(ring, "Slewing ring", "Console", "base")
    for i, b in enumerate(bolts(660, 24, 24, 45, 70)):
        m.add(b, f"Ring bolt {i + 1}", "Pins", "base")
    deck = m.join(geo.make_cylinder((0, 0, 124), 600, 46),
                  m.plate(ground, [(150, -680, 0), (720, -680, 20),
                                   (720, -726, 0), (150, -726, 0)],
                          -420, 420))
    cheeks = [(-430, -681, 0), (-150, 110, 190), (150, 110, 190),
              (640, -120, 110), (680, -681, 0)]
    for s in (1, -1):
        y0, y1 = sorted((s * 197, s * 232))
        deck = m.join(deck, m.plate(ground, cheeks, y0, y1),
                      m.disc((0, FOOT[1]), 135, *sorted((s * 197, s * 252))))
        y0, y1 = sorted((s * 373, s * 403))
        deck = m.join(deck, m.plate(
            ground, [(330, -681, 0), (440, -130, 100), (610, -130, 100),
                     (700, -681, 0)], y0, y1))
    for x in (-300, 200):                        # ribs between the cheeks
        deck = m.join(deck, geo.make_box((x, -198, 169), 30, 396, 260))
    deck = m.cut(deck, m.disc((0, FOOT[1]), 62, -600, 600),
                 m.disc(ram_foot, 46, -600, 600))
    console = m.add(deck, "Console", "Console", "console")
    for i, b in enumerate(bolts(520, 16, 18, 170, 190, 0.5)):
        x, y, _z = geo.centroid(b)
        if not (abs(y) < 275 or (x > 280 and 320 < abs(y) < 440)):
            m.add(b, f"Deck bolt {i + 1}", "Pins", "console")
    m.pin(FOOT, 62, 256, "console", "Boom pin")
    for s in (1, -1):
        m.pin(ram_foot, 46, 102, "console", "Ram pin", s * 303)

    # -- welded box sections: webs, and cover plates standing proud --
    def box(at, corners, web, lip, thick=16.0):
        n = len(corners)
        inner = _offset(corners, [-thick] * n)
        band = m.cut(m.plate(at, corners, -lip, lip),
                     m.plate(at, inner, -lip - 1, lip + 1))
        return m.join(m.plate(at, inner, -web, web), band)

    outline = [(-135, 100, 130), (1720, 1200, 800), (4020, 115, 125),
               (4020, -130, 95), (1760, 560, 600), (110, -150, 130)]
    body = box(boom, outline, 168, 184)
    body = m.cut(body, m.disc(knee, 530, -135, 135))
    for s in (1, -1):
        body = m.join(
            body, m.disc(boom(0, 0), 118, *sorted((s * 150, s * 194))),
            m.disc(knee, 120, *sorted((s * 137, s * 208))),
            m.disc(boom_eye, 135, *sorted((s * 150, s * 214))),
            m.plate(boom, [(1090, 800, 0), (1310, 1475, 85),
                           (1480, 1475, 85), (1640, 1000, 0)],
                    *sorted((s * 72, s * 102))))
    body = m.cut(body, m.disc(boom(0, 0), 62, -300, 300),
                 m.disc(knee, 58, -300, 300),
                 m.disc(boom_eye, 46, -300, 300),
                 m.disc(stick_foot, 45, -300, 300))
    boom_part = m.add(body, "Boom", "Structure", "boom")

    # -- the logo on both flanks, to be read from either side --
    lean = BOOM_AT - 22.0
    for curves, name, p, wide in zip(_logo(geo), ("Logo", "Lettering"),
                                     (boom(2235, 680), boom(2777, 463)),
                                     (320.0, 760.0)):
        lo, hi = _box(geo, curves)
        size = wide / (hi[0] - lo[0])
        flat = geo.make_compound(geo.extrude_profiles(
            curves, (0, 0, 1), 4.0 / size, cap=True))
        for s in (1, -1):
            right = -s * _Frame((0, 0), lean).x
            up = _Frame((0, 0), lean).y
            place = np.eye(4)
            place[:3, 0] = size * right[0], 0, size * right[1]
            place[:3, 1] = size * up[0], 0, size * up[1]
            place[:3, 2] = 0, s * size, 0
            place[:3, 3] = (p[0], s * 168, p[1]) - place[:3, :3] @ (
                (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 0)
            m.add(geo.apply_matrix(flat, place), name, "Logo", "boom")
    m.pin(knee, 58, 212, "boom", "Stick pin")
    m.pin(boom_eye, 46, 362, "boom", "Ram eye pin")
    m.pin(stick_foot, 45, 106, "boom", "Ram foot pin")

    body = box(stick, [(-695, 335, 105), (140, 330, 300), (2095, 95, 92),
                       (2095, -95, 92), (0, -225, 260), (-695, 110, 105)],
               112, 128)
    for s in (1, -1):
        body = m.join(
            body, m.disc(knee, 135, *sorted((s * 100, s * 133))),
            m.disc(wrist, 88, *sorted((s * 100, s * 160))),
            m.disc(rock, 80, *sorted((s * 100, s * 133))),
            m.plate(stick, [(-150, 250, 0), (-30, 535, 85), (150, 535, 85),
                            (270, 230, 0)], *sorted((s * 62, s * 90))))
    # the fork its own ram's eye goes into
    body = m.cut(body, m.plate(stick, [(-760, 420, 0), (-440, 420, 0),
                                       (-440, 40, 60), (-760, 40, 0)],
                               -62, 62),
                 m.disc(knee, 58, -300, 300), m.disc(wrist, 50, -300, 300),
                 m.disc(rock, 42, -300, 300),
                 m.disc(stick_eye, 45, -300, 300),
                 m.disc(bucket_foot, 42, -300, 300))
    stick_part = m.add(body, "Stick", "Structure", "stick")
    m.pin(stick_eye, 45, 132, "stick", "Ram eye pin")
    m.pin(bucket_foot, 42, 94, "stick", "Ram foot pin")
    m.pin(rock, 42, 166, "stick", "Rocker pin")

    # -- the linkage that turns the bucket --
    rockers = [m.add(m.cut(m.strap(rock, meet, 82, 78, *sorted(
        (s * 136, s * 162))), m.disc(rock, 42, -300, 300),
        m.disc(meet, 42, -300, 300)), "Rocker", "Structure", "rocker")
        for s in (1, -1)]
    m.pin(meet, 42, 166, "rocker", "Linkage pin")
    links = [m.add(m.cut(m.strap(meet, ear, 78, 78, *sorted(
        (s * 98, s * 130))), m.disc(meet, 42, -300, 300),
        m.disc(ear, 42, -300, 300)), "Link", "Structure", "link")
        for s in (1, -1)]

    # -- the bucket --
    shell = [(45, -270, 0), (235, 455, 170), (800, 360, 260),
             (1030, -60, 330), (900, -640, 0)]
    claw = _Frame(wrist, STICK_AT)
    t = 24.0
    hollow = _offset(shell, [-t, -t, -t, -t, 200.0])
    body = m.cut(m.plate(claw, shell, -430, 430),
                 m.plate(claw, hollow, -404, 404))
    # wear strips round the back
    strip = _offset(shell, [0.0, 14.0, 14.0, 14.0, -30.0])
    for y in (-340, -113, 113, 340):
        body = m.join(body, m.cut(
            m.plate(claw, strip, y - 32, y + 32),
            m.plate(claw, _offset(shell, [5.0, -4.0, -4.0, -4.0, 300.0]),
                    y - 33, y + 33)))
    for s in (1, -1):
        body = m.join(
            body, m.plate(claw, [(-92, -80, 80), (28, 425, 88),
                                 (205, 425, 88), (262, 420, 0),
                                 (90, -150, 0), (10, -150, 60)],
                          *sorted((s * 168, s * 202))),
            m.disc(wrist, 92, *sorted((s * 168, s * 218))),
            m.disc(ear, 78, *sorted((s * 136, s * 218))),
            m.plate(claw, [(45, -270, 0), (115, -215, 0), (960, -520, 60),
                           (900, -640, 0)], *sorted((s * 429, s * 448))))
    body = m.cut(body, m.disc(wrist, 50, -300, 300),
                 m.disc(ear, 42, -300, 300))
    bucket = m.add(body, "Bucket", "Bucket", "bucket")
    m.pin(wrist, 50, 222, "bucket", "Bucket pin")
    m.pin(ear, 42, 222, "bucket", "Link pin")
    # the cutting edge and its teeth, along the floor
    tip = np.array(shell[-1][:2])
    way = tip - np.array(shell[-2][:2])
    floor = _Frame(claw(*tip), STICK_AT + math.degrees(
        math.atan2(way[1], way[0])))
    blade = m.plate(floor, [(-190, 0, 0), (-190, 22, 0), (20, 22, 0),
                            (45, 0, 0)], -452, 452)
    m.add(blade, "Cutting edge", "Teeth", "bucket")
    for i, y in enumerate((-400, -200, 0, 200, 400)):
        tooth = m.plate(floor, [(-120, 23, 0), (-120, 58, 12), (30, 58, 30),
                                (215, 8, 4), (215, -6, 4), (30, -34, 20),
                                (47, 0.5, 0), (21, 23, 0)], y - 42, y + 42)
        m.add(tooth, f"Tooth {i + 1}", "Teeth", "bucket")

    # -- joints and cylinders --
    def hinge(part, on, p, name, axis=(0, -1, 0), y=0.0, **limits):
        j = joints.add(scene, joints.HINGE, part.id, on.id, _slanted(p, y),
                       axis)
        joints.change(scene, j.id, name=name, **limits)
        return j

    def ram(name, foot, eye, ys, r, rod, half, bore, limits):
        d = float(np.linalg.norm(eye - foot))
        n = (eye - foot) / d
        axis = (float(n[0]), 0.0, float(n[1]))
        side = np.array([-n[1], n[0]])
        knob = 1.75 * bore
        end = 0.6 * d
        neck = 170.0                # clear of the ears it sits between
        low = -(d - end - knob - 20)
        start = -low + r + 60
        group = name.lower().replace(" ", "-")
        tubes, rods = [], []
        for y in ys:
            def along(t, off=0.0, y=y):
                return _slanted(foot + t * n + off * side, y)

            def rod_of(t0, t1, size, off=0.0):
                return geo.make_cylinder(along(t0, off), size, t1 - t0, axis)
            tube = m.join(
                rod_of(0, neck, half - 8),
                rod_of(neck, end, r), rod_of(end - 95, end, r + 14),
                rod_of(neck, neck + 60, r + 6),
                m.disc(foot, knob, y - half, y + half),
                # the line to the rod's end, on the side
                rod_of(neck + 30, end - 40, 13, r + 26))
            for t in (neck + 32, end - 60):
                tube = m.join(tube, geo.make_cylinder(
                    along(t, r - 10), 22, 52,
                    (float(side[0]), 0.0, float(side[1]))))
            tube = m.cut(tube, rod_of(start - r * 0.8 + low, end + 5, rod),
                         m.disc(foot, bore, y - 300, y + 300))
            stem = m.cut(m.join(rod_of(start, d - bore, rod),
                                m.disc(eye, knob, y - half, y + half),
                                rod_of(d - knob - 50, d - bore, rod + 12)),
                         m.disc(eye, bore, y - 300, y + 300))
            tubes.append(m.add(tube, f"{name} barrel", "Cylinders",
                               group + "-barrel"))
            rods.append(m.add(stem, f"{name} rod", "Rods", group + "-rod"))
        j = joints.add(scene, joints.SLIDER, rods[0].id, tubes[0].id,
                       _slanted(foot, ys[0]), axis, (start, end))
        joints.change(scene, j.id, name=name, low=limits[0],
                      high=limits[1])
        return tubes[0], rods[0]

    hinge(console, base, (0, 100), "Slew", axis=(0, 0, 1))
    hinge(boom_part, console, FOOT, "Boom")
    barrel, rod = ram("Boom ram", ram_foot, boom_eye, (-303, 303), 62, 38,
                      58, 46, (-420.0, 260.0))
    hinge(barrel, console, ram_foot, "Boom ram foot")
    hinge(rod, boom_part, boom_eye, "Boom ram eye")
    hinge(stick_part, boom_part, knee, "Stick")
    barrel, rod = ram("Stick ram", stick_foot, stick_eye, (0,), 82, 48,
                      60, 45, (-230.0, 330.0))
    hinge(barrel, boom_part, stick_foot, "Stick ram foot")
    hinge(rod, stick_part, stick_eye, "Stick ram eye")
    hinge(bucket, stick_part, wrist, "Bucket")
    hinge(rockers[0], stick_part, rock, "Rocker")
    hinge(links[0], rockers[0], meet, "Link")
    hinge(bucket, links[0], ear, "Link eye")
    barrel, rod = ram("Bucket ram", bucket_foot, meet, (0,), 68, 40, 56,
                      42, (-320.0, 170.0))
    hinge(barrel, stick_part, bucket_foot, "Bucket ram foot")
    hinge(rod, rockers[0], meet, "Bucket ram eye")
    # Play curls the bucket in and out between the ram's ends
    joints.change(scene, joints.find(scene, "Bucket ram").id,
                  motor=(120.0, ""))
    joints.follow(scene)
    return {"foot": FOOT, "knee": knee, "wrist": wrist, "tip": floor(215, 0)}
