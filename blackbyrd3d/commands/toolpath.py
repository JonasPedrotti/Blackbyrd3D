"""Paths a tool runs along, at an angle to the parts (core/toolpath.py)."""

from __future__ import annotations

import uuid

import numpy as np

from ..core import geometry as g
from ..core import toolpath
from ..core import user_text
from .base import (FormField, FormReq, NumberReq, PointReq, SelectReq,
                   command)
from .edit import flip_objects
from .solids_edit import _more_edges, _subobject_edge_map


def _layer_id(ctx, name=toolpath.LAYER, color=toolpath.LAYER_COLOR) -> str:
    layer = ctx.scene.layers.find_by_name(name)
    if layer is None:
        layer = ctx.scene.layers.create(name, color)
    return layer.id


def _name(ctx, word="Path") -> str:
    taken = {o.name for o in ctx.scene.all()}
    n = 1
    while f"{word} {n:02d}" in taken:
        n += 1
    return f"{word} {n:02d}"


def _marked(text):
    return user_text.with_value(text, toolpath.KEY, toolpath.VALUE)


def _new(ctx, curves) -> list:
    """Paths along `curves`, leaving out any that lie on a path already."""
    have = [o.shape for o in toolpath.paths(ctx.scene)]
    made = []
    for c in curves:
        if any(toolpath.lies_on(c, s) for s in have):
            continue
        obj = ctx.scene.add(c, name=_name(ctx), layer_id=_layer_id(ctx),
                            user_text=_marked(None))
        have.append(c)
        made.append(obj)
    return made


def _from_curves(ctx, objs) -> list:
    """Drawn curves become paths themselves."""
    made = []
    for o in objs:
        if o.kind != "curve" or toolpath.is_path(o):
            continue
        made.append(ctx.scene.update(o.id, layer_id=_layer_id(ctx),
                                     user_text=_marked(o.user_text)))
    return made


def _touching(ctx, parts) -> list:
    found = []
    for i, a in enumerate(parts):
        for b in parts[i + 1:]:
            others = [o.shape for o in parts if o is not a and o is not b]
            found += toolpath.touching(a.shape, b.shape, others)
    return _new(ctx, found)


@command("path", aliases=("seam", "weldseam", "toolpath"))
def cmd_path(ctx):
    """Paths a tool runs along, such as weld seams.

    Click the edges the path runs along, or curves you drew on the parts,
    and Enter: edges that meet end to end become one path, and SelectChain
    takes the rest of a smooth run. Touching finds every line where the
    picked parts meet with room for a tool, one path between two sharp
    corners. A path is a curve on the layer Paths and shows its arrows,
    which say the way the tool travels. Then, or with paths selected
    beforehand, click a path to turn it round: the arrows of the one under
    the cursor show the way it would run."""
    picked = _subobject_edge_map(ctx)
    objs = ctx.selection.objects()
    if objs and not picked and all(toolpath.is_path(o) for o in objs):
        yield from _turn_round(ctx)
        return
    if not picked and not any(o.kind == "curve" for o in objs):
        objs = yield SelectReq("Select edges or curves for the path",
                               kinds=("curve", "solid", "surface"),
                               want_edge=True, gumball=False,
                               extra_options=("Touching",))
        picked = _subobject_edge_map(ctx)
        if picked:
            yield from _more_edges(ctx, "run along")
            picked = _subobject_edge_map(ctx)
    if objs == "Touching":
        parts = yield SelectReq("Select the parts that meet",
                                kinds=("solid", "surface"), min_count=2,
                                allow_preselected=False, gumball=False)
        made = _touching(ctx, parts)
        if not made:
            ctx.echo("The parts do not meet anywhere a tool can reach.")
            return
    else:
        edges = [e for found in picked.values() for e in found]
        made = _new(ctx, toolpath.chains(edges)) if edges else []
        made += _from_curves(ctx, objs)
        if not made:
            ctx.echo("No new path: pick edges or curves that are not "
                     "paths yet.")
            return
    ctx.selection.set_subobjects([])
    ctx.select_result([o.id for o in made])
    ctx.echo(f"Made {len(made)} path(s).")
    yield from _turn_round(ctx)


def _turn_round(ctx):
    """Click paths to turn them round, Enter when done."""
    while True:
        picked = yield SelectReq(
            "Click a path to turn it round (Enter when done)",
            kinds=("curve",), accept=toolpath.is_path, min_count=0,
            max_count=1, allow_preselected=False, light=True,
            gumball=False, hover_turned=True)
        if not picked:
            return
        flip_objects(ctx, picked)


