"""Solid primitive commands."""

import math

import numpy as np


def _dist(a, b) -> float:
    return math.dist(a, b)

from ..core import geometry as g
from .base import (PointReq, aimed_along, command, quadrant,
                   side_then_cursor, square_off)


def _or_base(box_to, base):
    """The box, or its base while it has no height, so something shows."""
    def preview(p):
        shape = box_to(p)
        return base if shape is None else shape
    return preview


@command("box")
def cmd_box(ctx):
    """Box from a base and height; Center spreads the base evenly, 3Point
    leans it."""
    c1 = yield PointReq("First corner of base",
                        extra_options=("Center", "3Point"))
    if c1 == "Center":
        yield from _box_from_center(ctx)
        return
    if c1 == "3Point":
        yield from _box_from_edge(ctx)
        return
    cp = ctx.cplane
    u1, v1, w1 = cp.from_world(c1)

    def _rect(u2, v2):
        return g.make_polyline(
            [cp.to_world(u1, v1, w1), cp.to_world(u2, v1, w1),
             cp.to_world(u2, v2, w1), cp.to_world(u1, v2, w1)], closed=True)

    def _rect_to(p):
        u2, v2, _w = cp.from_world(p)
        if abs(u2 - u1) < 1e-9 or abs(v2 - v1) < 1e-9:
            return None
        return _rect(u2, v2)

    def _base_sides(p):        # the base has sides of its own on the plane
        u2, v2, _w = cp.from_world(p)
        return (abs(u2 - u1), abs(v2 - v1))

    # "or length" the way Rhino's box reads it: one number is a side and the
    # width is asked for next. The general rule for a point prompt — a number
    # is how far along the way you are pointing — would make it the diagonal.
    c2 = yield PointReq("Opposite corner of base, or length", rubber_from=c1,
                        preview_fn=_rect_to, rubber_sides=_base_sides,
                        allow_number=True,
                        typed_at=side_then_cursor(ctx, cp, c1, float),
                        pick_plane=(tuple(c1), tuple(cp.normal)),
                        extra_options=("Center", "3Point"))
    # switching mode keeps the point already set
    if c2 == "Center":
        yield from _box_from_center(ctx, c1)
        return
    if c2 == "3Point":
        yield from _box_from_edge(ctx, c1)
        return
    if isinstance(c2, float):
        if abs(c2) < 1e-9:
            ctx.echo("Zero length — no box created.")
            return
        su, sv = quadrant(ctx, cp)
        far_u = u1 + su * c2
        edge = cp.to_world(far_u, v1, w1)
        vdir = tuple(float(sv * a) for a in cp.ydir)

        def _wide_to(p):
            return _rect_to(cp.to_world(far_u, cp.from_world(p)[1], w1))

        wp = yield PointReq("Width (click, or type a number)",
                            axis_lock=(edge, vdir), number_from=(edge, vdir),
                            rubber_from=edge, preview_fn=_wide_to,
                            rubber_sides=lambda p: (
                                abs(c2), abs(cp.from_world(p)[1] - v1)))
        c2 = cp.to_world(far_u, cp.from_world(wp)[1], w1)
    u2, v2, _w = cp.from_world(c2)
    # the height goes up out of the plane you drew the base on, which in a
    # Front pane is towards you and not towards the sky
    up = tuple(float(a) for a in cp.normal)

    def _box_to(p):
        h = cp.from_world(p)[2] - w1
        if abs(h) < 1e-9:
            return None
        return g.extrude(g.planar_face(_rect(u2, v2)), up, h)

    if abs(u2 - u1) < 1e-9 or abs(v2 - v1) < 1e-9:
        ctx.echo("Zero width — no box created.")
        return
    hp = yield PointReq("Height (click, or type a number)",
                        axis_lock=(c2, up),
                        number_from=aimed_along(ctx, c2, up),
                        rubber_from=c2, standing_ghost=_rect(u2, v2),
                        preview_fn=_or_base(_box_to, _rect(u2, v2)))
    shape = _box_to(hp)
    if shape is None:
        ctx.echo("Zero height — no box created.")
        return
    obj = ctx.scene.add(shape)
    ctx.echo(f"Created {obj.name}.")


