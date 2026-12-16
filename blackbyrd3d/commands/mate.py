"""Mate: put one part against another by the places clicked on them."""

import math
import time
import uuid

import numpy as np

from ..core import geometry as g
from ..core import mating
from ..core.scene import outer_group
from .base import OptionReq, PointReq, SelectReq, command

KINDS = ("solid", "surface")
COPY = {"Copy": ["No", "Yes"]}


def glide_pose(before, after, pivot, k):
    """The pose a fraction `k` of the way from `before` to `after` (4x4
    each): the pivot on a straight line, the turn about one axis."""
    r0, r1 = before[:3, :3], after[:3, :3]
    rel = r1 @ r0.T
    angle = float(np.arccos(np.clip((np.trace(rel) - 1) / 2, -1.0, 1.0)))
    axis = np.array([rel[2, 1] - rel[1, 2], rel[0, 2] - rel[2, 0],
                     rel[1, 0] - rel[0, 1]])
    if np.linalg.norm(axis) < 1e-9 and angle > 1.0:
        # half a turn: the axis is what (rel + I) / 2 keeps
        sym = (rel + np.eye(3)) / 2
        axis = sym[:, int(np.argmax(np.linalg.norm(sym, axis=0)))]
    turn = (np.eye(3) if angle < 1e-12
            else mating.turned_about(axis, k * angle))
    rot = turn @ r0
    pivot = np.asarray(pivot, float)
    c0 = r0 @ pivot + before[:3, 3]
    c1 = r1 @ pivot + after[:3, 3]
    m = np.eye(4)
    m[:3, :3] = rot
    m[:3, 3] = c0 + k * (c1 - c0) - rot @ pivot
    return m


class _Glide:
    """Parts drawn sliding into place as if a magnet pulled them, faster
    the closer they get. The scene holds where they end up from the start,
    only the picture moves, so Enter halfway through is already right.

    A part keeps being drawn with the mesh it had until its new one is
    made, and every part of a group is made at its own pace: each is
    carried from the pose its drawn mesh stands in, so the group turns
    as one."""
    SECONDS = 0.36

    def __init__(self, ctx, ids, pivot):
        self.ctx, self.ids, self.pivot = ctx, list(ids), pivot
        self.before = self.after = np.eye(4)
        self.meshed = {i: np.eye(4) for i in self.ids}
        self.t0 = 0.0
        self.timer = None

    def _k(self):
        t = (time.monotonic() - self.t0) / self.SECONDS
        return t * t

    def shown(self):
        """The pose the parts are drawn in now."""
        if self.timer is None or not self.timer.isActive():
            return self.after
        return glide_pose(self.before, self.after, self.pivot,
                          min(1.0, self._k()))

    def place(self, after, shapes):
        """Put the parts in the scene where `after` takes them (`shapes`
        by id), and glide the picture there from where it is now."""
        scene = self.ctx.scene
        for i, shape in shapes.items():
            obj = scene.get(i)
            if obj is not None and obj.mesh_ready:
                self.meshed[i] = self.after
            scene.replace_shape(i, shape)
        self.go(after)

    def go(self, after):
        """Glide the picture to `after`, where the scene has the parts
        already."""
        self.before, self.after = self.shown(), after
        window = getattr(self.ctx, "window", None)
        if window is None:
            return
        if self.timer is None:
            from PySide6.QtCore import QTimer
            self.timer = QTimer(window)
            self.timer.setInterval(16)
            self.timer.timeout.connect(self._tick)
        self.t0 = time.monotonic()
        self.timer.start()
        self._tick()

    def _tick(self):
        k = self._k()
        now = glide_pose(self.before, self.after, self.pivot, min(1.0, k))
        scene = self.ctx.scene
        live, waiting = {}, False
        for i in self.ids:
            obj = scene.get(i)
            if obj is None:
                continue
            pose = self.after if obj.mesh_ready else self.meshed[i]
            waiting = waiting or not obj.mesh_ready
            drawn = now @ np.linalg.inv(pose)
            if not np.allclose(drawn, np.eye(4), atol=1e-12):
                live[i] = drawn
        # a part never drawn is never meshed: stop waiting for it
        if k >= 1.0 and (not waiting or k > 100):
            self.stop()
            return
        self._show(live)

    def stop(self):
        if self.timer is not None:
            self.timer.stop()
        self._show({})

    def _show(self, live):
        """Carry these parts by `live`, whatever else is gliding too."""
        others = getattr(self.ctx.selection, "live_preview", None) or {}
        self.ctx.selection.live_preview = {
            **{i: m for i, m in others.items() if i not in self.ids},
            **live} or None
        self._repaint()

    def _repaint(self):
        window = getattr(self.ctx, "window", None)
        panes = getattr(window, "all_viewports", None)
        for pane in (panes() if panes else []):
            pane.update()


