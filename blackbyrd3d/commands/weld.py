"""Weld seams for a welding head on a robot arm (core/weld.py)."""

from __future__ import annotations

from ..core import user_text
from ..core import weld
from .base import SelectReq, command
from .edit import flip_objects
from .solids_edit import _more_edges, _subobject_edge_map


def _layer_id(ctx) -> str:
    layer = ctx.scene.layers.find_by_name(weld.LAYER)
    if layer is None:
        layer = ctx.scene.layers.create(weld.LAYER, weld.LAYER_COLOR)
    return layer.id


def _name(ctx) -> str:
    taken = {o.name for o in ctx.scene.all()}
    n = 1
    while f"Seam {n:02d}" in taken:
        n += 1
    return f"Seam {n:02d}"


def _marked(text):
    return user_text.with_value(text, weld.KEY, weld.VALUE)


def _new(ctx, curves) -> list:
    """Seams along `curves`, leaving out any that lie on a seam already."""
    have = [o.shape for o in weld.seams(ctx.scene)]
    made = []
    for c in curves:
        if any(weld.lies_on(c, s) for s in have):
            continue
        obj = ctx.scene.add(c, name=_name(ctx), layer_id=_layer_id(ctx),
                            user_text=_marked(None))
        have.append(c)
        made.append(obj)
    return made


def _from_curves(ctx, objs) -> list:
    """Drawn curves become seams themselves."""
    made = []
    for o in objs:
        if o.kind != "curve" or weld.is_seam(o):
            continue
        made.append(ctx.scene.update(o.id, layer_id=_layer_id(ctx),
                                     user_text=_marked(o.user_text)))
    return made


def _touching(ctx, parts) -> list:
    found = []
    for i, a in enumerate(parts):
        for b in parts[i + 1:]:
            others = [o.shape for o in parts if o is not a and o is not b]
            found += weld.touching(a.shape, b.shape, others)
    return _new(ctx, found)


@command("seam", aliases=("weldseam",))
def cmd_seam(ctx):
    """Weld seams for a welding head on a robot arm.

    Click the edges the seam runs along, or curves you drew on the parts,
    and Enter: edges that meet end to end become one seam, and SelectChain
    takes the rest of a smooth run. Touching finds every line where the
    picked parts meet with room to weld them. A seam is a curve on the
    layer Seams and shows its arrows, which say the way the head travels.
    Then, or with seams selected beforehand, click a seam to turn it round:
    the arrows of the one under the cursor show the way it would run."""
    picked = _subobject_edge_map(ctx)
    objs = ctx.selection.objects()
    if objs and not picked and all(weld.is_seam(o) for o in objs):
        yield from _turn_round(ctx)
        return
    if not picked and not any(o.kind == "curve" for o in objs):
        objs = yield SelectReq("Select edges or curves for the seam",
                               kinds=("curve", "solid", "surface"),
                               want_edge=True, gumball=False,
                               extra_options=("Touching",))
        picked = _subobject_edge_map(ctx)
        if picked:
            yield from _more_edges(ctx, "weld")
            picked = _subobject_edge_map(ctx)
    if objs == "Touching":
        parts = yield SelectReq("Select the parts to weld together",
                                kinds=("solid", "surface"), min_count=2,
                                allow_preselected=False, gumball=False)
        made = _touching(ctx, parts)
        if not made:
            ctx.echo("The parts do not meet anywhere there is room to weld.")
            return
    else:
        edges = [e for found in picked.values() for e in found]
        made = _new(ctx, weld.chains(edges)) if edges else []
        made += _from_curves(ctx, objs)
        if not made:
            ctx.echo("No new seam: pick edges or curves that are not "
                     "seams yet.")
            return
    ctx.selection.set_subobjects([])
    ctx.select_result([o.id for o in made])
    ctx.echo(f"Made {len(made)} seam(s).")
    yield from _turn_round(ctx)


def _turn_round(ctx):
    """Click seams to turn them round, Enter when done."""
    while True:
        picked = yield SelectReq(
            "Click a seam to turn it round (Enter when done)",
            kinds=("curve",), accept=weld.is_seam, min_count=0,
            max_count=1, allow_preselected=False, light=True,
            gumball=False, hover_turned=True)
        if not picked:
            return
        flip_objects(ctx, picked)
