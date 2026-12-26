"""Surface creation commands."""

import numpy as np

from ..core import geometry as g
from .base import (NumberReq, PointReq, SelectReq, aimed_along, command,
                   frame_sides, square_off)


def _corner_surface(pts):
    """The surface the corners make, or None while they make none."""
    try:
        return g.corner_surface(pts)
    except g.GeometryError:
        return None


@command("plane", aliases=("rectsrf",))
def cmd_plane(ctx):
    """A rectangular plane corner to corner; or 3Points from an edge."""
    c1 = yield PointReq("First corner", extra_options=("3Points",))
    if c1 == "3Points":
        yield from _plane_from_edge(ctx)
        return
    cp = ctx.cplane

    def _plane_to(p):
        u1, v1, w1 = cp.from_world(c1)
        u2, v2, _w = cp.from_world(p)
        return _corner_surface([cp.to_world(u1, v1, w1),
                                cp.to_world(u2, v1, w1),
                                cp.to_world(u2, v2, w1),
                                cp.to_world(u1, v2, w1)])

    c2 = yield PointReq("Other corner", rubber_from=c1, preview_fn=_plane_to,
                        rubber_sides=frame_sides(c1, cp),
                        pick_plane=(tuple(c1), tuple(cp.normal)))
    shape = _plane_to(c2)
    if shape is None:
        ctx.echo("Zero width, no plane created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name}.")


@command("plane3pt", aliases=("3ptplane", "plane3points"))
def cmd_plane3pt(ctx):
    """A rectangular plane from one edge and a width square off it."""
    yield from _plane_from_edge(ctx)


def _plane_from_edge(ctx):
    """One edge, then how far the plane reaches square off it, picked
    along the axis square to the edge on the CPlane."""
    a = yield PointReq("Start of edge")
    b = yield PointReq("End of edge", rubber_from=a)
    pa, pb = np.asarray(a, float), np.asarray(b, float)
    edge = pb - pa
    length2 = float(edge @ edge)
    if length2 < 1e-18:
        ctx.echo("Zero edge, no plane created.")
        return

    def _plane_to(p):
        off = np.asarray(p, float) - pa
        off -= edge * float(off @ edge) / length2
        return _corner_surface([pa, pb, pb + off, pa + off])

    side = np.cross(np.asarray(ctx.cplane.normal, float), edge)
    if np.linalg.norm(side) < 1e-12:        # an edge standing up off the plane
        side = np.asarray(ctx.cplane.xdir, float)
    side /= np.linalg.norm(side)
    c = yield PointReq("Width (click, or type a number)",
                       axis_lock=(tuple(b), tuple(float(x) for x in side)),
                       rubber_pts=[a, b], preview_fn=_plane_to,
                       number_from=square_off(ctx, a, b, side),
                       newest_snaps=True)
    shape = _plane_to(c)
    if shape is None:
        ctx.echo("Zero width, no plane created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name}.")


@command("srfpt", aliases=("cornersrf", "surfacefrompoints"))
def cmd_srfpt(ctx):
    """A surface from 3 or 4 corners; Enter after the third makes a triangle."""
    prompts = ("First corner", "Second corner", "Third corner",
               "Fourth corner (Enter or right-click for three)")
    pts = []
    while len(pts) < 4:
        n = len(pts)
        p = yield PointReq(
            prompts[n],
            rubber_from=pts[0] if n == 1 else None,
            rubber_pts=list(pts) if n >= 2 else None,
            allow_empty=n == 3,
            preview_fn=((lambda q, done=list(pts): _corner_surface(done + [q]))
                        if n >= 2 else None))
        if p is None:
            break
        pts.append(p)
    shape = _corner_surface(pts)
    if shape is None:
        ctx.echo("The corners make no surface, none created.")
        return
    obj = ctx.add(shape)
    ctx.echo(f"Created {obj.name}.")