class _Offers:
    """What each part under the cursor offers, worked out once: the cursor
    asks on every move."""

    def __init__(self, offers=mating.offers):
        self._kept, self._offers = {}, offers

    def of(self, obj, kind, index, at):
        key = (obj.id, kind, index)
        kept = self._kept.get(key)
        if kept is None or kept[0] is not obj.shape:
            kept = self._kept[key] = (
                obj.shape, self._offers(obj.shape, kind, index))
        return mating.nearest(kept[1], at)

    def dot(self, obj, kind, index, at):
        found = self.of(obj, kind, index, at)
        return found[1] if found is not None and found[0] in (
            "point", *mating.ROUND) else None


NOTHING = ("That face is neither flat nor round (cylinder or cone). "
           "Pick another one.")


def _pick(ctx, offers, prompt, refuse, marked=(), nothing=NOTHING, **kw):
    """(object, its part as (id, kind, index), the offer) of the place
    clicked, None when no place came with the answer, or the answer itself
    when it was not an object. `refuse(obj, offer)` says why a place will
    not do, and the prompt stands."""
    def accept(obj, kind, index, at):
        found = offers.of(obj, kind, index, at)
        return found is not None and refuse(obj, found) is None

    while True:
        picked = yield SelectReq(
            prompt, kinds=KINDS, max_count=1, allow_preselected=False,
            want_part=True, gumball=False, marked=tuple(marked),
            accept_part=accept, part_dot=offers.dot, **kw)
        if not isinstance(picked, list) or not picked:
            return picked
        obj = picked[0]
        part = ctx.pick_parts.get(obj.id)
        if part is None:
            # a replayed answer brings the part, not where it was clicked
            part = next(((kind, index, None) for oid, kind, index
                         in ctx.selection.subobjects if oid == obj.id), None)
        if part is None:
            ctx.echo("Click on a face, an edge or a corner.")
            return None
        found = offers.of(obj, *part)
        why = nothing if found is None else refuse(obj, found)
        if why is None:
            return obj, (obj.id, *part[:2]), found
        ctx.echo(why)


def _moves_along(scene, obj) -> list:
    """`obj` and whatever is in its outermost group."""
    if not obj.group_id:
        return [obj]
    group = outer_group(obj.group_id)
    return [o for o in scene.all()
            if o.group_id and outer_group(o.group_id) == group]


def _copies(scene, parts) -> list:
    """The ids of copies of `parts` where they are, grouped alike but in a
    group of their own; of a block instance, another instance."""
    fresh = {}

    def renamed(group_id):
        return "\x1f".join(fresh.setdefault(step, uuid.uuid4().hex[:12])
                            for step in group_id.split("\x1f"))

    made = []
    for o in parts:
        instance = scene.instance_base(o) is not None
        copy = scene.add_from(o.shape if instance
                              else g.copy_shape(o.shape), o)
        fields = {}
        if o.group_id:
            fields["group_id"] = renamed(o.group_id)
        if instance:
            fields.update(block_id=o.block_id, block_member=o.block_member)
        if fields:
            scene.update(copy.id, **fields)
        made.append(copy.id)
    return made


class _Copy:
    """One copy of the parts and the place it was put."""

    def __init__(self, ctx, parts, pivot, at):
        self.scene, self.at = ctx.scene, at
        self.ids = _copies(ctx.scene, parts)
        self.shapes = [ctx.scene.get(i).shape for i in self.ids]
        self.meshes = [o.mesh if o.mesh_ready else None for o in parts]
        self.glide = _Glide(ctx, self.ids, pivot)

    def put(self, m):
        """From where the original is through `m`, mesh and all, so it is
        in sight from the first frame."""
        with self.scene.batched():
            for i, shape, mesh in zip(self.ids, self.shapes, self.meshes):
                self.scene.replace_shape(i, shape, mesh=mesh)
            self.scene.move(self.ids, m)
        self.glide.go(m)

    def remove(self):
        self.glide.stop()
        for i in self.ids:
            if self.scene.get(i) is not None:
                self.scene.remove(i)


