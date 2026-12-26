"""Solid editing: edge fillets/chamfers, capping, intersection, contours."""

import math
from functools import reduce

from ..core import geometry as g
from .base import CancelCommand, OptionReq, SelectReq, command


def _parse_radius(ctx, text):
    """A radius from typed text: one length, or `start,end` for a linear
    variable fillet, or `u:r;u:r;...` (positions 0..1 along the chain)
    for a SolidWorks-style variable one."""
    from ..utils.units import parse_length
    text = text.strip()
    if ";" in text:
        points = []
        for part in text.split(";"):
            part = part.strip()
            if not part:
                continue
            u, _, r = part.partition(":")
            try:
                u_val = float(u)
            except ValueError:
                return None
            r_val = parse_length(r, ctx.scene.units)
            if r_val is None:
                return None
            points.append((u_val, r_val))
        return points or None
    if "," in text:
        a, _, b = text.partition(",")
        ra = parse_length(a, ctx.scene.units)
        rb = parse_length(b, ctx.scene.units)
        return (ra, rb) if ra and rb else None
    return parse_length(text, ctx.scene.units)


def _echo_largest_fit(ctx, obj, radius, edges=None):
    """After a failed fillet, name the biggest radius that does fit —
    a number beats 'try a smaller value'."""
    if not isinstance(radius, (int, float)):
        return
    best = g.largest_fillet_radius(obj.shape, radius, edges=edges)
    if best:
        ctx.echo(f"{obj.name}: the largest radius that fits is about "
                 f"{best:.3g}.")


def _last_size(chamfer: bool) -> str:
    """The radius or distance used last, on curves or solids, as one
    number: what the next fillet or chamfer opens on."""
    from . import edit
    if chamfer:
        return edit._CHAMFER_STICKY["Distance"].partition(",")[0]
    return edit._FILLET_STICKY["Radius"]


def _keep_size(size, chamfer: bool):
    from . import edit
    if not isinstance(size, (int, float)) or size < 1e-9:
        return
    if chamfer:
        edit._CHAMFER_STICKY["Distance"] = f"{size:g}"
    else:
        edit._FILLET_STICKY["Radius"] = f"{size:g}"


def _edge_size_req(ctx, objs, prompt, build, base=None, chamfer=False):
    """A radius/chamfer distance dragged off the side of what is selected.

    `build(size)` returns the shape to ghost. The drag starts on the surface
    being cut back, so a 1 mm fillet on a 100 mm box is a 1 mm drag.
    Enter takes the size used last; reading the answer remembers it.
    """
    from . import dragging
    from .base import PointReq
    side = tuple(ctx.cplane.xdir)
    if base is None:
        base = dragging.edge_point(objs, side)
    read = dragging.distance_from(base)

    def _ghost(p):
        size = read(p)
        if size < 1e-9:
            return None
        try:
            return build(size)
        except g.GeometryError:
            return None

    def _answer(p):
        size = read(p)
        _keep_size(size, chamfer)
        return size

    req = PointReq(prompt, number_from=(base, side),
                   rubber_from=base, preview_fn=_ghost)
    last = float(_last_size(chamfer))
    if last > 0:
        req.default = tuple(b + last * d for b, d in zip(base, side))
        req.default_text = f"{last:g}"
    return _answer, req


def _subobject_edge_map(ctx):
    """{obj_id: [edge shapes]} from the current sub-object selection."""
    out = {}
    for (obj_id, kind, idx) in ctx.selection.subobjects:
        if kind != "edge":
            continue
        obj = ctx.scene.get(obj_id)
        if obj is None:
            continue
        edges = g.edges_of(obj.shape)
        if 0 <= idx < len(edges):
            out.setdefault(obj_id, []).append(edges[idx])
    return out


@command("filletedge", aliases=("fe",))
def cmd_filletedge(ctx, objs=None):
    """Fillet edges: click the edges to round, Enter, then the radius.
    All picks every edge of the solid clicked on. Edges Ctrl+Shift-picked
    beforehand are taken as they are, and a solid picked whole has every
    edge rounded."""
    # edges held before the command are taken as they are; one clicked
    # at its prompt (here or Fillet's/Chamfer's own) starts the picking
    asked = objs is not None
    if objs is None and not _subobject_edge_map(ctx):
        objs = yield SelectReq("Select edges to fillet, or solids to "
                               "round every edge of",
                               kinds=("solid", "surface"),
                               want_edge=True)
        asked = True
    picked = _subobject_edge_map(ctx)
    if asked and picked:
        yield from _more_edges(ctx, "fillet")
        picked = _subobject_edge_map(ctx)
    if picked:
        yield from _fillet_picked_edges(ctx, picked)
        return
    read, req = _edge_size_req(
        ctx, objs, "Fillet radius for all edges (click, or type a number)",
        lambda r: g.make_compound(
            [g.fillet_edges(o.shape, r) for o in objs]))
    radius = read((yield req))
    if radius < 1e-9:
        ctx.echo("Zero radius, nothing filleted.")
        return
    done = 0
    for o in objs:
        try:
            ctx.scene.replace_shape(o.id, g.fillet_edges(o.shape, radius))
            done += 1
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
            _echo_largest_fit(ctx, o, radius)
            ctx.echo("Try a smaller radius, or click only the edges to "
                     "round.")
    if done:
        ctx.echo(f"Filleted all edges of {done} object(s) at r={radius:g}.")


def _last_picked_edge_middle(ctx):
    """Where a size for picked edges is measured from: on the edge picked
    last, not off the side of the whole object."""
    from . import dragging
    for oid, kind, idx in reversed(ctx.selection.subobjects):
        obj = ctx.scene.get(oid)
        if kind != "edge" or obj is None:
            continue
        edges = g.edges_of(obj.shape)
        if 0 <= idx < len(edges):
            return dragging.curve_middle(edges[idx])
    return None