def _extrude_direction(ctx, objs):
    """Along the normal of the first flat surface or flat curve, so what
    stands grows sideways rather than up its own plane; the CPlane's when
    nothing picked has a plane of its own, as a straight line."""
    up = np.asarray(ctx.cplane.normal, float)
    for o in objs:
        n = (g.flat_normal(o.shape) if o.kind == "surface"
             else g.curve_normal(o.shape))
        if n is None:
            continue
        n = np.asarray(n, float)
        lean = float(n @ up)
        if abs(lean) > 1.0 - 1e-12:
            return tuple(float(v) for v in up)
        if o.kind == "curve" and abs(lean) < 1e-3:
            # a standing curve has no front: always the same way, whichever
            # way it was drawn
            lean = n[int(np.argmax(np.abs(n)))]
        return tuple(float(v) for v in (-n if lean < 0 else n))
    return tuple(float(v) for v in up)


def _ask_direction(ctx, automatic):
    """An axis, two points, or Automatic; None when the points coincide."""
    axes = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
    a = yield PointReq("Start of direction",
                       extra_options=(*axes, "Automatic"))
    if a == "Automatic":
        return automatic
    if isinstance(a, str):
        return axes[a]
    b = yield PointReq("End of direction", rubber_from=a)
    way = np.subtract(b, a).astype(float)
    length = float(np.linalg.norm(way))
    if length < 1e-9:
        ctx.echo("The two points are the same, direction unchanged.")
        return None
    return tuple(float(v) for v in way / length)


def _extrudes_flat(obj, direction) -> bool:
    """Would extruding it that way make nothing but a flat overlap?"""
    from ..core.text import TextShape
    text = isinstance(obj.shape, TextShape)
    if not text and g.sweep_adds_nothing(obj.shape, direction):
        return True
    if obj.kind == "curve" and (text or g.is_closed_curve(obj.shape)):
        n = g.curve_normal(obj.shape)
        return n is not None and abs(float(np.dot(n, direction))) < 1e-6
    return False


@command("extrude", aliases=("ext", "extrudecrv", "extrudesrf"))
def cmd_extrude(ctx):
    """Extrude curves or surfaces straight out, by dragging or typing a
    distance. Flat ones go out along their own normal; Direction sets
    another way by two points or an axis. Cap, BothSides and KeepOriginal
    options."""
    from ..core.text import TextShape
    picked = yield SelectReq("Select curves or surfaces to extrude",
                             kinds=("curve", "surface"))
    automatic = direction = _extrude_direction(ctx, picked)

    def _make(dist, cap):
        both = ctx.opt("BothSides", "No") == "Yes"
        shapes = []
        for c in curves:
            shape = c.shape
            if both:
                shape = g.translate(shape,
                                    tuple(-d * dist for d in direction))
            shapes.append(shape)
        return g.extrude_profiles(shapes, direction,
                                  dist * (2 if both else 1), cap=cap)

    def _cap():
        return closed and ctx.opt("Cap", "Yes") == "Yes"

    def _dist_of(p):
        return sum((c - b) * d for c, b, d in zip(p, base, direction))

    def _preview(p):
        d = _dist_of(p)
        if abs(d) < 1e-9:
            return None
        try:
            return g.make_compound(_make(d, cap=_cap()))
        except g.GeometryError:
            pass
        try:
            return g.make_compound(_make(d, cap=False))
        except g.GeometryError:
            return None

    while True:
        flat = [c for c in picked if _extrudes_flat(c, direction)]
        curves = [c for c in picked if c not in flat]
        if flat:
            ctx.echo(f"Left out, as extruding would add nothing to what lies "
                     f"along the direction: {', '.join(c.name for c in flat)}.")
        if curves:
            closed = any(isinstance(c.shape, TextShape)
                         or g.is_closed_curve(c.shape) for c in curves)
            base = g.centroid(curves[0].shape)
            choices = {"BothSides": ["No", "Yes"],
                       "KeepOriginal": ["Yes", "No"]}
            if closed:
                choices = {"Cap": ["Yes", "No"], **choices}
            dp = yield PointReq(
                "Extrusion distance (click, or type a number)",
                axis_lock=(base, direction),
                number_from=aimed_along(ctx, base, direction),
                rubber_from=base, choices=choices,
                extra_options=("Direction",),
                preview_fn=_preview)
            if dp != "Direction":
                break
        way = yield from _ask_direction(ctx, automatic)
        direction = way or direction
    dist = _dist_of(dp)
    if abs(dist) < 1e-9:
        ctx.echo("Zero distance — nothing extruded.")
        return
    cap = _cap()
    both = ctx.opt("BothSides", "No") == "Yes"
    keep = ctx.opt("KeepOriginal", "Yes") == "Yes"
    made = [ctx.scene.add(s) for s in _make(dist, cap)]
    if not keep:
        solids = [o.shape for o in made if o.kind == "solid"]
        for c in curves + [f for f in flat if f.kind == "surface" and solids
                           and g.swallowed_by(f.shape, solids)]:
            ctx.scene.remove(c.id)
    elif ctx.scene.record_history and not both:
        for result_index, o in enumerate(made):
            ctx.scene.add_record("extrude", [c.id for c in curves], o.id,
                                 direction=list(direction),
                                 dist=float(dist), cap=cap,
                                 result_index=result_index)
    ctx.echo(f"Extruded {len(made)} object(s): "
             + ", ".join(o.name for o in made))


