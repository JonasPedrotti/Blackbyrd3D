"""Curve creation commands."""

import math

import numpy as np

from ..core import geometry as g
from .base import (
    UNDO_POINT, IntReq, PointReq, SelectReq, command, frame_sides, quadrant,
    side_then_cursor, square_off)


def _back_at_the_start(p, pts) -> bool:
    """A pick landing on the first point again, once a loop is possible.

    Drawn as a gesture: End osnap puts the click exactly on the stored
    point, so the tolerance only has to absorb float noise, not aim."""
    if not isinstance(p, (tuple, list)) or len(pts) < 3:
        return False        # option keywords ("Undo") pass through here too
    return all(abs(a - b) < 1e-7 for a, b in zip(p, pts[0]))


def _rubber(pts):
    """Preview segments through a point list."""
    if len(pts) < 2:
        return None
    a = np.asarray(pts, float)
    return np.stack([a[:-1], a[1:]], axis=1)


@command("line", aliases=("l",), space="any")
def cmd_line(ctx):
    """Straight line; BothSides grows it evenly out of its middle."""
    p1 = yield PointReq("Start of line", extra_options=("BothSides",))
    if p1 == "BothSides":
        mid = yield PointReq("Middle of line")

        def _both(p):
            far = tuple(2 * m - c for m, c in zip(mid, p))
            try:
                return g.make_line(far, p)
            except g.GeometryError:
                return None

        p2 = yield PointReq("End of line", rubber_from=mid,
                            preview_fn=_both)
        obj = ctx.add(g.make_line(
            tuple(2 * m - c for m, c in zip(mid, p2)), p2))
        ctx.echo(f"Created {obj.name}.")
        return
    p2 = yield PointReq("End of line", rubber_from=p1)
    obj = ctx.add(g.make_line(p1, p2))
    ctx.echo(f"Created {obj.name}.")


@command("polyline", aliases=("pl", "pline"), space="any")
def cmd_polyline(ctx):
    """Polyline through picked points; Close or a click back on the start
    closes it, Enter finishes it open."""
    pts = []
    while True:
        if not pts:
            prompt = "Start of polyline"
        elif len(pts) < 2:
            prompt = "Next point"
        else:
            prompt = "Next point (Enter to finish)"
        opts = []
        if pts:
            opts.append(UNDO_POINT)
        if len(pts) >= 3:
            opts.append("Close")
        p = yield PointReq(prompt, rubber_pts=list(pts),
                           allow_empty=len(pts) >= 2,
                           extra_options=tuple(opts), steps_back=True)
        if p is None:
            break
        if p == UNDO_POINT:
            pts.pop()
            continue
        if p == "Close" or _back_at_the_start(p, pts):
            obj = ctx.add(g.make_polyline(pts, closed=True))
            ctx.echo(f"Created closed {obj.name}.")
            return
        pts.append(p)
    obj = ctx.add(g.make_polyline(pts))
    ctx.echo(f"Created {obj.name} with {len(pts)} points.")


def _curve_ghost(build, pts, **kw):
    """A preview of the curve this command would make if the next point
    landed under the cursor.

    Drawing the picked points and a straight chain between them says where
    you have clicked, which is the one thing you already know. What you
    cannot work out in your head is the curve those points imply, and for a
    control point curve it does not even go through them.
    """
    def ghost(p):
        if not isinstance(p, (tuple, list)):
            return None                     # an option keyword, not a point
        try:
            return build(list(pts) + [tuple(p)], **kw)
        except g.GeometryError:
            return None                     # too few points yet, or coincident
    return ghost


def _direction(origin, p):
    """The direction from origin toward a pick, or None for no pick or none
    to speak of."""
    if not isinstance(p, (tuple, list)):
        return None
    d = tuple(b - a for a, b in zip(origin, p))
    return d if sum(c * c for c in d) > 1e-18 else None


def _bendable_line(a, b, degree):
    """A straight curve of `degree` with its control points spread evenly
    between the two ends, ready to be pulled into shape."""
    if math.dist(a, b) < g.tight():
        raise g.GeometryError("Curve endpoints are coincident")
    return g.make_control_curve(
        [tuple(p + (q - p) * i / degree for p, q in zip(a, b))
         for i in range(degree + 1)], degree=degree)


