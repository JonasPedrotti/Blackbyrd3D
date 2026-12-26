"""Boolean operations."""

from functools import reduce

from ..core import flat_boolean as flat
from ..core import geometry as g
from .base import CancelCommand, SelectReq, command
from .regions import coplanar_curves, pick_regions

_SOLIDISH = ("solid", "surface", "compound")


def _place(ctx, obj, shape) -> list:
    """Put a boolean's result where `obj` was, one object per loose piece.

    A cut that falls right through hands back a compound with a solid in it
    per piece, and keeping that as one object is what let a bar go on being
    a single bar after being sawn in half: one name, one gumball between
    the halves, and both moving together. Anything still joined comes back
    as a single solid and is placed as one object, so this only ever
    separates what is genuinely no longer connected.

    The first piece keeps the id, so a name, a layer and anything built
    from this object survive the cut rather than being replaced by
    strangers.
    """
    pieces = g.loose_pieces(shape)
    if not pieces:
        return [ctx.scene.replace_shape(obj.id, shape)]
    out = [ctx.scene.replace_shape(obj.id, pieces[0])]
    out.extend(ctx.scene.add(p, layer_id=obj.layer_id) for p in pieces[1:])
    return out


# What you cut with stays where it was unless asked; what you cut from is
# cut in place either way, so no copy of it is left standing.
_DELETE_INPUT = {"DeleteInput": ["No", "Yes"]}

# Closed curves and flat surfaces boolean too, with each other, so a hole
# can be cut in a plate with a circle without making a surface first.
_OPERANDS = _SOLIDISH + ("curve",)


def _on_one_plane(ctx, objs, faces):
    """The objects lying on the first one's plane, the rest skipped."""
    kept = flat.coplanar(objs, faces)
    ids = {o.id for o in kept}
    for o in objs:
        if o.id not in ids:
            ctx.echo(f"Skipped {o.name}, not on the plane of the others.")
    return kept


def _without_curves(ctx, objs):
    """A solid boolean has no use for curves: say so and leave them out."""
    kept = []
    for o in objs:
        if o.kind == "curve":
            ctx.echo(f"Skipped {o.name}, curves only boolean with closed "
                     "curves and flat surfaces.")
        else:
            kept.append(o)
    return kept


def _place_flat(ctx, obj, shape, as_curves: bool) -> list:
    """A flat result where `obj` was: one surface per separate face, or
    with `as_curves` one curve per outline, holes included. `obj` is
    removed when nothing of it is left."""
    pieces = flat.pieces(shape, as_curves)
    if not pieces:
        ctx.scene.remove(obj.id)
        return []
    out = [ctx.scene.replace_shape(obj.id, pieces[0])]
    out.extend(ctx.scene.add(p, layer_id=obj.layer_id) for p in pieces[1:])
    return out


def _flat_fold(ctx, op, objs, faces, verb: str):
    """Union or intersection of flat objects on one plane, in place of the
    first. Curves come back as curves, anything with a surface in it as a
    surface."""
    objs = _on_one_plane(ctx, objs, faces)
    if len(objs) < 2:
        ctx.echo(f"Need 2 or more objects on one plane to {verb}.")
        raise CancelCommand
    try:
        result = reduce(op, (faces[o.id] for o in objs))
    except g.GeometryError as exc:
        ctx.echo(f"{exc}")
        raise CancelCommand
    if not g.faces_of(result):
        ctx.echo("The objects do not overlap, nothing to keep.")
        raise CancelCommand
    as_curves = all(o.kind == "curve" for o in objs)
    target = next(o for o in objs if (o.kind == "curve") == as_curves)
    for o in objs:
        if o.id != target.id:
            ctx.scene.remove(o.id)
    return _place_flat(ctx, target, result, as_curves), len(objs)


def _closed(ctx, objs) -> list:
    """The objects with every open polysurface among them capped first: a
    solid union with something open fails. One that cannot be closed goes
    in as it is, as a single surface does."""
    from .solids_edit import cap_open
    out = []
    for o in objs:
        if (o.kind == "surface" and len(g.faces_of(o.shape)) > 1
                and g.free_boundaries(o.shape)):
            ctx.echo(f"{o.name} is open, capping it first.")
            o = cap_open(ctx, o) or o
            if g.free_boundaries(o.shape):
                ctx.echo(f"  {o.name} could not be closed, unioned as it is.")
        out.append(o)
    return out