def _more_edges(ctx, verb: str):
    """After a click took one edge: click more, Enter when done.
    SelectChain adds the rest of the chain each picked edge is in, All
    every sharp edge of the objects they are on, with no Enter after it."""
    from .base import EdgeReq

    def select_chain():
        grown = []
        for oid, kind, idx in ctx.selection.subobjects:
            grown.append((oid, kind, idx))
            obj = ctx.scene.get(oid)
            if kind == "edge" and obj is not None:
                grown += [(oid, "edge", i)
                          for i in g.edge_chain(obj.shape, idx)]
        ctx.selection.set_subobjects(list(dict.fromkeys(grown)))

    def select_all():
        picks = list(ctx.selection.subobjects)
        for oid in dict.fromkeys(oid for oid, _k, _i in picks):
            obj = ctx.scene.get(oid)
            if obj is not None:
                picks += [(oid, "edge", i) for i in g.sharp_edges(obj.shape)]
        ctx.selection.set_subobjects(list(dict.fromkeys(picks)))

    yield EdgeReq(f"Select more edges to {verb}, Enter when done",
                  actions={"SelectChain": select_chain, "All": select_all},
                  finishing=("All",))


def _run_of_curves(ctx, first) -> list:
    """`first` and the open curves that carry on from it end to end, as the
    single lines of an outline do. It stops where more than one meets an end."""
    import math

    def ends(obj):
        return list(g.curve_endpoints(obj.shape))

    loose = [(o, ends(o)) for o in ctx.scene.shown_objects()
             if o.kind == "curve" and ctx.scene.is_selectable(o.id)
             and not g.is_closed_curve(o.shape)]
    run, taken = [first], {first.id}
    open_ends = [(first.id, at) for at in ends(first)]
    while open_ends:
        came_from, at = open_ends.pop()
        met = [(o, pts) for o, pts in loose if o.id != came_from
               and min(math.dist(at, p) for p in pts) <= g.tol()]
        if len(met) != 1 or met[0][0].id in taken:
            continue
        obj, pts = met[0]
        run.append(obj)
        taken.add(obj.id)
        open_ends.append((obj.id, max(pts, key=lambda p: math.dist(at, p))))
    return run


def work_on_all(ctx, objs=None, chamfer=False, size=None):
    """Fillet's and Chamfer's All: one size for every corner of the curves
    and every edge of the solids. A single line or arc given in `objs` brings
    the curves that carry on from it, joined into one as Fillet joins two.
    The size is asked for unless `size` gives it."""
    from ..utils.units import parse_length
    from .base import TextReq
    verb, size_name = (("chamfer", "distance") if chamfer
                       else ("fillet", "radius"))
    if objs is None:
        objs = yield SelectReq(
            f"Select solids, surfaces or polylines to {verb} everywhere",
            kinds=("curve", "solid", "surface"), allow_preselected=False,
            light=True)
        run = []
    else:
        only = objs[0]
        run = (_run_of_curves(ctx, only)
               if only.kind == "curve" and len(g.edges_of(only.shape)) == 1
               and not g.is_closed_curve(only.shape) else [])

    def build(obj, size):
        if obj.kind != "curve":
            return g.fillet_edges(obj.shape, size, chamfer=chamfer)
        corners = g.chamfer_corners if chamfer else g.fillet_corners
        shape = (g.join_curves([o.shape for o in run]) if len(run) > 1
                 else obj.shape)
        made = corners(shape, size)
        if abs(g.curve_length(made) - g.curve_length(shape)) < 1e-9:
            raise g.GeometryError(f"no corner to {verb}")
        return made

    def ghost(text):
        size = parse_length(text, ctx.scene.units)
        if not size or size <= 0:
            return None
        return g.make_compound([build(o, size) for o in objs])

    if not size:
        req = TextReq(f"{verb.capitalize()} {size_name} for all",
                      default=_last_size(chamfer))
        req.preview_fn = ghost
        size = parse_length((yield req), ctx.scene.units)
    if size is None:
        ctx.echo(f"Could not parse the {size_name}.")
        return
    if size <= 0:
        ctx.echo(f"Zero {size_name}, nothing {verb}ed.")
        return
    _keep_size(size, chamfer)
    done = []
    for o in objs:
        try:
            done.append(ctx.scene.replace_shape(o.id, build(o, size)))
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
            if o.kind != "curve" and not chamfer:
                _echo_largest_fit(ctx, o, size)
    if done:
        for o in run[1:]:
            ctx.scene.remove(o.id)
        ctx.select_result([o for o in done if o.kind == "curve"])
        ctx.echo(f"{verb.capitalize()}ed everything on {len(done)} "
                 f"object(s) at {size:g}.")


def _echo_whole_chain(ctx, obj):
    ctx.echo(f"{obj.name}: the edge runs on smoothly and cannot be worked on "
             "alone, so the whole chain was taken.")


