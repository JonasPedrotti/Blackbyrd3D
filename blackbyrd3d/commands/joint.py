"""Hinge, Slider and Pose: parts that turn or slide on each other, and moving
them."""

import math
import time

import numpy as np

from ..core import geometry as g
from ..core import joints, mating
from ..core.linkage import Linkage
from ..utils.units import parse_length
from .base import DragReq, OptionReq, PointReq, SelectReq, command
from .mate import KINDS, _adjust, _Glide, _Offers, _options, _pick, _said

NO_AXIS = ("That gives no axis. Pick a round face, a round edge or a "
           "straight edge.")


CLICK_PX = 4                    # less than this between press and release


def value_text(scene, joint, value: float) -> str:
    if joint.kind == joints.SLIDER:
        return scene.format_length(round(value, 6) + 0.0)
    return f"{round(value, 1) + 0.0:.1f}\u00b0"     # never "-0.0"


def read_value(scene, joint, text: str) -> float | None:
    """A typed angle or length, None if it is neither."""
    text = text.strip()
    if joint.kind == joints.SLIDER:
        return parse_length(text, scene.units)
    try:
        return float(text.rstrip("\u00b0 "))
    except ValueError:
        return None


def _in_place(a, b, only_way: bool) -> bool:
    """Whether two offers lie on the same axis already, or for `only_way`
    run the same way."""
    n1, n2 = np.asarray(a[2], float), np.asarray(b[2], float)
    if abs(float(np.dot(n1, n2))) <= 1.0 - 1e-9:
        return False
    if only_way:
        return True
    gap = np.subtract(a[1], b[1])
    off = gap - float(np.dot(gap, n2)) * n2
    slack = max(10 * mating.tol(), 1e-9 * float(np.abs(b[1]).max()))
    return float(np.linalg.norm(off)) <= slack


@command("hinge", aliases=("joint",))
def cmd_hinge(ctx):
    """Join two parts so that one turns on the other. Click the axis on the
    part that moves, then the one it goes on: a round face, a round edge, or
    a straight edge such as a door's. Parts that are in place already stay
    where they are, others are brought together as by Mate, with Flip,
    Offset and Angle. Line takes the axis through two points instead, then
    the two parts, which stay where they are. A part selected before needs
    only the axis it goes on, and stays too. Joints may lead round in a
    circle: the last one brings the parts together. A group moves as one
    part and a locked part stands still. A joint holds nothing back:
    everything can still be moved and changed as before. The Joints panel
    and Pose move the parts."""
    yield from _join(ctx, joints.HINGE)


@command("slider", aliases=("slide",))
def cmd_slider(ctx):
    """Join two parts so that one slides along the other, as a drawer or a
    carriage on its rail. Click the edge or axis on the part that moves,
    then the one it runs along. Min and Max come from how long that is:
    a drawer stops at the back and comes out at the front. Between two
    parallel edges the part stays where it is, otherwise it is brought to the axis as by Mate. Line
    and everything else is as with Hinge."""
    yield from _join(ctx, joints.SLIDER)


def _chosen(ctx):
    """The part selected before the command, None unless it is one that can
    move."""
    scene = ctx.scene
    held = [o for o in ctx.selection.objects() if o.kind in KINDS]
    if not held or len(held) < len(ctx.selection.ids):
        return None
    own = joints.body(scene, held[0].id)
    if any(o.id not in own for o in held) or any(
            scene.is_locked(scene.get(i)) for i in own):
        return None
    return held[0]