def _union(ctx, merge: bool):
    objs = yield SelectReq(
        "Select 2 or more solids, surfaces or closed curves to union",
        kinds=_OPERANDS, min_count=2)
    faces = flat.regions_of(objs)
    if faces is not None:
        made, count = _flat_fold(ctx, g.boolean_union, objs, faces, "union")
        ctx.select_result(made)
        ctx.echo(f"Union of {count} objects -> "
                 f"{', '.join(o.name for o in made)}.")
        return
    objs = _closed(ctx, _without_curves(ctx, objs))
    if len(objs) < 2:
        raise CancelCommand
    result = g.union_all([o.shape for o in objs])
    if merge:
        result = g.merge_coplanar_faces(result)
    for o in objs[1:]:
        ctx.scene.remove(o.id)
    made = _place(ctx, objs[0], result)
    ctx.select_result(made)
    names = ", ".join(o.name for o in made)
    ctx.echo(f"Union of {len(objs)} objects -> {names}.")


@command("booleanunion", aliases=("union", "bu"))
def cmd_union(ctx):
    """Merge two or more solids into one. Open polysurfaces are capped
    first, as Cap would.

    Closed planar curves and flat surfaces work too, when they lie on one
    plane: they merge into one outline and the seams between them go.
    Curves come back as curves; once a surface is among them the result
    is a surface.
    """
    yield from _union(ctx, merge=False)


@command("booleanunionmerge", aliases=("unionmerge",))
def cmd_union_merge(ctx):
    """Boolean union, then MergeAllCoplanarFaces on the result.

    Closed planar curves and flat surfaces merge as in BooleanUnion.
    """
    yield from _union(ctx, merge=True)


@command("booleandifference", aliases=("difference", "bd"))
def cmd_difference(ctx):
    """Subtract solids from solids, in place. DeleteInput=No, the
    default, keeps what they were cut with; Yes removes it too.

    Closed planar curves and flat surfaces on one plane can be cut from
    each other as well, so a circle cuts a hole in a plate or in a closed
    outline. What is cut keeps its kind: a curve stays a curve, a surface
    a surface.
    """
    keep = yield SelectReq(
        "Select solids, surfaces or closed curves to subtract FROM",
        kinds=_OPERANDS, choices=_DELETE_INPUT)
    cut = yield SelectReq(
        "Select solids, surfaces or closed curves to subtract WITH",
        kinds=_OPERANDS, allow_preselected=False, choices=_DELETE_INPUT)
    keep_ids = {o.id for o in keep}
    cut = [o for o in cut if o.id not in keep_ids]
    if not cut:
        ctx.echo("Nothing left to subtract with.")
        raise CancelCommand
    delete = ctx.opt("DeleteInput", "No") == "Yes"
    faces = flat.regions_of(keep + cut)
    made = []
    if faces is not None:
        on_plane = {o.id for o in _on_one_plane(ctx, keep + cut, faces)}
        keep = [o for o in keep if o.id in on_plane]
        cut = [o for o in cut if o.id in on_plane]
        if not keep or not cut:
            ctx.echo("Nothing to subtract on one plane.")
            raise CancelCommand
        try:
            cut_union = reduce(g.boolean_union, (faces[o.id] for o in cut))
            for o in keep:
                made += _place_flat(
                    ctx, o, g.boolean_difference(faces[o.id], cut_union),
                    as_curves=o.kind == "curve")
        except g.GeometryError as exc:
            ctx.echo(f"{exc}")
            raise CancelCommand
    else:
        keep = _without_curves(ctx, keep)
        cut = _without_curves(ctx, cut)
        if not keep or not cut:
            raise CancelCommand
        cut_union = g.union_all([o.shape for o in cut])
        for o in keep:
            made += _place(ctx, o, g.boolean_difference(o.shape, cut_union))
    if delete:
        for o in cut:
            ctx.scene.remove(o.id)
    ctx.select_result(made)
    extra = (f", leaving {len(made)} piece(s)" if len(made) != len(keep)
             else "")
    ctx.echo(f"Subtracted {len(cut)} object(s) from {len(keep)}{extra}.")