def _fillet_picked_edges(ctx, picked):
    from .base import TextReq
    held_picks = list(ctx.selection.subobjects)

    def ghost(text):
        radius = _parse_radius(ctx, text)
        if radius is None:
            return None
        return g.make_compound(
            [g.fillet_picked_edges(ctx.scene.get(oid).shape, radius, edges)[0]
             for oid, edges in picked.items()])

    req = TextReq("Fillet radius (start,end or u:r;u:r for variable)",
                  default=_last_size(chamfer=False))
    req.preview_fn = ghost
    r_text = yield req
    radius = _parse_radius(ctx, r_text)
    if radius is None:
        ctx.echo("Could not parse the radius.")
        return
    if isinstance(radius, (int, float)) and radius <= 0:
        ctx.echo("Zero radius, nothing filleted.")
        return
    _keep_size(radius, chamfer=False)
    transition = "smooth"
    if isinstance(radius, list):
        transition = yield OptionReq(
            "Straight lines between the radius points?",
            options=["Smooth", "Straight"], default="Smooth")
    done = 0
    succeeded = set()
    blamed_picks = {}
    for obj_id, edges in picked.items():
        obj = ctx.scene.get(obj_id)
        span = [idx for (oid, kind, idx) in ctx.selection.subobjects
                if oid == obj_id and kind == "edge"]
        try:
            if isinstance(radius, (int, float)):
                shape, chain = g.fillet_picked_edges(obj.shape, radius, edges)
            else:
                chain = False
                shape = g.fillet_edges(obj.shape, radius, edges=edges,
                                       transition=transition)
            ctx.scene.replace_shape(obj_id, shape)
            if chain:
                _echo_whole_chain(ctx, obj)
            done += len(edges)
            succeeded.add(obj_id)
        except g.GeometryError as exc:
            ctx.echo(f"{obj.name}: {exc}")
            _echo_largest_fit(ctx, obj, radius, edges=edges)
            blamed = getattr(exc, "blamed", None)
            if blamed:
                # the kernel says which chains it choked on: keep
                # exactly those edges selected for the next try
                blamed_picks[obj_id] = [span[k] for k in blamed
                                        if 0 <= k < len(span)]
    ctx.selection.clear()
    remaining = []
    seen = set()
    for s in held_picks:
        if s[0] in succeeded:
            continue
        keep = [(s[0], "edge", i)
                for i in blamed_picks.get(s[0], [])]
        for t in (keep or [s]):
            if t not in seen:
                seen.add(t)
                remaining.append(t)
    ctx.result_subobjects = remaining
    ctx.echo(f"Filleted {done} edge(s).")
    if blamed_picks:
        ctx.echo("The edges the kernel blamed stay selected.")


@command("chamferedge", aliases=("che",))
def cmd_chamferedge(ctx, objs=None):
    """Chamfer edges: click the edges to bevel, Enter, then the distance.
    All picks every edge of the solid clicked on. Edges Ctrl+Shift-picked
    beforehand are taken as they are, and a solid picked whole has every
    edge bevelled."""
    # edges held before the command are taken as they are; one clicked
    # at its prompt (here or Fillet's/Chamfer's own) starts the picking
    asked = objs is not None
    if objs is None and not _subobject_edge_map(ctx):
        objs = yield SelectReq("Select edges to chamfer, or solids to "
                               "bevel every edge of",
                               kinds=("solid", "surface"),
                               want_edge=True)
        asked = True
    picked = _subobject_edge_map(ctx)
    if asked and picked:
        yield from _more_edges(ctx, "chamfer")
        picked = _subobject_edge_map(ctx)
    if picked:
        chosen = [ctx.scene.get(oid) for oid in picked]
        read, req = _edge_size_req(
            ctx, [o for o in chosen if o is not None],
            "Chamfer distance (click, or type a number)",
            lambda d: g.make_compound(
                [g.fillet_picked_edges(ctx.scene.get(oid).shape, d, edges,
                                       chamfer=True)[0]
                 for oid, edges in picked.items()]),
            base=_last_picked_edge_middle(ctx), chamfer=True)
        dist = read((yield req))
        if dist < 1e-9:
            ctx.echo("Zero distance, nothing chamfered.")
            return
        done = 0
        for obj_id, edges in picked.items():
            obj = ctx.scene.get(obj_id)
            try:
                shape, chain = g.fillet_picked_edges(obj.shape, dist, edges,
                                                     chamfer=True)
                ctx.scene.replace_shape(obj_id, shape)
                if chain:
                    _echo_whole_chain(ctx, obj)
                done += len(edges)
            except g.GeometryError as exc:
                ctx.echo(f"{obj.name}: {exc}")
        ctx.selection.clear()
        ctx.echo(f"Chamfered {done} picked edge(s) at {dist:g}.")
        return
    read, req = _edge_size_req(
        ctx, objs, "Chamfer distance (click, or type a number)",
        lambda d: g.make_compound(
            [g.fillet_edges(o.shape, d, chamfer=True) for o in objs]),
        chamfer=True)
    dist = read((yield req))
    if dist < 1e-9:
        ctx.echo("Zero distance, nothing chamfered.")
        return
    done = 0
    for o in objs:
        try:
            ctx.scene.replace_shape(
                o.id, g.fillet_edges(o.shape, dist, chamfer=True))
            done += 1
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
    if done:
        ctx.echo(f"Chamfered {done} object(s) at {dist:g}.")


@command("cap")
def cmd_cap(ctx):
    """Close the holes of open surfaces to make solids. Openings that are
    not quite clean, as a traced or scanned model leaves them, are closed
    within up to ten times the tolerance: slivers and doubled faces are
    tidied away, and faces hanging off the rest are kept as a separate
    object. An opening that is no plane, such as the zigzag foot of a
    spire with gables, is closed with flat pieces, and a curved patch only
    where no flat one fits. Surfaces that adjoin are joined first. The
    command line says how far it had to go."""
    objs = yield SelectReq("Select open surfaces to cap",
                           kinds=("surface", "solid", "compound"))
    if _adjoining(objs):
        # each on its own, a wall would be closed against itself
        ctx.echo("These surfaces adjoin: Join them first, then run Cap.")
        raise CancelCommand
    done = sum(1 for o in objs if cap_open(ctx, o) is not None)
    if done:
        ctx.echo(f"Capped {done} object(s).")