SAID = {"plane": "Faces on each other", "axis": "Axes lined up",
        "seat": "Seated on one axis", "point": "Points together"}


@command("mate")
def cmd_mate(ctx):
    """Bring one part to another by a place on each, without keeping a
    relation: click a face, an edge or a corner of the part to move, then
    where it goes, and it slides there as if pulled by a magnet. Flat faces
    end up lying on each other, round ones (cylinders, cones) on one axis,
    round edges centred and flush, as a screw in its hole, and a corner, an
    end or the middle of an edge goes to a point without turning the part.
    What a click would take lights up. The part moves as little as it
    takes, so one mate and another after it hold together. Flip turns it
    the other way round, Offset leaves a gap, Angle turns it about the
    axis. With Copy=Yes the part stays where it is and every place clicked
    gets a copy, such as a screw in every hole, until Enter. A locked part
    can be the target but never moves. The whole group or block instance
    moves along."""
    scene, offers = ctx.scene, _Offers()

    def _stays(obj, _found):
        if any(scene.is_locked(o) for o in _moves_along(scene, obj)):
            return "That part is locked. Pick the part to move."
        return None

    first = yield from _pick(
        ctx, offers, "Click the part to move: a face, an edge or a corner",
        _stays, choices=COPY)
    if not first:
        return
    obj, held, moving = first
    parts = _moves_along(scene, obj)
    ids = [o.id for o in parts]

    def _no_target(other, found):
        if other.id in ids:
            return ("That is the part that moves. Pick a place on another "
                    "part.")
        if mating.mode(moving, found) is None:
            return ("A flat face and a round one do not go together. Pick "
                    "another place.")
        return None

    second = None
    try:
        second = yield from _pick(ctx, offers, "Click where it goes",
                                  _no_target, marked=[held], past=tuple(ids),
                                  allow_locked=True, choices=COPY)
    finally:
        if not second:
            ctx.selection.set_subobjects([])
    if not second:
        return
    if ctx.opt("Copy", "No") == "Yes":
        yield from _copy_to(ctx, offers, parts, held, moving, second,
                            _no_target)
        return
    _target_obj, target_part, target = second
    lit = [held, target_part]
    how = mating.mode(moving, target)
    originals = {o.id: o.shape for o in parts}
    set_to = {"flip": False, "offset": 0.0, "angle": 0.0}
    glide = _Glide(ctx, ids, moving[1])

    def _apply():
        m = mating.matrix(moving, target, **set_to)
        glide.place(m, {i: g.apply_matrix(shape, m)
                        for i, shape in originals.items()})
        ctx.selection.set_subobjects(lit)

    options = [*_options(how, target), "Done"]
    done = False
    try:
        _apply()
        while True:
            choice = yield OptionReq(
                f"{_said(ctx, how, options, set_to)}, Enter when done",
                options=options, default="Done", gumball=False)
            if choice == "Done":
                break
            yield from _adjust(ctx, choice, moving, target, set_to,
                               list(originals.values()))
            _apply()
        done = True
    finally:
        ctx.selection.set_subobjects([])
        if not done:
            glide.stop()
            for i, shape in originals.items():
                if scene.get(i) is not None:
                    scene.replace_shape(i, shape)
    ctx.select_result([scene.get(i) for i in ids])
    ctx.echo(f"Mated {len(parts)} object(s).")


def _options(how, target) -> list:
    """What can still be changed about two offers put together `how`."""
    if how == "point":
        return ["Offset"] if target[0] == "plane" else []
    return ["Flip", "Angle"] if how == "axis" else ["Flip", "Offset", "Angle"]


def _adjust(ctx, choice, moving, target, set_to, shapes):
    """Answer one of `_options`, with `shapes` ghosted where it puts them."""
    def ghost(**other):
        m = mating.matrix(moving, target, **{**set_to, **other})
        try:
            return g.make_compound([g.apply_matrix(s, m) for s in shapes])
        except Exception:                                 # noqa: BLE001
            return None

    if choice == "Flip":
        set_to["flip"] = not set_to["flip"]
    elif choice == "Offset":
        yield from _ask_offset(target, set_to, ghost)
    else:
        pivot = (mating.matrix(moving, target, **set_to)
                 @ np.array([*moving[1], 1.0]))
        yield from _ask_angle(ctx, pivot[:3], target[2], set_to, ghost)