_last_taper = [3.0]


@command("extrudetapered", aliases=("extrudecrvtapered", "taperext"))
def cmd_extrudetapered(ctx):
    """Extrude closed curves or flat surfaces into solids whose sides lean
    in by a draft angle towards the far end, ready to come out of a mould;
    holes widen as the outside narrows, a negative angle flares the sides.
    Asked past the point where the sides meet, it extrudes as far as they
    still make a solid. DraftAngle changes the angle while picking the distance; KeepOriginal
    option."""
    profiles = yield SelectReq("Select closed curves or flat surfaces",
                               kinds=("curve", "surface"))
    if any(p.kind == "curve" and not g.is_closed_curve(p.shape)
           for p in profiles):
        ctx.echo("Only closed curves can be extruded tapered.")
        return
    def _ask_angle():
        while True:
            value = yield NumberReq("Draft angle in degrees",
                                    default=_last_taper[0])
            if -90.0 < float(value) < 90.0:
                _last_taper[0] = float(value)
                return float(value)
            ctx.echo("The draft angle must lie between -90 and 90 degrees.")

    angle = yield from _ask_angle()
    direction = _extrude_direction(ctx, profiles)
    base = g.centroid(profiles[0].shape)
    shapes = [p.shape for p in profiles]

    def _dist_of(p):
        return sum((c - b) * d for c, b, d in zip(p, base, direction))

    reach = {}                  # (angle, way) -> the farthest that held

    def _tapered(d):
        key = (angle, d > 0)
        if key in reach and abs(d) >= abs(reach[key]):
            solids = g.extrude_tapered(shapes, direction, reach[key], angle)
            return [g.drop_sliver_faces(s) for s in solids], reach[key]
        solids, got = g.extrude_tapered_upto(shapes, direction, d, angle)
        if got != d:
            reach[key] = got
        return solids, got

    def _preview(p):
        d = _dist_of(p)
        if abs(d) < 1e-9:
            return None
        try:
            return g.make_compound(_tapered(d)[0])
        except g.GeometryError:
            return None

    while True:
        dp = yield PointReq(
            "Extrusion distance (click, or type a number)",
            axis_lock=(base, direction),
            number_from=aimed_along(ctx, base, direction),
            rubber_from=base, choices={"KeepOriginal": ["Yes", "No"]},
            extra_options=(f"DraftAngle={angle:g}",),
            preview_fn=_preview)
        if isinstance(dp, str) and dp.startswith("DraftAngle"):
            angle = yield from _ask_angle()
            continue
        break
    dist = _dist_of(dp)
    if abs(dist) < 1e-9:
        ctx.echo("Zero distance, nothing extruded.")
        return
    try:
        solids, got = _tapered(dist)
    except g.GeometryError as exc:
        ctx.echo(f"{exc}.")
        return
    if got != dist:
        ctx.echo(f"The sides meet at {abs(got):g}, extruded that far.")
    made = [ctx.scene.add(s) for s in solids]
    if ctx.opt("KeepOriginal", "Yes") == "No":
        for p in profiles:
            ctx.scene.remove(p.id)
    ctx.echo(f"Extruded {len(made)} object(s) tapered by {angle:g}°: "
             + ", ".join(o.name for o in made))