def cap_open(ctx, o):
    """Cap `o` in place and say how far that went: the new object, or None
    where it could not be closed (said on the command line too)."""
    report = {}
    try:
        capped = g.cap_holes(o.shape, report)
    except g.GeometryError as exc:
        ctx.echo(f"{o.name}: {exc}")
        return None
    new = ctx.scene.replace_shape(o.id, capped)
    ctx.echo(f"{o.name} -> {new.kind}.")
    flat = report.get("caps", 0) - report.get("curved", 0)
    if report.get("curved") or (report.get("within") and flat > 1):
        ctx.echo(f"  The opening was not flat: closed with {flat} flat "
                 f"face(s)" + (f" and {report['curved']} curved patch(es)"
                               if report.get("curved") else "") + ".")
    if report.get("within"):
        ctx.echo(f"  Closed within "
                 f"{ctx.scene.format_length(report['within'])}"
                 + (f", {report['dropped']} sliver or doubled face(s) "
                    f"removed" if report["dropped"] else "") + ".")
    loose = report.get("loose") or []
    if loose:
        ctx.scene.add(g.make_compound(loose) if len(loose) > 1
                      else loose[0], layer_id=o.layer_id)
        ctx.echo(f"  {len(loose)} face(s) hanging off it kept as a "
                 f"separate object.")
    return new


def _adjoining(objs) -> bool:
    """Whether some of the picked surfaces share edges with each other."""
    if len(objs) < 2:
        return False
    # copies: sewing widens the tolerances of what it is given in place
    shapes = [g.BRepBuilderAPI_Copy(o.shape).Shape() for o in objs]
    alone = sum(len(g.joined_pieces(s)) for s in shapes)
    try:
        together = g.joined_pieces(g.join_surfaces(shapes))
    except g.GeometryError:
        return False
    return len(together) < alone


@command("intersect", aliases=("int",))
def cmd_intersect(ctx):
    """Curves where surfaces or solids meet, every pair of them at once.

    Objects already selected are intersected right away; the curves come
    back selected.
    """
    objs = yield SelectReq("Select objects to intersect",
                           kinds=("surface", "solid"), min_count=2)
    made = []
    for i, a in enumerate(objs):
        for b in objs[i + 1:]:
            try:
                curves = g.intersect_shapes(a.shape, b.shape)
            except g.GeometryError:
                continue
            made += [ctx.scene.add(c) for c in curves]
    if not made:
        ctx.echo("The objects do not intersect.")
        return
    ctx.select_result(made)
    ctx.echo(f"Created {len(made)} intersection curve(s).")


@command("contour")
def cmd_contour(ctx):
    """Section curves through objects at even spacing along Z, X, Y or the
    CPlane normal."""
    objs = yield SelectReq("Select objects to contour",
                           kinds=("surface", "solid"))
    axis = yield OptionReq("Contour direction",
                           options=["Z", "X", "Y", "CPlane"], default="Z")
    direction = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1),
                 "CPlane": tuple(ctx.cplane.normal)}[axis]
    from . import dragging
    from .base import PointReq
    # the spacing is a step up the contour axis, so it is dragged up that
    # axis from the bottom of the stack: one drag, one visible gap
    start = dragging.edge_point(objs, tuple(-c for c in direction))
    read = dragging.signed_along(start, direction)
    span = dragging.bounds(objs)
    reach = max(abs(h - lo) for lo, h in zip(*span)) if span else 0.0

    def _levels_to(p):
        step = read(p)
        # a hair of spacing over a big solid is thousands of slices; that is
        # not a preview, it is a hang
        if step < 1e-9 or (reach and step < reach / 200):
            return None
        out = []
        for o in objs:
            try:
                for _, curves in g.contour(o.shape, direction, step):
                    out.extend(curves)
            except g.GeometryError:
                return None
        return g.make_compound(out) if out else None

    sp = yield PointReq("Distance between contours (click, or type a number)",
                        axis_lock=(start, direction),
                        number_from=(start, direction),
                        rubber_from=start, preview_fn=_levels_to)
    spacing = read(sp)
    if spacing < 1e-9:
        ctx.echo("Zero spacing — no contours created.")
        return
    layer = ctx.scene.layers.find_by_name("Contours")
    layer_id = layer.id if layer else ctx.scene.layers.create(
        "Contours", (0.95, 0.75, 0.35)).id
    total = 0
    for o in objs:
        try:
            levels = g.contour(o.shape, direction, spacing)
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
            continue
        for _, curves in levels:
            for c in curves:
                ctx.scene.add(c, layer_id=layer_id)
                total += 1
    ctx.scene.notify()
    ctx.echo(f"Created {total} contour curve(s) on layer 'Contours' "
             f"(spacing {spacing:g}).")


def _section_normal(p1, p2, up):
    """The normal of the plane standing on the line from `p1` to `p2`.

    A section line is drawn across the plan and the saw goes down, so the
    plane contains the line and stands square to the construction plane.
    That is what makes the same two points cut vertically in Front and
    horizontally in Top, the way anyone from Rhino expects.

    None when the two points sit on top of each other, or when the line
    runs straight up the construction plane's normal, because neither
    names a plane to cut with.
    """
    import numpy as np
    normal = np.cross(up, np.subtract(p2, p1))
    if np.linalg.norm(normal) < 1e-9:
        return None
    return tuple(float(c) for c in normal)


def _cut_through(obj, point, normal):
    """What the plane takes out of one object.

    A solid gives the filled face, because that is what a section drawing
    shows and what a hatch needs: an outline cannot say which side is
    material, so a pipe would read as two unrelated circles instead of a
    ring of wall with a bore down the middle. A surface has no inside and
    so gives the curve.
    """
    if obj.kind == "solid":
        return g.section_regions(obj.shape, point, normal)
    return g.section_curves(obj.shape, point, normal)