def _draw_curve(ctx, build, *, start_prompt, next_prompt, noun, **kw):
    """The click loop Curve and InterpCrv share, with the tangent options.

    StartTangent is offered right after the first point and asks for the
    direction the curve leaves it in. EndTangent comes once there are two
    points: it asks for the direction the curve arrives at the last one,
    and that finishes the curve. Two points alone make a straight curve
    that still has its control points in between.
    """
    pts = []
    t0 = None
    degree = kw.pop("degree", None)

    def opts_kw():
        return {} if degree is None else {"degree": degree}

    def make(points, **extra):
        if len(points) == 2 and not any(extra.values()):
            # 25 is the highest degree OCCT builds
            return _bendable_line(*points, min(degree or 3, 25))
        return build(points, **opts_kw(), **extra)

    while True:
        opts = [] if degree is None else ["Degree"]
        if len(pts) == 1 and t0 is None:
            opts.append("StartTangent")
        if len(pts) >= 2:
            opts.append("EndTangent")
        if len(pts) >= 3 and t0 is None:
            opts.append("Close")
        if not pts:
            prompt = start_prompt
        elif len(pts) < 2:
            prompt = next_prompt
        else:
            prompt = f"{next_prompt} (Enter to finish)"
        p = yield PointReq(
            prompt, rubber_pts=list(pts), allow_empty=len(pts) >= 2,
            extra_options=tuple(opts),
            preview_fn=_curve_ghost(make, pts, start_tangent=t0), **kw)
        if p is None:
            break
        if p == "Degree":
            degree = yield IntReq("Degree", default=degree, minimum=1)
            continue
        if p == "StartTangent":
            first = pts[0]
            d = yield PointReq("Start tangent direction", rubber_from=first,
                               rubber_tangent=True)
            t0 = _direction(first, d)
            continue
        if p == "EndTangent":
            last = pts[-1]

            def _with_end(q, last=last):
                t1 = _direction(last, q)
                try:
                    return make(pts, start_tangent=t0, end_tangent=t1)
                except g.GeometryError:
                    return None

            d = yield PointReq("End tangent direction", rubber_from=last,
                               rubber_tangent=True, preview_fn=_with_end)
            obj = ctx.add(make(pts, start_tangent=t0,
                               end_tangent=_direction(last, d)))
            ctx.echo(f"Created {obj.name} {noun(len(pts))}.")
            return
        if t0 is None and (p == "Close" or _back_at_the_start(p, pts)):
            obj = ctx.add(make(pts, closed=True))
            ctx.echo(f"Created closed {obj.name}.")
            return
        pts.append(p)
    obj = ctx.add(make(pts, start_tangent=t0))
    ctx.echo(f"Created {obj.name} {noun(len(pts))}.")


@command("curve", aliases=("cv",), space="any")
def cmd_curve(ctx):
    """NURBS curve by control points, as Rhino's Curve does.

    The curve is pulled toward the points rather than run through them,
    and Degree decides how far. StartTangent after the first point and
    EndTangent at the end set the directions it leaves and arrives in.
    """
    yield from _draw_curve(
        ctx, g.make_control_curve, degree=3,
        start_prompt="Start of curve", next_prompt="Next control point",
        noun=lambda n: f"from {n} points")


@command("interpcrv", aliases=("interpcurve",), space="any")
def cmd_interpcrv(ctx):
    """NURBS curve through picked points; Close joins it back smoothly.
    StartTangent after the first point and EndTangent at the end set the
    directions it leaves and arrives in."""
    yield from _draw_curve(
        ctx, g.make_interp_curve,
        start_prompt="First point of curve", next_prompt="Next point",
        noun=lambda n: f"through {n} points",
        # no band: the curve bulges away from the straight chain, so
        # drawing the chain draws a line that will not be there
        rubber_band=False)