def _join(ctx, kind):
    scene, offers = ctx.scene, _Offers(joints.axis_offers)

    def _stays(obj, _found):
        if any(scene.is_locked(scene.get(i))
               for i in joints.body(scene, obj.id)):
            return "That part is locked. Pick the part to move."
        return None

    def _no_base(other, _found):
        if other.id in own:
            return "That is the part that moves. Pick another part."
        return None

    def _no_axis(other, found):
        return None if other.id in own else _no_base(other, found)

    chosen = _chosen(ctx)
    if chosen is None:
        first = yield from _pick(ctx, offers, "Click the axis on the part "
                                 "that moves", _stays, nothing=NO_AXIS,
                                 extra_options=("Line",))
    else:
        own = joints.body(scene, chosen.id)
        does = "turns on" if kind == joints.HINGE else "slides along"
        first = yield from _pick(ctx, offers, "Click the axis the selected "
                                 f"part {does}", _no_axis, nothing=NO_AXIS,
                                 extra_options=("Line",), allow_locked=True,
                                 past=tuple(own), shown=tuple(own))
    drawn, shown, second = None, {}, None
    if first == "Line":
        drawn = yield from _draw_axis(ctx)
        offers = _Offers(lambda *_part: [drawn])
        shown = {"standing_ghost": drawn[3], "ghost_on_top": True}
        first = (chosen, None, drawn) if chosen is not None else (
            yield from _pick(ctx, offers, "Click the part that moves",
                             _stays, **shown))
    elif first and chosen is not None and first[0].id not in own:
        # the part stands right, so its axis is where the other one's is
        first, second = (chosen, None, first[2]), first
    if not first:
        return
    obj, held, moving = first
    own = joints.body(scene, obj.id)
    along = joints.linked(scene, obj.id)
    try:
        second = second or (yield from _pick(
            ctx, offers, "Click the part it goes on" if drawn else
            "Click the axis it goes on", _no_base,
            nothing=NO_AXIS, marked=[held] if held else [],
            allow_locked=True, past=tuple(own), **shown))
    finally:
        if not second:
            ctx.selection.set_subobjects([])
    if not second:
        return
    base, base_part, target = second
    # a drawer runs along its edge, wherever the cabinet's own is
    straight = all(part and part[1] == "edge" and offer[0] == "axis"
                   for part, offer in ((held, moving), (base_part, target)))
    if _in_place(moving, target, kind == joints.SLIDER and straight):
        ctx.selection.set_subobjects([])
    elif base.id in along or (_stuck(scene, along) and _stuck(
            scene, joints.linked(scene, base.id))):
        ctx.selection.set_subobjects([])
        # the axes have to meet; how far along is up to the parts
        link = Linkage(scene, [obj.id, base.id], base.id)
        if not link.close(obj.id, moving[1:3], base.id, target[1:3],
                          kind == joints.SLIDER and straight):
            ctx.echo("The mechanism cannot bring those two together. "
                     "Nothing was changed.")
            return
        parts = {i: joints.square(m) for i, m in link.parts().items()}
        joints.place(scene, parts)
        _swing(ctx, link)
        m = parts.get(base.id, np.eye(4))
        target = (target[0], tuple(m[:3, :3] @ target[1] + m[:3, 3]),
                  tuple(m[:3, :3] @ target[2]))
    else:
        if _stuck(scene, along):
            ctx.selection.set_subobjects([])
            ctx.echo("That part is joined to a locked one and cannot be "
                     "brought there.")
            return
        yield from _bring(ctx, sorted(along), moving, target,
                          [held, base_part])
    span = ((0.0, float(np.linalg.norm(np.subtract(drawn[4], drawn[1]))))
            if drawn else joints.span_of(scene.get(base.id).shape,
                                         *base_part[1:], *target[1:3]))
    made = joints.add(scene, kind, obj.id, base.id, target[1], target[2],
                      span)
    if kind == joints.SLIDER and span is not None and not drawn:
        low, high = joints.travel(scene, obj.id, base.id, *target[1:3], span)
        joints.change(scene, made.id, low=low, high=high)
    held = joints.circle(scene, joints.find(scene, made.id))
    if held is not None and held.driven(held.index[made.id]) is None:
        ctx.echo(f"{made.name} made, but it cannot move: the other joints "
                 "and locked parts hold it.")
    else:
        ctx.echo(f"{made.name} made. Pose moves the parts, or the Joints "
                 "panel.")
    show = getattr(getattr(ctx, "window", None), "show_joints", None)
    if show is not None:
        show()


def _stuck(scene, ids) -> bool:
    return any(scene.is_locked(scene.get(i)) for i in ids)