@command("section", aliases=("sec",))
def cmd_section(ctx):
    """Cut the selection with a plane drawn as a line across it.

    You draw the line where the saw goes and get back what it went
    through: the filled face for a solid, the curve for a surface. The
    plane stands on that line and leans with the construction plane.

    The objects you picked are left alone. A section is a drawing of the
    model, not a change to it.
    """
    from .base import PointReq
    objs = yield SelectReq("Select objects to section",
                           kinds=("surface", "solid"))
    up = tuple(ctx.cplane.normal)
    p1 = yield PointReq("Start of section line")

    def _cut_to(p):
        normal = _section_normal(p1, p, up)
        if normal is None:
            return None
        made = []
        for o in objs:
            try:
                made.extend(_cut_through(o, p1, normal))
            except g.GeometryError:
                return None
        return g.make_compound(made) if made else None

    p2 = yield PointReq("End of section line", rubber_from=p1,
                        preview_fn=_cut_to)
    normal = _section_normal(p1, p2, up)
    if normal is None:
        ctx.echo("Those two points do not stand a plane up, so nothing "
                 "was cut.")
        return
    made = []
    for o in objs:
        try:
            made.extend(_cut_through(o, p1, normal))
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
    if not made:
        ctx.echo("The section plane missed everything selected.")
        return
    layer = ctx.scene.layers.find_by_name("Sections")
    layer_id = layer.id if layer else ctx.scene.layers.create(
        "Sections", (0.90, 0.45, 0.45)).id
    with ctx.scene.batched():
        for shape in made:
            ctx.scene.add(shape, layer_id=layer_id)
    ctx.scene.notify()
    ctx.echo(f"Created {len(made)} section piece(s) on layer 'Sections'.")


@command("booleansplit", aliases=("bsplit",))
def cmd_booleansplit(ctx):
    """Split solids with cutters, keeping every piece.

    Closed planar curves and flat surfaces split too, when the cutters are
    closed curves or flat surfaces on the same plane: the part inside the
    cutters and the part outside become separate objects. A curve splits
    into curves, a surface into surfaces.
    """
    from ..core import flat_boolean as flat
    targets = yield SelectReq(
        "Select solids, flat surfaces or closed curves to split",
        kinds=("solid", "surface", "compound", "curve"))
    cutters = yield SelectReq("Select cutting objects",
                              allow_preselected=False)
    made = []
    for t in targets:
        faces = flat.regions_of([t] + cutters)
        if faces is not None:
            on_plane = {o.id for o in flat.coplanar([t] + cutters, faces)}
            tools = [c for c in cutters if c.id in on_plane]
            if not tools:
                ctx.echo(f"{t.name}: no cutter on its plane.")
                continue
            try:
                tool = reduce(g.boolean_union, (faces[c.id] for c in tools))
                as_curves = t.kind == "curve"
                pieces = (flat.pieces(g.boolean_intersection(faces[t.id],
                                                             tool), as_curves)
                          + flat.pieces(g.boolean_difference(faces[t.id],
                                                             tool), as_curves))
            except g.GeometryError as exc:
                ctx.echo(f"{t.name}: {exc}")
                continue
            if not pieces:
                ctx.echo(f"{t.name}: the cutters do not reach it.")
                continue
            for p in pieces:
                made.append(ctx.scene.add(p, layer_id=t.layer_id))
            ctx.scene.remove(t.id)
            continue
        if t.kind != "solid":
            ctx.echo(f"Skipped {t.name}, a flat object splits with closed "
                     "curves or flat surfaces on its plane.")
            continue
        try:
            pieces = g.split_shape(t.shape, [c.shape for c in cutters],
                                   direction=tuple(ctx.cplane.normal))
        except g.GeometryError as exc:
            ctx.echo(f"{t.name}: {exc}")
            continue
        for p in pieces:
            made.append(ctx.scene.add(p, layer_id=t.layer_id))
        ctx.scene.remove(t.id)
    # the pieces stand in for the solid you were holding, so they are what
    # you are holding now and the gumball comes to them
    ctx.select_result(made)
    ctx.echo(f"Split into {len(made)} piece(s).")


@command("mergeallcoplanarfaces", aliases=("mergeallfaces",))
def cmd_merge_all_coplanar_faces(ctx):
    """Fuse coplanar neighbouring faces of each selected polysurface.

    Rhino's MergeAllCoplanarFaces. A union that left a side split along a
    seam reads back as one face, and so does a flat cap over a notch in a
    slightly twisted face. An object with nothing to merge is left alone,
    so running this on a clean box does nothing and says so.
    """
    objs = yield SelectReq("Select solids or surfaces to merge coplanar faces",
                           kinds=("solid", "surface", "compound"))
    from ..core.coplanar import merge_flat, merged_display
    from ..fileio.progress import Cancelled
    removed = 0
    touched = []
    with ctx.progress("Merging coplanar faces", title="Merging") as progress:
        try:
            for i, o in enumerate(objs):
                share = progress.part(i / len(objs), (i + 1) / len(objs),
                                      o.name)
                merged = merge_flat(o.shape, share)
                if merged is None:
                    share.tick(0.5, "Merging")
                    shape = g.unify_same_domain(o.shape)
                    before = len(g.faces_of(o.shape))
                    after = len(g.faces_of(shape))
                    mesh = None
                else:
                    shape = merged.shape
                    before, after = merged.faces_before, merged.faces_after
                    # the faces are where they were, so the picture is
                    mesh = (merged_display(o.mesh, merged)
                            if after < before else None)
                if after >= before:
                    continue
                area = g.known_area(o.shape)
                if area is not None:
                    g.know_area(shape, area)
                share.tick(1.0, "Preparing the display")
                made = ctx.scene.replace_shape(o.id, shape, mesh=mesh)
                made.mesh
                touched.append(made)
                removed += before - after
        except Cancelled:
            ctx.echo("Stopped.")
    if not touched:
        ctx.echo("No coplanar faces to merge.")
        return
    ctx.select_result(touched)
    ctx.echo(f"Merged {removed} coplanar face(s) across {len(touched)} "
             f"object(s).")