@command("circle", aliases=("c", "ci"), space="any")
def cmd_circle(ctx):
    """Circle from center and radius; or 2Point across, or 3Point through."""
    import math
    center = yield PointReq("Center of circle",
                            extra_options=("2Point", "3Point"))

    if center == "2Point":
        a = yield PointReq("Start of diameter")
        # the plane is read off the pick, not before it: the first click may
        # have gone through a detail and landed on that detail's plane
        normal = tuple(ctx.cplane.normal)

        def _two_to(p):
            r = math.dist(a, p) / 2
            if r < 1e-9:
                return None
            mid = tuple((x + y) / 2 for x, y in zip(a, p))
            return g.make_circle(mid, r, normal=normal)

        b = yield PointReq("End of diameter", rubber_from=a,
                           preview_fn=_two_to)
        shape = _two_to(b)
        if shape is None:
            ctx.echo("Zero diameter — no circle created.")
            return
        obj = ctx.add(shape)
        ctx.echo(f"Created {obj.name} (r={math.dist(a, b) / 2:g}).")
        return

    if center == "3Point":
        a = yield PointReq("First point on circle")
        b = yield PointReq("Second point on circle", rubber_from=a)

        def _three_to(p):
            try:
                return g.make_circle_3pt(a, b, p)
            except g.GeometryError:
                return None

        c = yield PointReq("Third point on circle", rubber_from=b,
                           preview_fn=_three_to)
        shape = _three_to(c)
        if shape is None:
            ctx.echo("Points are in a line — no circle created.")
            return
        obj = ctx.add(shape)
        ctx.echo(f"Created {obj.name}.")
        return

    normal = tuple(ctx.cplane.normal)

    def _circle_to(p):
        r = math.dist(center, p)
        return g.make_circle(center, r, normal=normal) if r > 1e-9 else None

    xdir = tuple(ctx.cplane.xdir)
    rp = yield PointReq("Radius (click, or type a number)",
                        number_from=(center, xdir),
                        rubber_from=center, preview_fn=_circle_to,
                        pick_plane=(tuple(center), normal),
                        extra_options=("Diameter",))
    if rp == "Diameter":
        # the click means the same thing either way — a point on the rim —
        # but a typed number is now the width across rather than to the edge
        rp = yield PointReq(
            "Diameter (click, or type a number)",
            number_from=lambda v: tuple(
                c + (v / 2) * d for c, d in zip(center, xdir)),
            rubber_from=center, preview_fn=_circle_to)
    r = math.dist(center, rp)
    if r < 1e-9:
        ctx.echo("Zero radius — no circle created.")
        return
    obj = ctx.add(g.make_circle(center, r, normal=normal))
    ctx.echo(f"Created {obj.name} (r={ctx.as_typed(r):g}).")


@command("arc", aliases=("a",), space="any")
def cmd_arc(ctx):
    """Arc from its center, start and end; or EndsFirst (both ends, then a
    point on the arc), or Through (start, a point on the arc, end)."""
    first = yield PointReq("Center of arc",
                           extra_options=("EndsFirst", "Through"))
    if first == "EndsFirst":
        yield from _arc_start_end(ctx)
    elif first == "Through":
        yield from _arc_3pt(ctx)
    else:
        yield from _arc_from_center(ctx, first)


def _arc_from_center(ctx, center):
    import math
    normal = tuple(ctx.cplane.normal)
    start = yield PointReq("Start of arc (click, or type the radius)",
                           number_from=(center, tuple(ctx.cplane.xdir)),
                           rubber_from=center)
    if math.dist(center, start) < 1e-9:
        ctx.echo("Zero radius — no arc created.")
        return
    n = np.asarray(normal, float)
    n = n / np.linalg.norm(n)
    u = np.asarray(start, float) - np.asarray(center, float)
    u -= n * (u @ n)

    # how far the cursor has turned round the center since the start, either
    # way: the arc grows from the start the way it is drawn out, rather than
    # always counterclockwise and so most of a circle when going the other way
    turned = {"angle": 0.0, "sweep": 0.0}

    def _sweep_of(val):
        """Radians swept: a typed number is degrees, signed; a picked point
        adds its turn since the last one to the sweep so far."""
        if isinstance(val, float):
            return math.radians(val)
        w = np.asarray(val, float) - np.asarray(center, float)
        w -= n * (w @ n)
        ang = math.atan2(float(n @ np.cross(u, w)), float(u @ w))
        step = (ang - turned["angle"] + math.pi) % (2 * math.pi) - math.pi
        sweep = turned["sweep"] + step
        if abs(sweep) >= 2 * math.pi:
            sweep -= math.copysign(2 * math.pi, sweep)
        turned.update(angle=ang, sweep=sweep)
        return sweep

    def _arc_to(val):
        try:
            return g.make_arc_center(center, start, _sweep_of(val),
                                     normal)
        except g.GeometryError:
            return None

    # the circle the start turns on, which is where the end can only be
    level = np.asarray(start, float) - u
    ring = g.make_circle(tuple(level), float(np.linalg.norm(u)), normal=normal)
    end = yield PointReq("End of arc (click, or type an angle)",
                         allow_number=True, rubber_from=center,
                         preview_fn=_arc_to, snap_on=ring)
    shape = _arc_to(end)
    if shape is None:
        ctx.echo("Zero sweep — no arc created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name} "
             f"({math.degrees(_sweep_of(end)):g}\N{DEGREE SIGN}).")