def _box_from_center(ctx, cpt=None):
    """The base spread evenly about its middle, then the height as ever."""
    if cpt is None:
        cpt = yield PointReq("Center of base")
    cp = ctx.cplane          # after the pick: it may have entered a detail
    uc, vc, w1 = cp.from_world(cpt)

    def _spread(du, dv):
        if du < 1e-9 or dv < 1e-9:
            return None
        return g.make_polyline(
            [cp.to_world(uc - du, vc - dv, w1),
             cp.to_world(uc + du, vc - dv, w1),
             cp.to_world(uc + du, vc + dv, w1),
             cp.to_world(uc - du, vc + dv, w1)], closed=True)

    def _corner_to(p):
        u2, v2, _w = cp.from_world(p)
        return _spread(abs(u2 - uc), abs(v2 - vc))

    c2 = yield PointReq(
        "Corner of base, or length", rubber_from=cpt, preview_fn=_corner_to,
        rubber_sides=lambda p: (2 * abs(cp.from_world(p)[0] - uc),
                                2 * abs(cp.from_world(p)[1] - vc)),
        allow_number=True,
        typed_at=side_then_cursor(ctx, cp, cpt, lambda v: abs(v) / 2))
    if isinstance(c2, float):
        du = abs(c2) / 2
        if du < 1e-9:
            ctx.echo("Zero length — no box created.")
            return
        wp = yield PointReq(
            "Width (click, or type a number)",
            number_from=lambda v: cp.to_world(uc, vc + v / 2, w1),
            rubber_from=cpt,
            preview_fn=lambda p: _spread(du, abs(cp.from_world(p)[1] - vc)))
        dv = abs(cp.from_world(wp)[1] - vc)
    else:
        u2, v2, _w = cp.from_world(c2)
        du, dv = abs(u2 - uc), abs(v2 - vc)
    base = _spread(du, dv)
    if base is None:
        ctx.echo("Zero width — no box created.")
        return
    up = tuple(float(a) for a in cp.normal)
    anchor = cp.to_world(uc + du, vc + dv, w1)

    def _box_to(p):
        h = cp.from_world(p)[2] - w1
        if abs(h) < 1e-9:
            return None
        return g.extrude(g.planar_face(_spread(du, dv)), up, h)

    hp = yield PointReq("Height (click, or type a number)",
                        axis_lock=(anchor, up),
                        number_from=aimed_along(ctx, anchor, up),
                        rubber_from=anchor, standing_ghost=base,
                        preview_fn=_or_base(_box_to, base))
    shape = _box_to(hp)
    if shape is None:
        ctx.echo("Zero height — no box created.")
        return
    obj = ctx.scene.add(shape)
    ctx.echo(f"Created {obj.name}.")