@command("pushpull", aliases=("pp", "moveface"))
def cmd_pushpull(ctx):
    """SketchUp-style push/pull: click a face, then drag or type how far.
    Positive pushes the face outward, negative carves inward."""
    from . import dragging
    from .base import PointReq
    picked = yield SelectReq("Select surface to pushpull",
                             kinds=("solid", "surface"), max_count=1,
                             allow_preselected=False, want_face=True)
    obj = picked[0]
    idx = ctx.pick_faces.get(obj.id)
    if idx is None:
        ctx.echo("Click on the face to push or pull.")
        return
    faces = [(obj.id, idx)]
    # the face knows which way it goes, so the drag rides its own normal:
    # out of the solid adds material, into it carves
    first = ctx.scene.get(faces[0][0])
    origin, normal = g.face_point_normal(g.faces_of(first.shape)[faces[0][1]])
    read = dragging.signed_along(origin, normal)

    def _push_to(p):
        v = read(p)
        if abs(v) < 1e-9:
            return None
        made = []
        for obj_id, idx in faces:
            obj = ctx.scene.get(obj_id)
            if obj is None:
                continue
            try:
                made.append(g.push_pull(obj.shape, idx, v))
            except g.GeometryError:
                return None
        return g.make_compound(made) if made else None

    dp = yield PointReq("Distance (drag the face, or type a number — "
                        "positive = outward, negative = cut)",
                        axis_lock=(origin, normal),
                        number_from=(origin, normal),
                        rubber_from=origin, preview_fn=_push_to)
    dist = read(dp)
    if abs(dist) < 1e-9:
        ctx.echo("Zero distance — nothing moved.")
        return
    done = 0
    for obj_id, idx in faces:
        obj = ctx.scene.get(obj_id)
        if obj is None:
            continue
        try:
            ctx.scene.replace_shape(
                obj_id, g.push_pull(obj.shape, idx, dist))
            done += 1
        except g.GeometryError as exc:
            ctx.echo(f"{obj.name}: {exc}")
    ctx.selection.clear()
    if done:
        ctx.echo(f"Push/pulled {done} face(s) by "
                 f"{ctx.scene.format_length(dist)}.")


def _pick_face(ctx, prompt):
    """(object, face index) of the face clicked, or None."""
    picked = yield SelectReq(prompt, kinds=("solid", "surface"), max_count=1,
                             allow_preselected=False, want_face=True)
    obj = picked[0]
    idx = ctx.pick_faces.get(obj.id)
    if idx is None:
        ctx.echo("Click on the face itself.")
        return None
    return obj, idx


@command("splitface", aliases=("sf",))
def cmd_splitface(ctx):
    """Split one face of a solid or polysurface into several, the object
    staying whole: click the face, then pick cutting curves, or press
    Enter and draw a line across it. When one line does not part the
    face yet, a ring say, draw the next until it does. Curves off the face are projected
    onto it. A cut must cross the face from edge to edge or close on it.
    Curves selected beforehand are the cutting curves, so only the face is
    asked for."""
    from .base import PointReq
    held = [o for o in ctx.selection.objects() if o.kind == "curve"]
    picked = yield from _pick_face(ctx, "Select the face to split")
    if picked is None:
        return
    obj, idx = picked
    face = g.faces_of(obj.shape)[idx]
    cutters = held or (yield SelectReq(
        "Select cutting curves (Enter to draw a line)", kinds=("curve",),
        allow_preselected=False, min_count=0, gumball=False))
    if cutters:
        try:
            out = g.split_face(obj.shape, idx, [c.shape for c in cutters])
        except g.GeometryError as exc:
            ctx.echo(f"{obj.name}: {exc}.")
            return
    else:
        out = yield from _split_by_lines(ctx, obj, idx, face)
        if out is None:
            return
    made = len(g.faces_of(out)) - len(g.faces_of(obj.shape)) + 1
    ctx.scene.replace_shape(obj.id, out)
    ctx.selection.clear()
    ctx.echo(f"Split the face into {made} faces.")


def _split_by_lines(ctx, obj, idx, face):
    """The object with the face split by lines drawn across it, or None.
    A ring needs a cut on each side before it comes apart, so lines are
    asked for until the ones drawn so far part the face."""
    from ..core.tessellate import tessellate
    from .base import PointReq
    normal = g.flat_normal(face)
    plane = (g.face_point_normal(face)[0], normal) if normal else None
    lines = []
    while True:
        drawn = tessellate(g.make_compound(lines)) if lines else None
        p1 = yield PointReq(
            "Start of the cutting line" if not lines else
            "Start of the next cutting line, the face is not apart yet "
            "(Enter to stop)",
            pick_plane=plane, allow_empty=bool(lines), standing_ghost=drawn)
        if p1 is None:
            ctx.echo("Nothing split.")
            return None
        p2 = yield PointReq("End of the cutting line", rubber_from=p1,
                            pick_plane=plane, standing_ghost=drawn)
        if math.dist(p1, p2) < 1e-9:
            ctx.echo("Both ends are the same point, draw the line again.")
            continue
        lines.append(g.make_line(p1, p2))
        try:
            return g.split_face(obj.shape, idx, lines)
        except g.GeometryError as exc:
            ctx.echo(f"{obj.name}: {exc}.")


_INSET_STICKY = {"distance": None}