def _arc_start_end(ctx):
    p1 = yield PointReq("Start of arc")
    p3 = yield PointReq("End of arc", rubber_from=p1)

    def _bulge_to(p):
        try:
            return g.make_arc_3pt(p1, p, p3)
        except g.GeometryError:
            return None

    p2 = yield PointReq("Point on arc", rubber_pts=[p1, p3],
                        rubber_band=False, preview_fn=_bulge_to)
    shape = _bulge_to(p2)
    if shape is None:
        ctx.echo("Points are in a line — no arc created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name}.")


def _arc_3pt(ctx):
    p1 = yield PointReq("Start of arc")
    p2 = yield PointReq("Point on arc", rubber_from=p1)
    p3 = yield PointReq("End of arc", rubber_pts=[p1, p2], rubber_band=False,
                        preview_fn=lambda p: g.make_arc_3pt(p1, p2, p))
    obj = ctx.add(g.make_arc_3pt(p1, p2, p3))
    ctx.echo(f"Created {obj.name}.")


@command("ellipse", aliases=("el",), space="any")
def cmd_ellipse(ctx):
    """Ellipse from its center and the ends of its two axes; Diameter takes
    the first axis whole."""
    import math
    center = yield PointReq("Center of ellipse",
                            extra_options=("Diameter",))

    if center == "Diameter":
        a = yield PointReq("Start of first axis")
        # read off the pick, not before it: the click may have entered a
        # detail and settled on its plane
        normal = tuple(ctx.cplane.normal)
        b = yield PointReq("End of first axis", rubber_from=a)
        mid = tuple((x + y) / 2 for x, y in zip(a, b))
        yield from _second_axis(ctx, mid, b, math.dist(a, b) / 2, normal,
                                drawn=[a, b, mid])
        return

    normal = tuple(ctx.cplane.normal)
    rp = yield PointReq("End of first axis (click, or type a number)",
                        number_from=(center, tuple(ctx.cplane.xdir)),
                        rubber_from=center)
    yield from _second_axis(ctx, center, rp, math.dist(center, rp), normal,
                            drawn=[rp, center])


def _second_axis(ctx, mid, end, r1, normal, drawn):
    """The second axis, square to the first and through `mid`.

    The first axis ends where it was clicked, so the ellipse runs through
    that point. The pick is held to the line square to it, and the band
    runs out along that line from the center to the axis end.
    """
    if r1 < 1e-9:
        ctx.echo("Zero first axis, no ellipse created.")
        return
    n = np.asarray(normal, float)
    n = n / np.linalg.norm(n)
    x = np.asarray(end, float) - np.asarray(mid, float)
    x -= n * (x @ n)
    if np.linalg.norm(x) < 1e-9:
        ctx.echo("The axis stands square to the plane, no ellipse created.")
        return
    x /= np.linalg.norm(x)
    y = np.cross(n, x)
    m = np.asarray(mid, float)

    def _half_width(p):
        return abs(float((np.asarray(p, float) - m) @ y))

    def _axis_to(p):
        r2 = _half_width(p)
        if r2 < 1e-9:
            return None
        try:
            return g.make_ellipse_axis(mid, tuple(x), r1, r2, normal)
        except g.GeometryError:
            return None

    tp = yield PointReq(
        "End of second axis (click, or type a number)",
        axis_lock=(tuple(m), tuple(y)), number_from=(tuple(m), tuple(y)),
        rubber_pts=list(drawn), preview_fn=_axis_to)
    shape = _axis_to(tp)
    if shape is None:
        ctx.echo("Zero second axis, no ellipse created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name} ({ctx.as_typed(r1):g} x "
             f"{ctx.as_typed(_half_width(tp)):g}).")