@command("toolangle", aliases=("weldangle", "headangle"))
def cmd_toolangle(ctx):
    """How the tool stands along paths.

    It points half way between the two faces that meet at the path, or
    straight off the face a drawn path lies on. The lead angle tips it
    along the path: plus pushes, minus drags (in welding, the travel
    angle). The tilt angle leans it to one side: plus to the right of the
    way it travels (in welding, the work angle). Small tools along the
    paths show it while the angles are typed. A curve picked here becomes
    a path on the way."""
    picked = yield SelectReq("Select paths, or curves to run along",
                             kinds=("curve",), light=True, gumball=False)
    made = _from_curves(ctx, picked)
    if made:
        ctx.echo(f"Made {len(made)} path(s).")
    picked = [ctx.scene.get(o.id) for o in picked]
    along = [toolpath.ways(o.shape, toolpath.parts_at(ctx.scene, o))
             for o in picked]
    lead, tilt = toolpath.angles(picked[0])

    def ghost(answers):
        a = float(answers.get("lead", lead))
        b = float(answers.get("tilt", tilt))
        return g.make_compound([toolpath.tool_ghost(
            w, a, b, toolpath.TOOL_LENGTH) for w in along])

    def field(name, prompt, default, tip):
        return FormField(name, NumberReq(
            prompt, default=default, unit="°",
            preview_fn=lambda v: ghost({name: v})),
            icon=name + "angle", tip=tip)

    answers = yield FormReq(
        "Tool angle", title="Tool angle",
        fields=(field("lead", "Lead angle", lead,
                      "Tips the tool along the path: plus pushes, minus "
                      "drags. In welding, the travel angle"),
                field("tilt", "Tilt angle", tilt,
                      "Leans the tool off half way between the faces: plus "
                      "to the right of the travel. In welding, the work "
                      "angle")),
        preview_fn=ghost, modeless=True)
    a = float(answers.get("lead", lead))
    b = float(answers.get("tilt", tilt))
    for o in picked:
        ctx.scene.update(o.id,
                         user_text=toolpath.with_angles(o.user_text, a, b))
    ctx.echo(f"Tool at {a:g} degrees lead and {b:g} degrees tilt on "
             f"{len(picked)} path(s).")


@command("selpath", aliases=("selpaths", "selseam", "selseams"),
         mutates=False)
def cmd_selpath(ctx):
    """Select all paths."""
    from .select import _select_where
    _select_where(ctx, toolpath.is_path, "path(s)")
    yield from ()


@command("tool", aliases=("tcp", "toolcenter"))
def cmd_tool(ctx):
    """The tool on the robot and the point it works at, its tool centre
    point (TCP).

    Select the parts of the tool and click its tip, the middle of the
    nozzle's opening: the round edge there gives the way the tool points.
    Where there is none, click a second point on its centre line, higher
    up. The working distance goes on beyond the tip, as a laser's focus
    does, 0 for the tip itself.
    Last, click the robot part the tool is mounted on, so it moves along
    when the robot is posed, or Enter for none. The TCP shows as the tools
    along a path do, a short line up the tool's axis with a ring at its
    top, and a dot where the tool works, on the layer Tools."""
    from ..core.scene import grouped_in, outer_group
    parts = yield SelectReq("Select the parts of the tool", gumball=False)
    tip = yield PointReq("Click the tip of the tool: the middle of the "
                         "nozzle's opening")
    beam = toolpath.beam_at([o.shape for o in parts], tip)
    if beam is None:
        up = yield PointReq(
            "Which way does it point? Click a second point on its centre "
            "line, higher up the tool", rubber_from=tip,
            preview_fn=lambda p: toolpath.tcp_marker(tip, p))
        toolpath.tcp_marker(tip, up)      # refuses one point twice
        beam = np.subtract(tip, up) / np.linalg.norm(np.subtract(tip, up))
    up = tuple(np.asarray(tip, float) - beam)

    def beyond(p) -> float:
        return max(0.0, float(np.dot(np.subtract(p, tip), beam)))

    def marker(p):
        return toolpath.tcp_marker(tip, up, beyond(p))

    there = yield PointReq(
        "Working distance beyond the tip (click, or type a number)",
        default=tuple(tip), default_text="0", rubber_from=tip,
        number_from=(tuple(tip), tuple(beam)),
        axis_lock=(tuple(tip), tuple(beam)), preview_fn=marker)
    standoff = beyond(there)
    mount = yield SelectReq(
        "Click the robot part the tool is mounted on (Enter for none)",
        kinds=("solid", "surface", "mesh", "compound"), min_count=0,
        max_count=1, allow_preselected=False, gumball=False,
        accept=lambda o: o.id not in {p.id for p in parts})
    tcp = ctx.scene.add(
        toolpath.tcp_marker(tip, up, standoff), name=_name(ctx, "TCP"),
        layer_id=_layer_id(ctx, toolpath.TOOLS_LAYER, toolpath.TOOLS_COLOR),
        user_text=user_text.with_value(None, toolpath.KEY,
                                       toolpath.TCP_VALUE))
    members = [*parts, tcp]
    if mount:
        outer = outer_group(mount[0].group_id)
        if outer is None:
            outer = uuid.uuid4().hex[:8]
            ctx.scene.update(mount[0].id, group_id=outer)
    else:
        outer = uuid.uuid4().hex[:8]
    with ctx.scene.batched():
        for o in members:
            o = ctx.scene.get(o.id)
            if outer_group(o.group_id) != outer:
                ctx.scene.update(o.id,
                                 group_id=grouped_in(outer, o.group_id))
    ctx.select_result([tcp.id])
    where = " on the robot" if mount else ""
    ctx.echo(f"Made {tcp.name}{where}, {standoff:g} beyond the tip.")