def _swing(ctx, link):
    """Draw a mechanism closing, in the time a part takes to glide. The
    scene has the parts in place already."""
    window = getattr(ctx, "window", None)
    if window is None:
        return
    from PySide6.QtCore import QTimer
    timer, t0 = QTimer(window), time.monotonic()
    back = {i: np.linalg.inv(m) for i, m in link.parts().items()}
    seen = []

    def tick():
        k = (time.monotonic() - t0) / _Glide.SECONDS
        seen.append(ctx.scene.revision)
        if k >= 1.0 or seen[-1] != seen[0]:
            timer.stop()
            timer.deleteLater()
            ctx.selection.live_preview = None
        else:
            now = link.part_path(k * k * link.u)
            ctx.selection.live_preview = {
                i: joints.square(now.get(i, np.eye(4)) @ m)
                for i, m in back.items()}
        _repaint(ctx)

    timer.timeout.connect(tick)
    timer.start(16)


def _draw_axis(ctx):
    """An axis through two points, as an offer with the line to show."""
    start = yield PointReq("Start of the axis")
    while True:
        end = yield PointReq("End of the axis", rubber_from=start)
        way = np.subtract(end, start)
        length = float(np.linalg.norm(way))
        if length > mating.tol():
            return ("axis", start, tuple(way / length),
                    g.make_line(start, end), end)
        ctx.echo("The axis needs two different points.")


def _bring(ctx, ids, moving, target, lit):
    """Mate the parts `ids`, until Enter."""
    scene = ctx.scene
    originals = {i: scene.get(i).shape for i in ids}
    set_to = {"flip": False, "offset": 0.0, "angle": 0.0}
    how = mating.mode(moving, target)
    glide = _Glide(ctx, ids, moving[1])
    options = [*_options(how, target), "Done"]

    def _apply():
        m = mating.matrix(moving, target, **set_to)
        glide.place(m, {i: g.apply_matrix(shape, m)
                        for i, shape in originals.items()})
        ctx.selection.set_subobjects(lit)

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