def _copy_to(ctx, offers, parts, held, moving, first, refuse):
    """A copy of `parts` at the place `first` and at every further one
    clicked. Flip, Offset and Angle hold for all of them."""
    scene = ctx.scene
    shapes = [o.shape for o in parts]
    set_to = {"flip": False, "offset": 0.0, "angle": 0.0}
    placed = []

    def _no_place(obj, found):
        if any(obj.id in copy.ids for copy in placed):
            return "Pick a place on the part the copies go to."
        if any(mating.same_place(found, copy.at) for copy in placed):
            return "There is a copy in that place already."
        return refuse(obj, found)

    done, picked = False, first
    try:
        while True:
            if isinstance(picked, tuple):
                target = picked[2]
                placed.append(_Copy(ctx, parts, moving[1], target))
                placed[-1].put(mating.matrix(moving, target, **set_to))
            elif isinstance(picked, str) and picked != "Done":
                yield from _adjust(ctx, picked, moving, target, set_to,
                                   shapes)
                for copy in placed:
                    copy.put(mating.matrix(moving, copy.at, **set_to))
            else:
                break
            how = mating.mode(moving, target)
            options = _options(how, target)
            picked = yield from _pick(
                ctx, offers,
                f"{_said(ctx, how, options, set_to)}. Click the next place, "
                "Enter when done", _no_place, marked=[held],
                past=tuple(o.id for o in parts),
                allow_locked=True, min_count=0,
                extra_options=(*options, "Done"))
        done = True
    finally:
        ctx.selection.set_subobjects([])
        if not done:
            for copy in placed:
                copy.remove()
    ctx.select_result([scene.get(i) for copy in placed for i in copy.ids])
    ctx.echo(f"Placed {len(placed)} "
             + ("copy." if len(placed) == 1 else "copies."))


def _said(ctx, how, options, set_to) -> str:
    told = []
    if "Offset" in options:
        told.append(f"Offset={ctx.scene.format_length(set_to['offset'])}")
    if "Angle" in options:
        told.append(f"Angle={set_to['angle']:g}")
    return SAID[how] + (f" ({', '.join(told)})" if told else "")


def _ask_offset(target, set_to, ghost):
    base = tuple(float(c) for c in target[1])
    normal = tuple(float(c) for c in target[2])

    def gap(p):
        return float(np.dot(np.subtract(p, base), normal))

    p = yield PointReq(
        "Gap (click, or type a number)", number_from=(base, normal),
        axis_lock=(base, normal), rubber_from=base,
        preview_fn=lambda p: ghost(offset=gap(p)), allow_empty=True)
    if p is not None:
        set_to["offset"] = gap(p)


def _ask_angle(ctx, pivot, axis, set_to, ghost):
    """A typed angle is the angle; two points turn it by what is between
    them, on top of what it was."""
    n = np.asarray(axis, float)
    centre = tuple(float(c) for c in pivot)
    plane = (centre, tuple(float(c) for c in n))

    def flat(p):
        v = np.subtract(p, pivot)
        return v - float(np.dot(v, n)) * n

    def typed(p):
        return ghost(angle=p) if isinstance(p, float) else None

    ref = yield PointReq(
        "Angle in degrees, or first reference point", rubber_from=centre,
        pick_plane=plane, allow_number=True, allow_empty=True,
        preview_fn=typed)
    if ref is None or isinstance(ref, float):
        set_to["angle"] = set_to["angle"] if ref is None else ref
        return
    start = flat(ref)
    if float(np.linalg.norm(start)) < 1e-9:
        ctx.echo("That point is on the axis, so it gives no direction.")
        return

    def swept(p):
        if isinstance(p, float):
            return p
        to = flat(p)
        return set_to["angle"] + math.degrees(math.atan2(
            float(np.dot(np.cross(start, to), n)), float(np.dot(start, to))))

    p = yield PointReq(
        "Angle, or second reference point", rubber_from=centre,
        pick_plane=plane, allow_number=True, allow_empty=True,
        readout_fn=lambda p: f"{swept(p):.2f}\u00b0",
        preview_fn=lambda p: ghost(angle=swept(p)))
    if p is not None:
        set_to["angle"] = swept(p)