@command("insetface", aliases=("inset",))
def cmd_insetface(ctx):
    """Inset a flat face: a smaller copy of it is cut into the face, its
    outline the same distance inside all round, holes grown by as much.
    Straight outlines are joined to it at the corners, so the ring parts
    into trapezoids and the arrow lifts the inner face into a frustum.
    Drag inside the face or type the distance. The object stays whole,
    and pushpull then raises or sinks the inner face."""
    from .base import PointReq
    picked = yield from _pick_face(ctx, "Select the face to inset")
    if picked is None:
        return
    obj, idx = picked
    face = g.faces_of(obj.shape)[idx]
    normal = g.flat_normal(face)
    if normal is None:
        ctx.echo("Only a flat face can be inset.")
        return
    rim = g.make_compound(g.edges_of(face))

    def _distance(p):
        if isinstance(p, float):
            return p
        return g.distance_point_to_shape(rim, p)

    def _ghost(p):
        try:
            return g.inset_outline(face, _distance(p))
        except (g.GeometryError, TypeError, ValueError):
            return None

    last = _INSET_STICKY["distance"]
    p = yield PointReq(
        "Inset distance (drag inside the face, or type a number)"
        + (f" <{ctx.scene.format_length(last)}>" if last else ""),
        pick_plane=(g.face_point_normal(face)[0], normal),
        allow_number=True, allow_empty=last is not None,
        preview_fn=_ghost,
        readout_fn=lambda p: ctx.scene.format_length(_distance(p)))
    d = last if p is None else _distance(p)
    try:
        out = g.inset_face(obj.shape, idx, d)
    except g.GeometryError as exc:
        ctx.echo(f"{obj.name}: {exc}.")
        return
    _INSET_STICKY["distance"] = d
    ctx.scene.replace_shape(obj.id, out)
    ctx.selection.clear()
    ctx.echo(f"Inset the face by {ctx.scene.format_length(d)}. Pushpull "
             "the inner face to raise or sink it.")


def _pick_holes(ctx, verb):
    """{obj_id: (closed, cut, added)} for the holes whose edges are
    picked."""
    if not _subobject_edge_map(ctx):
        picked = []
        while True:
            prompt = (f"Select an edge of the hole to {verb}" if not picked
                      else f"Select another hole to {verb}, Enter when done")
            yield SelectReq(prompt, kinds=("solid",), want_edge=True,
                            allow_preselected=False, gumball=False,
                            min_count=1 if not picked else 0)
            clicked = [s for s in ctx.selection.subobjects
                       if s[1] == "edge" and s not in picked]
            if not clicked:
                break
            for obj_id, _kind, idx in clicked:
                obj = ctx.scene.get(obj_id)
                picked += [(obj_id, "edge", i)
                           for i in g.hole_loop(obj.shape, idx)
                           if (obj_id, "edge", i) not in picked]
            ctx.selection.set_subobjects(picked)
        ctx.selection.set_subobjects(picked)
    holes = {}
    for obj_id, edges in _subobject_edge_map(ctx).items():
        obj = ctx.scene.get(obj_id)
        if obj is None or obj.kind != "solid":
            continue
        try:
            holes[obj_id] = g.hole_feature(obj.shape, edges)
        except g.GeometryError as exc:
            ctx.echo(f"{obj.name}: {exc}")
    ctx.selection.set_subobjects([])
    if not holes:
        ctx.echo("Click an edge of a hole, boss or pocket in a solid.")
    return holes


def _hole_edges(holes):
    """The edges of the picked holes, meshed once: what their ghost is."""
    from ..core.tessellate import tessellate
    return tessellate(g.make_compound(
        [e for _closed, cut, added in holes.values()
         for v in (cut, added) if v is not None for e in g.edges_of(v)]))


def _hole_base(prompt, mesh):
    from .base import PointReq
    return PointReq(prompt, preview_fn=lambda _p: mesh, standing_ghost=mesh,
                    ghost_on_top=True)


def _hole_target(prompt, p1, mesh, allow_empty=False):
    """The point to put the holes at, their edges ghosted there and seen
    through the solid they are in."""
    from .base import PointReq

    def _ghost(p):
        return mesh.shifted(tuple(b - a for a, b in zip(p1, p)))

    return PointReq(prompt, rubber_from=p1, preview_fn=_ghost,
                    standing_ghost=mesh, allow_empty=allow_empty,
                    ghost_on_top=True)


def _put_holes(ctx, holes, offset, move):
    """Put the holes at `offset` into every solid they reach there; a
    moved hole leaves its own solid closed. The number of solids changed."""
    done = 0
    for o in ctx.scene.selectable_objects():
        if o.kind != "solid":
            continue
        source = move and o.id in holes
        shape = holes[o.id][0] if source else o.shape
        changed = source
        try:
            for _closed, cut, added in holes.values():
                out = g.place_hole(shape, cut, added, offset)
                if out is not None:
                    shape, changed = out, True
        except g.GeometryError as exc:
            ctx.echo(f"{o.name}: {exc}")
            continue
        if changed:
            ctx.scene.replace_shape(o.id, shape)
            done += 1
    return done


@command("movehole")
def cmd_movehole(ctx):
    """Move holes, bosses or pockets of a solid: click an edge of each,
    Enter, then the point to move from and the point to move to, on the
    same solid or another. The place they leave is closed."""
    holes = yield from _pick_holes(ctx, "move")
    if not holes:
        return
    mesh = _hole_edges(holes)
    p1 = yield _hole_base("Point to move the hole from", mesh)
    p2 = yield _hole_target("Point to move the hole to", p1, mesh)
    offset = tuple(b - a for a, b in zip(p1, p2))
    done = _put_holes(ctx, holes, offset, move=True)
    if done:
        ctx.echo(f"Moved the holes, {done} solid(s) changed.")


@command("copyhole")
def cmd_copyhole(ctx):
    """Copy holes, bosses or pockets of a solid: click an edge of each,
    Enter, then the point to copy from and as many points to copy to as
    wanted, on the same solid or others, Enter when done."""
    holes = yield from _pick_holes(ctx, "copy")
    if not holes:
        return
    mesh = _hole_edges(holes)
    p1 = yield _hole_base("Point to copy the hole from", mesh)
    count = 0
    while True:
        p2 = yield _hole_target("Point to copy the hole to (Enter to "
                                "finish)", p1, mesh,
                                allow_empty=count > 0)
        if p2 is None:
            break
        offset = tuple(b - a for a, b in zip(p1, p2))
        if not _put_holes(ctx, holes, offset, move=False):
            ctx.echo("The hole reaches no solid there.")
            continue
        count += 1
    ctx.echo(f"Copied the holes {count} time(s).")