class Hand:
    """The cursor holding a part on its joint: the picture follows it, and
    letting go answers the prompt with the value reached. A part clicked is
    taken instead, for the SpaceMouse to move."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.joint = None               # the one that moved last
        self.value = 0.0
        self._from = None               # (grabbed point, start, sense)
        self._turned = 0.0
        self._looked = None
        self._link = None               # the closed mechanism it is held in
        self._press = None              # where, until the cursor has moved
        self._taken = None              # (object id, joint) the puck moves
        self._pushed = None             # the pane, while the puck is off rest

    # -- what the pane calls --

    def hover(self, pane, x, y):
        """Light the joint a part under the cursor moves on."""
        if self._from is None and self._pushed is None:
            joint = self._joint_at(pane.pick_object(x, y))
            if joint is None and self._taken is not None:
                joint = self._taken[1]
            self._light(joint)

    def grab(self, pane, x, y) -> bool:
        self.put_down()
        scene = self.ctx.scene
        obj_id = pane.pick_object(x, y)
        self._looked = None
        joint = self._joint_at(obj_id)
        if joint is None:
            self._taken = None
            self._light(None)
            if obj_id is not None:
                self.ctx.echo("That part cannot move. Drag one that turns or "
                              "slides on a joint and is not held by others.")
            return False
        at = pane.point_on(obj_id, x, y)
        if at is None:
            return False
        self.joint, self.value = joint, joint.value()
        self._from = (np.asarray(at, float), self.value,
                      joints.moving(scene, joint)[1])
        self._link = joints.circle(scene, joint)
        self._held = obj_id
        self._press = (x, y)
        self._turned = 0.0
        self._light(joint)
        return True

    def drag(self, pane, x, y):
        if self._from is None:
            return
        if self._press is not None:
            if math.dist(self._press, (x, y)) < CLICK_PX:
                return
            self._press = None
        at, start, sense = self._from
        if self._link is not None:
            self._pull(pane, x, y, at)
            return
        o, a = self.joint.axis_now()
        if self.joint.kind == joints.SLIDER:
            gone = _slid(pane, x, y, at, a)
        else:
            gone = _turned(pane, x, y, at, o, a, self._turned)
        if gone is None:
            return
        self._turned = gone
        value = start + sense * gone
        if self.joint.kind == joints.HINGE:
            value = round(value, 1)
        self.value = self.joint.clamped(value)
        show(self.ctx, self.joint, self.value)
        pane.say_at(value_text(self.ctx.scene, self.joint, self.value), x, y)

    def _pull(self, pane, x, y, at):
        """Bring the point grabbed as near the cursor as the mechanism
        goes. The joint that leads is the one that tells best where it is,
        and may change on the way."""
        link = self._link

        def seen(p):
            return pane.camera.project(np.array([p], float), pane.width(),
                                       pane.height())[0][:2]

        def gap_at():
            m = link.parts().get(self._held, np.eye(4))
            return float(np.hypot(*(seen(m[:3, :3] @ at + m[:3, 3])
                                    - np.array([x, y]))))

        was = link.u
        i = self._follow(link, seen, at, x, y)
        gap = gap_at()
        dead = None
        if gap > 3.0 and float(np.abs(link.u - was).max()) < 0.01 * link.size:
            node = link.node_of[self._held]
            dead = next((n for n, k in enumerate(link.links)
                         if node in (k.part, k.base) and link.at_dead(n)),
                        None)
        if dead is not None:
            here, best = link.u, gap - 0.3
            for u in link.ways_off(dead):
                link.u = u
                # the first is the way back: another has to be better by far
                if gap_at() < best:
                    here, best = u, gap - 1.5 * (gap - gap_at())
            if here is not link.u:
                link.u = here
            i = self._follow(link, seen, at, x, y)
        if i is None:
            return
        self.joint = link.links[i].joint
        link.led = self.joint.id
        done = joints.reached(link, i)
        self.value = done.value
        _draw(self.ctx, done)
        self._light(done.blocker or self.joint)
        pane.say_at(value_text(self.ctx.scene, self.joint, self.value), x, y)

    def _follow(self, link, seen, at, x, y):
        """Walk the mechanism until the point is nearest the cursor; the
        joint that led, None when nothing can."""
        i = None
        for _ in range(8):
            lead = link.lead(self._held, at)
            if lead is None:
                break
            i, goes = lead
            m = link.parts().get(self._held, np.eye(4))
            p = m[:3, :3] @ at + m[:3, 3]
            bit = 1e-3 * link.size
            px = seen(p)
            way = (seen(p + bit * goes) - px) / bit
            much, gap = float(way @ way), np.subtract((x, y), px)
            if much * link.size ** 2 < 1.0 or float(np.hypot(*gap)) < 0.3:
                break
            by = float(np.clip(gap @ way / much, -0.2 * link.size,
                               0.2 * link.size))
            if abs(by) * math.sqrt(much) < 0.3:
                break                   # as near as it comes
            was = link.u[i]
            link.go(i, link.value(i) + link.outward(link.links[i], by))
            if abs(link.u[i] - was) < 0.01 * abs(by):
                break
        return i

    def drop(self):
        if self._from is None:
            return
        self._from = None
        if self._press is not None:
            self._taken = (self._held, self.joint)
            self.ctx.window.processor.provide_text(f"{self.joint.name}=")
            return
        self.ctx.window.processor.provide_text(
            f"{self.joint.name}={self.value:.9f}")

    # -- what the SpaceMouse calls --

    @property
    def ready(self) -> bool:
        return self._taken is not None and self._from is None

    def nudge(self, pane, push):
        """Move the part taken by one tick of the puck. `push` gives the
        shift and the turn at a point; what the joint does not allow is
        left out."""
        if not self.ready:
            return
        scene, held = self.ctx.scene, self._taken[0]
        if self._pushed is None:
            joint = self._joint_at(held)
            if joint is None:
                return
            link = self._link = joints.circle(scene, joint)
            if link is not None:
                link.led, link.u = None, np.zeros_like(link.u)
                i = link.slider_of(held)
                if i is not None:
                    joint = link.links[i].joint
            self.joint, self.value, self._pushed = joint, joint.value(), pane
            self._way = None
            self._middle = np.mean(scene.get(held).bbox(), axis=0)
        joint, link = self.joint, self._link
        if link is None:
            sense = joints.moving(scene, joint)[1]
            a = sense * np.asarray(joint.axis_now()[1], float)
            self._way = (a, a)
        elif joint.kind == joints.SLIDER:
            i = link.index[joint.id]
            a = link.along(held, i)
            self._way = (a, a)
        else:
            i = link.index[joint.id]
            # where it stands still for a moment, the way it last went
            self._way = link.motion(held, i) or self._way
        if self._way is None:
            return
        turn, speed = self._way
        shift, spin = push(self._seen_at(held))
        slides = joint.kind == joints.SLIDER or (
            link is not None and float(np.linalg.norm(turn)) * link.size
            < 1e-3 * float(np.linalg.norm(speed)))
        way, by = (speed, shift) if slides else (turn, spin)
        by = float(by @ way) / max(float(way @ way), 1e-18)
        if link is not None:
            most = 0.05 * link.size
            by = link.outward(link.links[i], float(np.clip(by, -most, most)))
        elif not slides:
            by = math.degrees(by)
        if abs(by) < 1e-9:
            return
        try:
            done = show(self.ctx, joint, self.value + by)
        except g.GeometryError as exc:
            self._taken = None
            self.ctx.echo(str(exc))
            return
        self.value = done.value
        self._light(done.blocker or joint)
        px, py = pane.camera.project(np.array([self._seen_at(held)]),
                                     pane.width(), pane.height())[0][:2]
        pane.say_at(value_text(scene, joint, self.value), float(px), float(py))

    def put_down(self):
        """The puck is at rest again."""
        reached = self.landed()
        if reached is not None:
            self.ctx.window.processor.provide_text(reached)

    def landed(self) -> str | None:
        """What the puck's push comes to as an answer, None without one."""
        pane, self._pushed = self._pushed, None
        if pane is None:
            return None
        pane.say_at(None, 0, 0)
        return f"{self.joint.name}={self.value:.9f}"

    def _seen_at(self, obj_id):
        """The middle of a part as it is drawn now."""
        m = (self.ctx.selection.live_preview or {}).get(obj_id, np.eye(4))
        return m[:3, :3] @ self._middle + m[:3, 3]

    # -- the command's side --

    def let_go(self):
        self._from = self._link = self._taken = self._pushed = None
        self._light(None)

    def _joint_at(self, obj_id):
        """Kept for as long as the cursor stays on one part: finding it
        reads the whole scene."""
        key = (obj_id, self.ctx.scene.revision)
        if self._looked is None or self._looked[0] != key:
            joints.follow(self.ctx.scene)
            self._looked = (key, None if obj_id is None else
                            joints.joint_of(self.ctx.scene, obj_id))
        return self._looked[1]

    def _light(self, joint):
        light(self.ctx, joint.id if joint is not None else None)