@command("booleanintersection", aliases=("intersection", "bi"))
def cmd_intersection(ctx):
    """Keep only the volume two or more solids share.

    Closed planar curves and flat surfaces on one plane keep the area
    they all share. Curves come back as curves; once a surface is among
    them the result is a surface.
    """
    objs = yield SelectReq(
        "Select 2 or more solids, surfaces or closed curves to intersect",
        kinds=_OPERANDS, min_count=2)
    faces = flat.regions_of(objs)
    if faces is not None:
        made, _count = _flat_fold(ctx, g.boolean_intersection, objs, faces,
                                  "intersect")
        ctx.select_result(made)
        ctx.echo(f"Intersection -> {', '.join(o.name for o in made)}.")
        return
    objs = _without_curves(ctx, objs)
    if len(objs) < 2:
        raise CancelCommand
    result = reduce(lambda a, b: g.boolean_intersection(a, b),
                    (o.shape for o in objs))
    for o in objs[1:]:
        ctx.scene.remove(o.id)
    made = _place(ctx, objs[0], result)
    ctx.select_result(made)
    ctx.echo(f"Intersection -> {', '.join(o.name for o in made)}.")


@command("curveboolean", aliases=("curvebool",))
def cmd_curveboolean(ctx):
    """Closed curves around the regions of overlapping planar curves.

    The curves divide their plane into regions the way a Venn diagram does,
    and the pick says which regions to keep: click one to keep it (click
    again to let it go), or All — Alt+A — to keep every region. Enter
    finishes, and a closed curve comes back around each kept outline, the
    seams between neighbouring regions fused away.

    Boundary mode, Rhino's term for this whole business, is off for a
    single closed curve: its boundary is itself and there is nothing to
    boolean it with, so the curve stands as it is. Regions that only
    touch at a point — two squares sharing a corner — come back as two
    curves meeting there: a cut that falls through a point does not join
    outlines.

    The curves are consumed, as they always were. KeepObjects leaves them
    where they are instead, for when the same outlines are about to be
    booleaned another way or are the construction the drawing is set out
    from.
    """
    objs = yield SelectReq("Select planar closed curves to boolean",
                           kinds=("curve",), min_count=1,
                           choices={"KeepObjects": ["No", "Yes"]})
    closed = []
    for o in objs:
        if g.is_closed_curve(o.shape):
            closed.append(o)
        else:
            ctx.echo(f"Skipped {o.name}, open curves cannot bound a region.")
    if not closed:
        raise CancelCommand
    if len(closed) == 1:
        # Boundary mode off: the curve is its own boundary already. Nothing
        # changed, so the checkpoint is dropped — no no-op undo step.
        ctx.select_result(closed)
        ctx.echo("One closed curve, boundary mode off, nothing to boolean.")
        ctx.history.discard_checkpoint()
        return
    try:
        coplanar, origin, normal = coplanar_curves(ctx, closed)
    except g.GeometryError as exc:
        ctx.echo(f"{exc}")
        raise CancelCommand
    if len(coplanar) < 2:
        if coplanar:
            # One curve left on the plane: boundary mode off for it too.
            ctx.select_result(coplanar)
            ctx.echo("One curve left on the plane, boundary mode off, "
                     "nothing to boolean.")
            ctx.history.discard_checkpoint()
            return
        ctx.echo("No curves share a plane to boolean.")
        raise CancelCommand
    try:
        regions = g.curve_regions([o.shape for o in coplanar])
    except g.GeometryError as exc:
        ctx.echo(f"{exc}")
        raise CancelCommand
    if not regions:
        ctx.echo("The curves share no usable regions.")
        raise CancelCommand
    kept = yield from pick_regions(
        ctx, regions, origin, normal,
        choices={"KeepObjects": ["No", "Yes"]})
    if not kept:
        ctx.echo("No regions kept — nothing to boolean.")
        raise CancelCommand
    try:
        merged = g.merge_planar_regions([regions[i] for i in kept])
        wires = g.free_boundaries(merged)
        # Outer loops first, holes after: the order FreeBounds hands the
        # boundaries back in is not a promise, and the bigger the loop
        # the further out it is.
        wires.sort(key=lambda w: -g.surface_area(g.planar_face(w)))
    except g.GeometryError as exc:
        ctx.echo(f"{exc}")
        raise CancelCommand
    made = [ctx.scene.add(w, layer_id=coplanar[0].layer_id) for w in wires]
    if ctx.opt("KeepObjects", "No") == "No":
        for o in coplanar:
            ctx.scene.remove(o.id)
    ctx.select_result(made)
    ctx.echo(f"CurveBoolean -> {len(made)} curve(s)"
             + (", curves kept." if ctx.opt("KeepObjects", "No") == "Yes"
                else "."))