_DRAFT_STICKY = {"DraftAngle": "3", "Neutral": "Bottom", "Pull": "CPlane"}


def _draft_choices() -> dict:
    """The options as they stand, the remembered value first."""
    neutral = [_DRAFT_STICKY["Neutral"]] + [
        n for n in ("Bottom", "Top", "Plane") if n != _DRAFT_STICKY["Neutral"]]
    pull = [_DRAFT_STICKY["Pull"]] + [
        p for p in ("CPlane", "Pick") if p != _DRAFT_STICKY["Pull"]]
    return {"DraftAngle": [_DRAFT_STICKY["DraftAngle"]],
            "Neutral": neutral, "Pull": pull}


@command("draftangle", aliases=("adddraft",))
def cmd_draftangle(ctx):
    """Give a whole solid a draft angle in one go, as ArtCAM's Add Draft
    does: every side standing steeper than the angle to the CPlane's Z
    leans to exactly that angle, holes widen the same way, so the part
    comes out of a mould. DraftAngle is set while selecting, a number
    typed there sets it, and Enter drafts at once. Neutral sets where each
    side keeps its size: Bottom keeps its foot, so a boss keeps the outline
    it stands on, Top keeps its top edge and widens the foot, Plane asks
    for a point the one neutral plane runs through. Pull=Pick asks for two
    points giving the pull direction in place of the CPlane's Z. With
    solids selected beforehand the angle is asked instead. Faces picked
    beforehand with Ctrl+Shift are drafted alone, steep or not. Faces the
    kernel cannot lean, such as a sphere's, stay as they were."""
    from .base import NumberReq, PointReq
    held = {oid: idxs for oid, idxs in ctx.held_parts().get("face", {}).items()
            if getattr(ctx.scene.get(oid), "kind", None) == "solid"}
    preselected = any(o.kind == "solid" for o in ctx.selection.objects())
    if held:
        objs = [ctx.scene.get(oid) for oid in held]
        ctx.selection.clear()
    else:
        objs = yield SelectReq("Select solids to draft", kinds=("solid",),
                               choices=_draft_choices(),
                               number_option="DraftAngle")
    pull = tuple(float(v) for v in ctx.cplane.normal)
    neutral_at = None

    def _neutral():
        if ctx.opt("Neutral", _DRAFT_STICKY["Neutral"]) == "Plane":
            return neutral_at if neutral_at is not None else (
                tuple(float(v) for v in ctx.cplane.origin))
        return ctx.opt("Neutral", _DRAFT_STICKY["Neutral"])

    def _drafted(angle):
        out = []
        for o in objs:
            try:
                out.append((o, *g.draft_solid(o.shape, pull, angle,
                                              _neutral(), held.get(o.id))))
            except g.GeometryError as exc:
                out.append((o, exc, 0, 0))
        return out

    def _preview(value):
        try:
            angle = float(value)
        except (TypeError, ValueError):
            return None
        if not 0.0 < angle < 90.0:
            return None
        shapes = [r for _o, r, d, _s in _drafted(angle)
                  if not isinstance(r, Exception) and d]
        return g.make_compound(shapes) if shapes else None

    if held or preselected:
        while True:
            angle = float((yield NumberReq(
                "Draft angle in degrees",
                default=float(_DRAFT_STICKY["DraftAngle"]),
                choices={k: v for k, v in _draft_choices().items()
                         if k != "DraftAngle"},
                preview_fn=_preview)))
            if 0.0 < angle < 90.0:
                break
            ctx.echo("The draft angle must lie between 0 and 90 degrees.")
    else:
        try:
            angle = float(ctx.opt("DraftAngle", _DRAFT_STICKY["DraftAngle"]))
        except ValueError:
            angle = -1.0
        if not 0.0 < angle < 90.0:
            ctx.echo("The draft angle must lie between 0 and 90 degrees.")
            return
    _DRAFT_STICKY["DraftAngle"] = f"{angle:g}"
    for key in ("Neutral", "Pull"):
        _DRAFT_STICKY[key] = ctx.opt(key, _DRAFT_STICKY[key])
    if _DRAFT_STICKY["Pull"] == "Pick":
        base = yield PointReq("Base of the pull direction")
        tip = yield PointReq("Direction the part comes out of the mould",
                             rubber_from=base)
        d = tuple(b - a for a, b in zip(base, tip))
        if math.sqrt(sum(v * v for v in d)) < 1e-9:
            ctx.echo("The pull direction has no length.")
            return
        pull = d
    if _DRAFT_STICKY["Neutral"] == "Plane":
        def _preview_at(p):
            nonlocal neutral_at
            was, neutral_at = neutral_at, tuple(float(v) for v in p)
            try:
                return _preview(angle)
            finally:
                neutral_at = was

        neutral_at = tuple(float(v) for v in (yield PointReq(
            "Point on the neutral plane, where the faces keep their size",
            preview_fn=_preview_at)))
    done = faces = 0
    for o, result, drafted, skipped in _drafted(angle):
        if isinstance(result, Exception):
            ctx.echo(f"{o.name}: {result}.")
            continue
        if not drafted:
            ctx.echo(f"{o.name}: no side stands steeper than {angle:g}°.")
            continue
        ctx.scene.replace_shape(o.id, result)
        done += 1
        faces += drafted
        if skipped:
            ctx.echo(f"{o.name}: {skipped} face(s) could not be leant "
                     "and stay as they were.")
    if done and held:
        ctx.echo(f"Drafted {faces} face(s) by {angle:g}°.")
    elif done:
        ctx.echo(f"Drafted {done} solid(s) by {angle:g}°.")