def light(ctx, joint_id):
    """Light a joint's axis and parts in every pane, None for none."""
    if getattr(ctx.selection, "joint_lit", None) != joint_id:
        ctx.selection.joint_lit = joint_id
        _repaint(ctx)


def _repaint(ctx):
    panes = getattr(getattr(ctx, "window", None), "all_viewports", None)
    for pane in (panes() if panes else []):
        pane.update()


class Clashes:
    """Marks the parts that run into others, a moment after they stop:
    finding them takes a while on big parts. Those that ran into each other
    when it was made are left alone."""

    WAIT_MS = 150

    def __init__(self, ctx):
        self.ctx = ctx
        self.start = {o.id: o.shape for o in ctx.scene.all()
                      if o.kind == "solid"}
        self.memo = {}
        self.said = frozenset()
        self._timer = None

    def soon(self):
        window = getattr(self.ctx, "window", None)
        if window is None:
            self.check()
            return
        if self._timer is None:
            from PySide6.QtCore import QTimer
            self._timer = QTimer(window)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self.check)
        self._timer.start(self.WAIT_MS)

    def check(self, say: bool = False) -> frozenset:
        if self._timer is not None:
            self._timer.stop()
        sel = self.ctx.selection
        found = joints.clashes(self.ctx.scene, sel.live_preview or {},
                               self.start, self.memo)
        if found != (getattr(sel, "clashes", None) or frozenset()):
            sel.clashes = found or None
            _repaint(self.ctx)
        if say and found and found != self.said:
            names = sorted({self.ctx.scene.get(i).name or "A part"
                            for i in found})
            self.ctx.echo(f"{', '.join(names)} run into each other.")
        self.said = found if say else self.said
        return found

    def stop(self):
        if self._timer is not None:
            self._timer.stop()
        if getattr(self.ctx.selection, "clashes", None):
            self.ctx.selection.clashes = None
            _repaint(self.ctx)