def _box_from_edge(ctx, a=None):
    """One side of the base, a width square off it on the plane, then the
    height square to the base."""
    if a is None:
        a = yield PointReq("Start of edge")
    cp = ctx.cplane          # after the pick: it may have entered a detail
    b = yield PointReq("End of edge", rubber_from=a)
    pa, pb = np.asarray(a, float), np.asarray(b, float)
    edge = pb - pa
    length2 = float(edge @ edge)
    if length2 < 1e-18:
        ctx.echo("Zero edge — no box created.")
        return
    side = np.cross(np.asarray(cp.normal, float), edge)
    if np.linalg.norm(side) < 1e-12:        # an edge standing up off the plane
        side = np.asarray(cp.xdir, float)
    side /= np.linalg.norm(side)

    def _offset(p):
        off = np.asarray(p, float) - pa
        return off - edge * float(off @ edge) / length2

    def _base(off):
        return g.make_polyline(
            [tuple(pa), tuple(pb), tuple(pb + off), tuple(pa + off)],
            closed=True)

    def _lean_to(p):
        off = _offset(p)
        return None if np.linalg.norm(off) < 1e-9 else _base(off)

    wp = yield PointReq(
        "Width (click, or type a number)",
        axis_lock=(tuple(b), tuple(float(c) for c in side)),
        number_from=square_off(ctx, a, b, side),
        rubber_pts=[a, b], newest_snaps=True, preview_fn=_lean_to)
    off = _offset(wp)
    if np.linalg.norm(off) < 1e-9:
        ctx.echo("Zero width — no box created.")
        return
    n = np.cross(edge, off)
    n /= np.linalg.norm(n)
    if float(n @ np.asarray(cp.normal, float)) < -1e-9:
        n = -n
    up = tuple(float(c) for c in n)
    anchor = tuple(float(c) for c in pb + off)

    def _box_to(p):
        h = float((np.asarray(p, float) - pa) @ n)
        if abs(h) < 1e-9:
            return None
        return g.extrude(g.planar_face(_base(off)), up, h)

    hp = yield PointReq("Height (click, or type a number)",
                        axis_lock=(anchor, up),
                        number_from=aimed_along(ctx, anchor, up),
                        rubber_from=anchor, standing_ghost=_base(off),
                        preview_fn=_or_base(_box_to, _base(off)))
    shape = _box_to(hp)
    if shape is None:
        ctx.echo("Zero height — no box created.")
        return
    obj = ctx.scene.add(shape)
    ctx.echo(f"Created {obj.name}.")


@command("sphere", aliases=("sph",))
def cmd_sphere(ctx):
    """Sphere from center and radius; 2Point spans a diameter instead."""
    center = yield PointReq("Center of sphere", extra_options=("2Point",))
    if center == "2Point":
        a = yield PointReq("Start of diameter")

        def _two_to(p):
            r = _dist(a, p) / 2
            if r < 1e-9:
                return None
            mid = tuple((x + y) / 2 for x, y in zip(a, p))
            return g.make_sphere(mid, r)

        b = yield PointReq("End of diameter", rubber_from=a,
                           preview_fn=_two_to)
        shape = _two_to(b)
        if shape is None:
            ctx.echo("Zero diameter — no sphere created.")
            return
        obj = ctx.scene.add(shape)
        ctx.echo(f"Created {obj.name} (r={_dist(a, b) / 2:g}).")
        return

    def _sphere_to(p):
        r = _dist(center, p)
        return g.make_sphere(center, r) if r > 1e-9 else None

    rp = yield PointReq("Radius (click, or type a number)",
                        number_from=(center, tuple(ctx.cplane.xdir)),
                        rubber_from=center, preview_fn=_sphere_to,
                        pick_plane=(tuple(center),
                                    tuple(ctx.cplane.normal)))
    r = _dist(center, rp)
    if r < 1e-9:
        ctx.echo("Zero radius — no sphere created.")
        return
    obj = ctx.scene.add(g.make_sphere(center, r))
    ctx.echo(f"Created {obj.name} (r={r:g}).")