def _rect_from_center(ctx):
    """Center then a corner — or a length and a width, both spread evenly."""
    cpt = yield PointReq("Center of rectangle")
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
        "Corner, or length", rubber_from=cpt, preview_fn=_corner_to,
        rubber_sides=lambda p: (2 * abs(cp.from_world(p)[0] - uc),
                                2 * abs(cp.from_world(p)[1] - vc)),
        allow_number=True,
        typed_at=side_then_cursor(ctx, cp, cpt,
                                  lambda v: abs(ctx.from_typed(v)) / 2))
    if isinstance(c2, float):
        du = abs(ctx.from_typed(c2)) / 2
        if du < 1e-9:
            ctx.echo("Zero length — no rectangle created.")
            return
        wp = yield PointReq(
            "Width (click, or type a number)",
            number_from=lambda v: cp.to_world(uc, vc + v / 2, w1),
            rubber_from=cpt,
            preview_fn=lambda p: _spread(
                du, abs(cp.from_world(p)[1] - vc)))
        dv = abs(cp.from_world(wp)[1] - vc)
    else:
        u2, v2, _w = cp.from_world(c2)
        du, dv = abs(u2 - uc), abs(v2 - vc)
    shape = _spread(du, dv)
    if shape is None:
        ctx.echo("Zero width — no rectangle created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name}.")


def _rect_from_edge(ctx):
    """One whole side then a width, so the rectangle can lean.

    The corner-to-corner rectangle stands square to the plane's axes; this
    one takes the first side as drawn and hangs the width off whichever
    side of it you point, the pick held to the line square to the edge
    through its end. Ctrl lifts that hold and stands an axis up instead,
    so Ctrl+click on one of its ends and a height picked above it stands
    the rectangle upright. A typed width lies on the plane.
    """
    a = yield PointReq("Start of edge")
    cp = ctx.cplane          # after the pick: it may have entered a detail
    b = yield PointReq("End of edge", rubber_from=a)
    pa, pb = np.asarray(a, float), np.asarray(b, float)
    edge = pb - pa
    length2 = float(edge @ edge)
    if length2 < 1e-18:
        ctx.echo("Zero edge — no rectangle created.")
        return
    side = np.cross(np.asarray(cp.normal, float), edge)
    if np.linalg.norm(side) < 1e-12:        # an edge standing up off the plane
        side = np.asarray(cp.xdir, float)
    side /= np.linalg.norm(side)

    def _lean_to(p):
        off = np.asarray(p, float) - pa
        off -= edge * float(off @ edge) / length2
        if np.linalg.norm(off) < 1e-9:
            return None
        return g.make_polyline(
            [tuple(pa), tuple(pb), tuple(pb + off), tuple(pa + off)],
            closed=True)

    wp = yield PointReq(
        "Width (click, or type a number; Ctrl+click an end to stand it up)",
        axis_lock=(tuple(b), tuple(float(c) for c in side)), lift_ok=True,
        number_from=square_off(ctx, a, b, side),
        rubber_pts=[a, b], newest_snaps=True, preview_fn=_lean_to)
    shape = _lean_to(wp)
    if shape is None:
        ctx.echo("Zero width — no rectangle created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name}.")