def _clashes_soon(ctx):
    watch = getattr(ctx.selection, "clash_watch", None)
    if watch is not None:
        watch.soon()


def show(ctx, joint, value: float, in_panel: bool = True):
    """Draw the parts as they stand at `value`, with nothing changed yet."""
    done = joints.reach(ctx.scene, joint, value)
    _draw(ctx, done, None if in_panel else joint.id)
    return done


def _draw(ctx, done, but=None):
    """Draw where a `Reach` brings the parts, and say so in the panel, `but`
    for the row the hand is on."""
    ctx.selection.live_preview = done.parts
    _clashes_soon(ctx)
    panel = getattr(getattr(ctx, "window", None), "joints_panel", None)
    if panel is not None:
        for joint_id, value in done.values.items():
            if joint_id != but:
                panel.show_value(joint_id, value)
    _repaint(ctx)


def why_short(scene, joint, done) -> str | None:
    """What to say when a joint did not get where it was sent."""
    if not done.short:
        return None
    at = value_text(scene, joint, done.value)
    if done.blocker is not None:
        return (f"{joint.name} stops at {at}: {done.blocker.name} is at its "
                "limit.")
    return f"{joint.name} goes no further than {at}."


def _slid(pane, x, y, at, axis):
    """How far along `axis` from `at` the cursor points."""
    origin, way = pane.camera.ray_through(x, y, pane.width(), pane.height())
    way = np.asarray(way, float) / np.linalg.norm(way)
    across = float(np.dot(way, axis))
    if abs(across) > 0.999:
        return None                     # looking down the axis
    w = np.asarray(origin, float) - at
    return float((np.dot(w, axis) - across * np.dot(w, way))
                 / (1.0 - across * across))


def _turned(pane, x, y, at, centre, axis, last):
    """How far round the axis from `at` the cursor points, in degrees, the
    turn nearest `last`."""
    out = at - centre
    flat = out - float(np.dot(out, axis)) * axis
    if float(np.linalg.norm(flat)) < 1e-9:
        return None
    side = np.cross(axis, flat)
    hub = at - flat
    origin, way = pane.camera.ray_through(x, y, pane.width(), pane.height())
    way = np.asarray(way, float) / np.linalg.norm(way)
    facing = float(np.dot(way, axis))
    if abs(facing) > 0.2:
        t = float(np.dot(hub - origin, axis)) / facing
        if t <= 0 and pane.camera.projection != "parallel":
            return None
        to = np.asarray(origin, float) + t * way - hub
        angle = math.degrees(math.atan2(float(np.dot(to, side)),
                                        float(np.dot(to, flat))))
        return angle + 360.0 * round((last - angle) / 360.0)
    # seen from the side: the place on the circle nearest the cursor, the
    # near one of two in front of each other by where it was
    best = last
    for reach, step in ((90.0, 1.0), (1.0, 0.05)):
        angles = best + np.arange(-reach, reach + step / 2, step)
        r = np.radians(angles)[:, None]
        ring = hub + np.cos(r) * flat + np.sin(r) * side
        seen = pane.camera.project(ring, pane.width(), pane.height())
        gap = np.hypot(seen[:, 0] - x, seen[:, 1] - y)
        best = float(angles[int(np.argmin(
            gap + 0.02 * np.abs(angles - last)))])
    return best


def ratio_text(scene, joint, driver, ratio: float) -> str:
    """How a driven joint goes with its driver, as "turns 0.5 times as far
    as Hinge 01, the other way"."""
    if joint.kind == driver.kind:
        does = "turns" if joint.kind == joints.HINGE else "slides"
        way = "the same way" if ratio > 0 else "the other way"
        return (f"{does} {abs(ratio):.6g} times as far as {driver.name}, "
                f"{way}")
    per_turn = scene.format_length(round(_per_turn(joint, ratio), 6) + 0.0)
    if joint.kind == joints.SLIDER:
        return f"slides {per_turn} per turn of {driver.name}"
    return f"turns once per {per_turn} of {driver.name}"