@command("cylinder", aliases=("cyl",))
def cmd_cylinder(ctx):
    """Cylinder from base center, radius and height, standing on the CPlane."""
    base = yield PointReq("Center of base")
    cp = ctx.cplane
    # the disc lies on the plane you are drawing on and the barrel runs up
    # out of it, so a cylinder started in Front comes at you rather than
    # standing on end somewhere off to the side
    up = tuple(float(a) for a in cp.normal)
    w0 = cp.from_world(base)[2]

    def _circle_to(p):
        r = _dist(base, p)
        return g.make_circle(base, r, up) if r > 1e-9 else None

    rp = yield PointReq("Radius (click, or type a number)",
                        number_from=(base, tuple(cp.xdir)),
                        rubber_from=base, preview_fn=_circle_to,
                        pick_plane=(tuple(base), up))
    r = _dist(base, rp)

    def _cyl_to(p):
        h = cp.from_world(p)[2] - w0
        if r < 1e-9 or abs(h) < 1e-9:
            return None
        b = base if h > 0 else cp.to_world(*cp.from_world(base)[:2], w0 + h)
        return g.make_cylinder(b, r, abs(h), up)

    hp = yield PointReq("Height (click, or type a number)",
                        axis_lock=(base, up),
                        number_from=aimed_along(ctx, base, up),
                        rubber_from=base, preview_fn=_cyl_to)
    shape = _cyl_to(hp)
    if shape is None:
        ctx.echo("Zero radius or height — no cylinder created.")
        return
    obj = ctx.scene.add(shape)
    ctx.echo(f"Created {obj.name}.")


@command("cone")
def cmd_cone(ctx):
    """Cone from base center, radius and apex height, standing on the
    CPlane."""
    base = yield PointReq("Center of base")
    cp = ctx.cplane
    up = tuple(float(a) for a in cp.normal)
    w0 = cp.from_world(base)[2]

    def _circle_to(p):
        r = _dist(base, p)
        return g.make_circle(base, r, up) if r > 1e-9 else None

    rp = yield PointReq("Base radius (click, or type a number)",
                        number_from=(base, tuple(cp.xdir)),
                        rubber_from=base, preview_fn=_circle_to,
                        pick_plane=(tuple(base), up))
    r = _dist(base, rp)

    def _cone_to(p):
        h = cp.from_world(p)[2] - w0
        if r < 1e-9 or h <= 1e-9:
            return None
        return g.make_cone(base, r, 0.0, h, up)

    hp = yield PointReq("Apex height (click, or type a number)",
                        axis_lock=(base, up), number_from=(base, up),
                        preview_fn=_cone_to)
    shape = _cone_to(hp)
    if shape is None:
        ctx.echo("Zero radius or height — no cone created.")
        return
    obj = ctx.scene.add(shape)
    ctx.echo(f"Created {obj.name}.")


@command("torus")
def cmd_torus(ctx):
    """Torus from center, major radius and tube radius."""
    center = yield PointReq("Center of torus")
    cp = ctx.cplane
    up = tuple(float(a) for a in cp.normal)

    def _ring_to(p):
        r = _dist(center, p)
        return g.make_circle(center, r, up) if r > 1e-9 else None

    rp = yield PointReq("Major radius (click, or type a number)",
                        number_from=(center, tuple(cp.xdir)),
                        rubber_from=center, preview_fn=_ring_to)
    r1 = _dist(center, rp)
    if r1 < 1e-9:
        ctx.echo("Zero major radius — no torus created.")
        return

    # the tube is dragged out from the ring itself, not from the centre:
    # its thickness is a distance you can see against the circle above
    u, v, w = cp.from_world(center)
    ring = cp.to_world(u + r1, v, w)

    def _torus_to(p):
        r2 = _dist(ring, p)
        # r2 >= r1 folds the tube through the middle and OCC will not build it
        if r2 < 1e-9 or r2 >= r1:
            return None
        try:
            return g.make_torus(center, r1, r2, up)
        except g.GeometryError:
            return None

    tp = yield PointReq("Minor (tube) radius (click, or type a number)",
                        number_from=(ring, tuple(cp.xdir)),
                        rubber_from=ring, preview_fn=_torus_to)
    shape = _torus_to(tp)
    if shape is None:
        ctx.echo("Tube radius must be greater than zero and smaller than the "
                 "major radius — no torus created.")
        return
    obj = ctx.scene.add(shape)
    ctx.echo(f"Created {obj.name} (R={r1:g}, r={_dist(ring, tp):g}).")