@command("rectangle", aliases=("rect", "rec"), space="any")
def cmd_rectangle(ctx):
    """Rectangle corner to corner; or Center out, or 3Point to lean it."""
    c1 = yield PointReq("First corner",
                        extra_options=("Center", "3Point"))

    if c1 == "Center":
        yield from _rect_from_center(ctx)
        return
    if c1 == "3Point":
        yield from _rect_from_edge(ctx)
        return
    cp = ctx.cplane

    def _rect_to(p):
        if cp.is_world_xy():
            return g.make_rectangle(c1, p)
        u1, v1, _ = cp.from_world(c1)
        u2, v2, _ = cp.from_world(p)
        if abs(u2 - u1) < 1e-9 or abs(v2 - v1) < 1e-9:
            return None
        return g.make_polyline(
            [cp.to_world(u1, v1), cp.to_world(u2, v1),
             cp.to_world(u2, v2), cp.to_world(u1, v2)], closed=True)

    # "or length" the way Rhino's rectangle reads it: one number is a side and
    # the width is asked for next. The general rule for a point prompt — a
    # number is how far along the way you are pointing — would make it the
    # diagonal.
    c2 = yield PointReq("Opposite corner, or length", rubber_from=c1,
                        preview_fn=_rect_to, rubber_sides=frame_sides(c1, cp),
                        allow_number=True,
                        typed_at=side_then_cursor(ctx, cp, c1,
                                                  ctx.from_typed),
                        pick_plane=(tuple(c1), tuple(cp.normal)))
    if isinstance(c2, float):
        c2 = ctx.from_typed(c2)
        if abs(c2) < 1e-9:
            ctx.echo("Zero length — no rectangle created.")
            return
        # measured on the plane it is drawn on: a tilted rectangle has sides
        # of its own, and the world's idea of them is a pair of shadows
        su, sv = quadrant(ctx, cp)
        u1, v1, w1 = cp.from_world(c1)
        far_u = u1 + su * c2
        edge = cp.to_world(far_u, v1, w1)
        vdir = tuple(float(sv * a) for a in cp.ydir)

        def _wide_to(p):
            _u, pv, _w = cp.from_world(p)
            return _rect_to(cp.to_world(far_u, pv, w1))

        wp = yield PointReq("Width (click, or type a number)",
                            axis_lock=(edge, vdir), number_from=(edge, vdir),
                            rubber_from=edge, preview_fn=_wide_to,
                            rubber_sides=frame_sides(c1, cp))
        _u, wv, _w = cp.from_world(wp)
        c2 = cp.to_world(far_u, wv, w1)
    if cp.is_world_xy():
        obj = ctx.add(g.make_rectangle(c1, c2))
    else:
        u1, v1, _ = cp.from_world(c1)
        u2, v2, _ = cp.from_world(c2)
        if abs(u2 - u1) < 1e-9 or abs(v2 - v1) < 1e-9:
            from ..core.geometry import GeometryError
            raise GeometryError("Degenerate rectangle")
        pts = [cp.to_world(u1, v1), cp.to_world(u2, v1),
               cp.to_world(u2, v2), cp.to_world(u1, v2)]
        obj = ctx.add(g.make_polyline(pts, closed=True))
    ctx.echo(f"Created {obj.name}.")


@command("closecrv", aliases=("cc", "closecurve"))
def cmd_closecrv(ctx):
    """Close open curves with a straight segment between their ends."""
    objs = yield SelectReq("Select open curves to close", kinds=("curve",))
    done = 0
    for o in objs:
        try:
            ctx.scene.replace_shape(o.id, g.close_curve(o.shape))
            done += 1
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
    ctx.select_result(objs)
    ctx.echo(f"Closed {done} curve(s).")


# "any" since the sheet draws vertices as well as edges: a point on paper is a
# mark on the page, at the millimetres it was put at, and it is not printed.
@command("point", aliases=("pt",), space="any")
def cmd_point(ctx):
    """Place one point object."""
    p = yield PointReq("Location of point object (Enter to cancel)",
                       allow_empty=True, preview_fn=g.make_point)
    if p is None:
        ctx.echo("No point placed.")
        return
    ctx.add(g.make_point(p))
    ctx.echo("Placed 1 point object.")


@command("points", space="any")
def cmd_points(ctx):
    """Place point objects one after another until Enter. Undo (Ctrl+Z)
    takes back the last one while the command runs."""
    placed = []
    while True:
        prompt = ("Next point (Enter or right-click to finish)" if placed
                  else "Location of point object (Enter to finish)")
        p = yield PointReq(prompt, allow_empty=True, preview_fn=g.make_point,
                           steps_back=True,
                           extra_options=(UNDO_POINT,) if placed else ())
        if p is None:
            break
        if p == UNDO_POINT:
            ctx.unadd(placed.pop())
            continue
        placed.append(ctx.add(g.make_point(p)))
    if not placed:
        ctx.history.discard_checkpoint()
    ctx.echo(f"Placed {len(placed)} point object(s).")