def _per_turn(joint, ratio) -> float:
    """A rack's length for each turn of its pinion."""
    return 360.0 * ratio if joint.kind == joints.SLIDER else 360.0 / ratio


def ratio_field(scene, joint, driver, ratio: float) -> tuple:
    """(what the number is, the number as typed): a ratio, or for a rack
    its length per turn."""
    if joint.kind == driver.kind:
        return "Ratio", f"{ratio:.6g}"
    return "Per turn", scene.format_length(
        round(_per_turn(joint, ratio), 6) + 0.0)


def read_ratio(scene, joint, driver, text: str) -> float | None:
    """A typed ratio, or for a rack its length per turn; None if neither."""
    if joint.kind == driver.kind:
        try:
            value = float(text)
        except ValueError:
            return None
    else:
        value = parse_length(text, scene.units)
    if value is None or abs(value) < 1e-12:
        return None
    if joint.kind == driver.kind:
        return value
    return value / 360.0 if joint.kind == joints.SLIDER else 360.0 / value


def _joint_on(scene, obj, but=None):
    """The joint a part clicked stands for: the one it turns or slides on,
    or else one it is the base of."""
    ids = joints.body(scene, obj.id)
    mine = [j for j in joints.follow(scene) if j is not but]
    return (next((j for j in mine if j.part.id in ids), None)
            or next((j for j in mine if j.base.id in ids), None))


@command("gear", aliases=("rack", "couple"))
def cmd_gear(ctx):
    """Let one joint drive another at a ratio, as two gears, a pinion on a
    rack or a belt. Click the part of the joint that drives, then the part
    of the one it drives. The ratio is read off the parts: two gears by
    their sizes, turning the other way unless one runs inside the other, a
    rack by how far the pinion's rim goes. Type another ratio, for a rack
    its length per turn, or Reverse for the other way. Either joint then
    moves the other, in Pose, in the Joints panel and with the SpaceMouse,
    and each stops where the other is at its limit. A joint has one that
    drives it. In the Joints panel its row shows the ratio to change, less
    than 0 for the other way, and Unlink lets it go again."""
    scene = ctx.scene
    if len(joints.follow(scene)) < 2:
        ctx.echo("Gear needs two joints. Hinge and Slider make them.")
        return
    driver = driven = None
    try:
        while driver is None:
            picked = yield SelectReq(
                "Click the part of the joint that drives", kinds=KINDS,
                max_count=1, allow_preselected=False, gumball=False,
                allow_locked=True,
                accept=lambda o: _joint_on(scene, o) is not None)
            if not isinstance(picked, list) or not picked:
                return
            driver = _joint_on(scene, picked[0])
        light(ctx, driver.id)
        while driven is None:
            picked = yield SelectReq(
                f"Click the part of the joint {driver.name} drives",
                kinds=KINDS, max_count=1, allow_preselected=False,
                gumball=False, allow_locked=True,
                accept=lambda o: _joint_on(scene, o, driver) is not None)
            if not isinstance(picked, list) or not picked:
                return
            driven = _joint_on(scene, picked[0], driver)
            if driven is not None and joints.leads_to(scene, driven.id,
                                                      driver.id):
                ctx.echo(f"{driven.name} drives {driver.name} already. "
                         "Pick another part.")
                driven = None
        light(ctx, driven.id)
        ratio = joints.suggested_ratio(scene, driven, driver)
        while True:
            answer = yield OptionReq(
                f"{driven.name} {ratio_text(scene, driven, driver, ratio)}."
                " Type another, Enter when done", options=["Reverse", "Done"],
                default="Done", gumball=False,
                read=lambda t: read_ratio(scene, driven, driver, t))
            if answer == "Done":
                break
            ratio = -ratio if answer == "Reverse" else float(answer)
    finally:
        light(ctx, None)
    was = joints.drives(scene, driven)
    joints.couple(scene, driven.id, driver.id, ratio)
    driven = joints.find(scene, driven.id)
    link = joints.circle(scene, driven)
    if link is not None and link.driven(link.index[driven.id]) is None:
        ctx.echo(f"{driven.name} now goes with {driver.name}, but they "
                 "cannot move: the other joints and locked parts hold them.")
    else:
        instead = (f" instead of {was.name}" if was is not None
                   and was.id != driver.id else "")
        ctx.echo(f"{driven.name} now goes with {driver.name}{instead}. "
                 "Pose moves them, or the Joints panel.")
    show_panel = getattr(getattr(ctx, "window", None), "show_joints", None)
    if show_panel is not None:
        show_panel()