@command("revolve", aliases=("rev",))
def cmd_revolve(ctx):
    """Revolve a curve around an axis by an angle."""
    curves = yield SelectReq("Select curve to revolve", kinds=("curve",),
                             max_count=1)
    p1 = yield PointReq("Start of revolve axis")
    p2 = yield PointReq("End of revolve axis", rubber_from=p1)
    angle = yield NumberReq("Angle in degrees", default=360.0)
    axis_dir = tuple(b - a for a, b in zip(p1, p2))
    srf = g.revolve(curves[0].shape, p1, axis_dir, angle)
    obj = ctx.scene.add(srf)
    if ctx.scene.record_history:
        ctx.scene.add_record("revolve", [curves[0].id], obj.id,
                             origin=list(p1), axis=list(axis_dir),
                             angle=float(angle))
    ctx.echo(f"Created {obj.name}.")


@command("loft")
def cmd_loft(ctx):
    """Surface through two or more profile curves in order; Style Normal or
    Ruled."""
    curves = yield SelectReq("Select 2 or more profile curves in order",
                             kinds=("curve",), min_count=2,
                             choices={"Style": ["Normal", "Ruled"]})
    srf = g.loft([c.shape for c in curves],
                 ruled=(ctx.opt("Style", "Normal") == "Ruled"))
    obj = ctx.scene.add(srf)
    if ctx.scene.record_history:
        ctx.scene.add_record("loft", [c.id for c in curves], obj.id,
                             ruled=(ctx.opt("Style", "Normal") == "Ruled"))
    ctx.echo(f"Lofted {len(curves)} curves into {obj.name}.")


@command("planarsrf", aliases=("planar", "planesrf"))
def cmd_planar(ctx):
    """Planar surfaces from closed planar curves."""
    curves = yield SelectReq("Select closed planar curves", kinds=("curve",))
    made = []
    for c in curves:
        made.append(ctx.scene.add(g.planar_face(c.shape)))
    # the curves stay picked: they are still the outline, and the next step
    # is as often done to them as to the surface
    ctx.select_result(curves)
    ctx.echo(f"Created {len(made)} planar surface(s).")


@command("sweep1", aliases=("sweep",))
def cmd_sweep1(ctx):
    """Sweep a profile curve along one rail."""
    rails = yield SelectReq("Select rail curve", kinds=("curve",), max_count=1)
    profiles = yield SelectReq("Select profile curve", kinds=("curve",),
                               max_count=1, allow_preselected=False)
    srf = g.sweep1(profiles[0].shape, rails[0].shape)
    obj = ctx.scene.add(srf)
    ctx.echo(f"Created {obj.name}.")