@command("divide")
def cmd_divide(ctx):
    """Place points that divide curves into equal segments."""
    from .base import IntReq
    curves = yield SelectReq("Select curves to divide", kinds=("curve",))
    n = yield IntReq("Number of segments", default=10, minimum=1)
    total = 0
    for c in curves:
        try:
            pts = g.sample_curve(c.shape, int(n) + 1)
        except g.GeometryError as exc:
            ctx.echo(f"{c.name}: {exc}")
            continue
        if g.is_closed_curve(c.shape):
            pts = pts[:-1]
        for p in pts:
            ctx.scene.add(g.make_point(p), layer_id=c.layer_id)
            total += 1
    ctx.echo(f"Placed {total} division points.")


def _held_curves(ctx) -> list:
    """(shape, (obj_id, edge index or None)) of the curves and
    Ctrl+Shift-picked edges held before the command, in picking order."""
    out = []
    for o in ctx.selection.objects():
        if o.kind == "curve":
            out.append((o.shape, (o.id, None)))
    for obj_id, kind, idx in ctx.selection.subobjects:
        obj = ctx.scene.get(obj_id)
        if kind != "edge" or obj is None:
            continue
        edges = g.edges_of(obj.shape)
        if 0 <= idx < len(edges):
            out.append((edges[idx], (obj_id, idx)))
    return out


def _curve_or_edge(ctx, prompt):
    """Ask for a curve or an edge, as `_held_curves` gives them."""
    while True:
        picked = yield SelectReq(prompt, kinds=("curve", "solid", "surface"),
                                 max_count=1, want_edge=True,
                                 allow_preselected=False)
        obj = picked[0]
        if obj.kind == "curve" and obj.id not in ctx.pick_edges:
            return obj.shape, (obj.id, None)
        idx = ctx.pick_edges.get(obj.id)
        edges = g.edges_of(obj.shape)
        if idx is not None and 0 <= idx < len(edges):
            return edges[idx], (obj.id, idx)
        ctx.echo("Pick a curve or an edge.")


def _keep_lit(ctx, sources):
    """Leave the curves and edges picked so far selected."""
    marks = [m for _, m in sources]
    ctx.selection.set([oid for oid, idx in marks if idx is None])
    ctx.selection.set_subobjects(
        [(oid, "edge", idx) for oid, idx in marks if idx is not None])


_TWEEN_STICKY = {"n": 1, "Group": "No"}   # kept until the program closes


@command("tweencurves", aliases=("tween",))
def cmd_tweencurves(ctx):
    """Curves in even steps between two curves or edges. Curves selected
    and edges Ctrl+Shift-picked beforehand are taken as they are."""
    from .base import IntReq
    held = _held_curves(ctx)
    if len(held) > 2:
        held = []
    first = held[0] if held else (
        yield from _curve_or_edge(ctx, "Select first curve or edge"))
    _keep_lit(ctx, [first])
    second = held[1] if len(held) > 1 else (
        yield from _curve_or_edge(ctx, "Select second curve or edge"))
    _keep_lit(ctx, [first, second])

    def preview(count):
        if int(count) < 1:
            return None
        return g.make_compound(
            g.tween_curves(first[0], second[0], int(count)))

    group = _TWEEN_STICKY["Group"]
    choices = {"Group": [group, "Yes" if group == "No" else "No"]}
    req = IntReq("Number of tween curves", default=_TWEEN_STICKY["n"],
                 minimum=1, choices=choices,
                 preview_fn=preview)
    req.ghost_faint = True
    n = yield req
    _TWEEN_STICKY["n"] = int(n)
    _TWEEN_STICKY["Group"] = ctx.opt("Group", group)
    try:
        curves = g.tween_curves(first[0], second[0], int(n))
    except g.GeometryError as exc:
        ctx.echo(f"TweenCurves: {exc}")
        return
    made = [ctx.scene.add(c) for c in curves]
    if _TWEEN_STICKY["Group"] == "Yes" and len(made) > 1:
        import uuid
        gid = uuid.uuid4().hex[:8]
        with ctx.scene.batched():
            for o in made:
                ctx.scene.update(o.id, group_id=gid)
    ctx.echo(f"Created {len(curves)} tween curve(s).")