@command("pose")
def cmd_pose(ctx):
    """Move parts on their joints: drag a part in the model and it turns or
    slides as its joint lets it, with everything that hangs on it. In a
    closed mechanism all the others follow, until one is at its limit. A typed
    number sets the joint moved last, a name and a number that one, as
    "Hinge 01=30". Home puts every joint back to its home, 0 unless the
    Joints panel sets another, Enter keeps the pose, Esc puts everything
    back. Parts that run into others turn red a moment after they stop,
    and are named when let go; those that did so before are left alone.
    With a SpaceMouse, click a part and the puck moves it on its
    joint: turn the cap for a hinge, push it for a slider. A click beside
    the parts gives the puck back to the view."""
    scene = ctx.scene
    if not joints.follow(scene):
        ctx.echo("There are no joints yet. Hinge and Slider make one.")
        return
    before = {i: (scene.get(i).shape, scene.get(i)._mesh)
              for j in scene.joints for i in joints.linked(scene, j.part.id)}
    hand = Hand(ctx)
    watch = ctx.selection.clash_watch = Clashes(ctx)
    if len(scene.joints) == 1:
        hand.joint = scene.joints[0]
    done = False
    try:
        while True:
            prompt = "Drag a part on its joint"
            if hand.joint is not None:
                now = value_text(scene, hand.joint, hand.joint.value())
                prompt += f", or type {hand.joint.name} ({now})"
            answer = yield DragReq(prompt, hand=hand,
                                   extra_options=("Home", "Done"))
            ctx.selection.live_preview = None
            pushed = hand.landed()          # Enter with the puck off rest
            if pushed is not None:
                _answer(ctx, hand, pushed)
            if answer in (None, "Done"):
                break
            _answer(ctx, hand, answer)
            watch.check(say=True)
        done = True
    finally:
        hand.let_go()
        watch.stop()
        ctx.selection.clash_watch = None
        if not done:
            for i, (shape, mesh) in before.items():
                if scene.get(i) is not None and scene.get(i).shape is not shape:
                    scene.replace_shape(i, shape, mesh=mesh)


def _answer(ctx, hand, answer):
    scene = ctx.scene
    if answer == "Home":
        joints.all_home(scene)
        return
    name, _, text = answer.rpartition("=")
    joint = joints.find(scene, name) if name else hand.joint
    if joint is None:
        ctx.echo(f"No joint is called {name}." if name else
                 "Drag a part first, or name the joint: Hinge 01=30.")
        return
    if name and not text:
        hand.joint = joint                  # its part was clicked
        return
    value = read_value(scene, joint, text)
    if value is None:
        ctx.echo(f"{text} is not a value for {joint.name}.")
        return
    hand.joint = joint
    try:
        short = why_short(scene, joint,
                          joints.set_value(scene, joint, value))
        if short:
            ctx.echo(short)
    except g.GeometryError as exc:
        ctx.echo(str(exc))


@command("joints", aliases=("jointspanel",), mutates=False, space="any")
def cmd_joints(ctx):
    """Open the Joints panel: a slider for every hinge and slider in the
    drawing, with its value, its home and its limits. A row under the cursor lights
    the joint's axis and parts in the model."""
    window = getattr(ctx, "window", None)
    if window is None or not hasattr(window, "show_joints"):
        ctx.echo("The Joints panel needs the app window.")
    else:
        window.show_joints()
    yield from ()