@command("offsetsrf")
def cmd_offsetsrf(ctx):
    """Offset surfaces along their normal, by dragging or typing a distance."""
    objs = yield SelectReq("Select surfaces to offset",
                           kinds=("surface", "solid"))

    from . import dragging
    from .base import PointReq
    # a surface offset runs along its own normal, so that is the way to drag
    origin, normal = g.face_point_normal(g.faces_of(objs[0].shape)[0])
    read = dragging.signed_along(origin, normal)

    def _preview(p):
        d = read(p)
        if abs(d) < 1e-9:
            return None
        try:
            return g.make_compound(
                [g.offset_surface(o.shape, d) for o in objs])
        except g.GeometryError:
            return None

    dp = yield PointReq("Offset distance (click a side, or type a number)",
                        axis_lock=(origin, normal),
                        number_from=(origin, normal),
                        rubber_from=origin, preview_fn=_preview)
    dist = read(dp)
    if abs(dist) < 1e-9:
        ctx.echo("Zero offset — nothing created.")
        return
    made = []
    for o in objs:
        made.append(ctx.scene.add(g.offset_surface(o.shape, dist),
                                  layer_id=o.layer_id))
    ctx.echo(f"Offset {len(made)} surface(s).")


def _held_solid_faces(ctx) -> dict:
    """{obj_id: [face index, ...]} for Ctrl+Shift-clicked faces of solids."""
    held = ctx.held_parts().get("face", {})
    return {oid: idxs for oid, idxs in held.items()
            if ctx.scene.get(oid).kind == "solid"}


@command("shell")
def cmd_shell(ctx):
    """Hollow a solid, leaving it open at the face(s) you pick.

    Click a solid on the face to take away, or Ctrl+Shift-click several
    faces first (before or during the prompt) to open more than one."""
    # read before asking: a select prompt clears the selection
    open_faces = _held_solid_faces(ctx)
    if open_faces:
        objs = [ctx.scene.get(oid) for oid in open_faces]
    else:
        objs = yield SelectReq(
            "Select the face to open (click it on the solid; Ctrl+Shift-"
            "click for several)", kinds=("solid",), want_point=True,
            allow_preselected=False)
        open_faces = _held_solid_faces(ctx)
        for o in objs:
            at = ctx.pick_points.get(o.id)
            if o.id not in open_faces and at is not None:
                open_faces[o.id] = [g.face_index_near(o.shape, at)]
        objs = list({o.id: o for o in objs
                     + [ctx.scene.get(oid) for oid in open_faces]}.values())
        if not open_faces:
            ctx.echo("No face picked — click the solid on the face to open. "
                     "Shelling closed (sealed void inside).")
    from . import dragging
    from .base import PointReq
    # measured off the wall being thickened, so a 1 mm wall is a 1 mm drag
    side = tuple(ctx.cplane.xdir)
    base = dragging.edge_point(objs, side)
    read = dragging.distance_from(base)

    def _shell_to(p):
        t = read(p)
        if t < 1e-9:
            return None
        try:
            return g.make_compound([
                g.shell_solid(o.shape, t, open_faces.get(o.id, ()))
                for o in objs])
        except g.GeometryError:
            return None

    tp = yield PointReq("Wall thickness (click, or type a number)",
                        number_from=(base, side), rubber_from=base,
                        preview_fn=_shell_to)
    thickness = read(tp)
    if thickness < 1e-9:
        ctx.echo("Zero thickness — nothing shelled.")
        return
    for o in objs:
        ctx.scene.replace_shape(o.id, g.shell_solid(
            o.shape, thickness, open_faces.get(o.id, ())))
    # the face indices belong to the old shapes
    ctx.selection.clear()
    ctx.echo(f"Shelled {len(objs)} solid(s) with wall {thickness:g}.")


@command("sweep2")
def cmd_sweep2(ctx):
    """Sweep a profile curve along two rails."""
    rail1 = yield SelectReq("Select first rail", kinds=("curve",),
                            max_count=1)
    rail2 = yield SelectReq("Select second rail", kinds=("curve",),
                            max_count=1, allow_preselected=False)
    profiles = yield SelectReq("Select profile curve", kinds=("curve",),
                               max_count=1, allow_preselected=False)
    srf = g.sweep2(profiles[0].shape, rail1[0].shape, rail2[0].shape)
    obj = ctx.scene.add(srf)
    ctx.echo(f"Created {obj.name}.")
