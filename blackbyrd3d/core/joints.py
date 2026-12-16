"""Joints: two parts that turn about an axis or slide along it.

A joint only watches. It remembers both parts as they stood when it was made
and reads off their geometry how each has been moved since, so it follows
whatever moves them and never holds anything back. Its value is where the
parts stand now; only `set_value` moves them.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field, replace

import numpy as np

from . import geometry as g
from .mating import turned_about
from .scene import outer_group
from .tolerance import tol

HINGE, SLIDER = "Hinge", "Slider"
KINDS = (HINGE, SLIDER)
APART = "The parts were moved apart."
_EDGES = 12                  # edges a part is recognised by


@dataclass
class _Side:
    """One of the two parts: an object, and where it has gone since."""
    id: str
    marks: np.ndarray | None = None     # points on it as it was joined
    moved: np.ndarray = field(default_factory=lambda: np.eye(4))
    seen: object = None                 # the shape `moved` was read from
    box: tuple | None = None
    lost: bool = False                  # changed and gone elsewhere at once

    def follow(self, obj):
        shape = obj.shape
        if shape is None or shape is self.seen:
            return
        points, box = _marks(shape), obj.bbox()
        if self.marks is None:
            self.marks = points
        else:
            moved = _rigid_between(self.marks, points)
            if moved is not None:
                self.moved, self.lost = moved, False
            else:
                # cut, filleted or stretched: a change of the part, not a move
                self.lost = self.box is None or not _touch(self.box, box)
                self.marks = _through(np.linalg.inv(self.moved), points)
        self.seen, self.box = shape, box

    def settle(self):
        """What is now counts as how it was joined."""
        self.marks = _through(self.moved, self.marks)
        self.moved, self.lost = np.eye(4), False


@dataclass
class Joint:
    id: str
    name: str
    kind: str
    part: _Side                         # the one that was brought
    base: _Side                         # the one it was brought to
    origin: tuple                       # on the axis, as it was joined
    axis: tuple
    low: float | None = None
    high: float | None = None
    home: float = 0.0
    span: tuple | None = None           # ends of the axis picked, from origin

    def clone(self) -> "Joint":
        return replace(self, part=replace(self.part), base=replace(self.base))

    def axis_now(self) -> tuple:
        m = self.base.moved
        return (_through(m, [self.origin])[0],
                m[:3, :3] @ np.asarray(self.axis, float))

    def pose(self, value: float) -> np.ndarray:
        """How far the part is from where it was joined at `value`."""
        o, a = np.asarray(self.origin, float), np.asarray(self.axis, float)
        m = np.eye(4)
        if self.kind == SLIDER:
            m[:3, 3] = value * a
        else:
            m[:3, :3] = turned_about(a, math.radians(value))
            m[:3, 3] = o - m[:3, :3] @ o
        return m

    def relative(self) -> np.ndarray:
        return np.linalg.inv(self.base.moved) @ self.part.moved

    def value(self) -> float:
        """Degrees turned or the length slid since it was joined."""
        m, a = self.relative(), np.asarray(self.axis, float)
        if self.kind == SLIDER:
            o = np.asarray(self.origin, float)
            return float(np.dot(_through(m, [o])[0] - o, a))
        side = np.cross(a, np.eye(3)[int(np.argmin(np.abs(a)))])
        side /= np.linalg.norm(side)
        to = m[:3, :3] @ side
        angle = math.degrees(math.atan2(float(np.dot(np.cross(side, to), a)),
                                        float(np.dot(side, to))))
        return self._within(angle)

    def _within(self, angle: float) -> float:
        """The same angle, a whole turn on if only that is in the limits. A
        hair over one is on it, not a turn away."""
        def over(v):
            past = max(v - (math.inf if self.high is None else self.high),
                       (-math.inf if self.low is None else self.low) - v)
            return past if past > 1e-6 else 0.0
        return min((angle, angle - 360.0, angle + 360.0), key=over)

    def clamped(self, value: float) -> float:
        if self.low is not None:
            value = max(value, self.low)
        if self.high is not None:
            value = min(value, self.high)
        return float(value)

    def parted(self) -> bool:
        """Whether the parts stand in a way the joint cannot put them."""
        if self.part.lost or self.base.lost:
            return True
        size = 1.0
        if self.part.box is not None:
            size = float(np.linalg.norm(np.subtract(*self.part.box))) or 1.0
        o = np.asarray(self.origin, float)
        probe = np.vstack([o, o + size * np.eye(3)])
        off = (_through(self.relative(), probe)
               - _through(self.pose(self.value()), probe))
        slack = max(100 * tol(), 1e-6 * size, 1e-9 * float(np.abs(o).max()))
        return float(np.linalg.norm(off, axis=1).max()) > slack


def _through(m, points) -> np.ndarray:
    return np.asarray(points, float) @ m[:3, :3].T + m[:3, 3]


def _marks(shape) -> np.ndarray:
    """Points that go where the shape goes."""
    from . import occ
    edges = g.edges_of(shape)
    step = max(1, math.ceil(len(edges) / _EDGES))
    points = []
    for edge in edges[::step]:
        try:
            curve = occ.edge_adaptor(edge)
            a, b = curve.FirstParameter(), curve.LastParameter()
            points += [g.pnt_tuple(curve.Value(a + t * (b - a)))
                       for t in (0.0, 0.3, 0.65)]
        except Exception:                                 # noqa: BLE001
            continue                 # an edge without a curve, a cone's tip
    return np.array(points, float).reshape(-1, 3)


def _rigid_between(a, b) -> np.ndarray | None:
    """The 4x4 that turns and moves points `a` onto `b`, None if none does."""
    if a.shape != b.shape or len(a) < 3:
        return None
    ca, cb = a.mean(axis=0), b.mean(axis=0)
    p, q = a - ca, b - cb
    u, _s, vt = np.linalg.svd(p.T @ q)
    flip = np.sign(np.linalg.det(vt.T @ u.T)) or 1.0
    turn = vt.T @ np.diag([1.0, 1.0, flip]) @ u.T
    size = float(np.abs(p).max()) or 1.0
    slack = max(tol(), 1e-9 * size,
                1e-14 * float(max(np.abs(a).max(), np.abs(b).max())))
    if float(np.abs(p @ turn.T - q).max()) > slack:
        return None
    m = np.eye(4)
    m[:3, :3], m[:3, 3] = turn, cb - turn @ ca
    return m


def _touch(a, b) -> bool:
    return bool(np.all(np.asarray(a[0]) <= np.asarray(b[1]))
                and np.all(np.asarray(b[0]) <= np.asarray(a[1])))


def axis_offers(shape, kind: str, index: int) -> list:
    """What a face or an edge offers to turn about or slide along, as
    `mating.offers` does: round ones their axis, a straight edge itself."""
    from . import mating
    found = [f for f in mating.offers(shape, kind, index)
             if f[0] in ("axis", *mating.ROUND)]
    if found or kind != "edge":
        return found
    pts = np.asarray(g.sample_curve(g.edges_of(shape)[index], 9), float)
    along = pts[-1] - pts[0]
    length = float(np.linalg.norm(along))
    if length < tol():
        return []
    along /= length
    off = (pts - pts[0]) - np.outer((pts - pts[0]) @ along, along)
    if float(np.linalg.norm(off, axis=1).max()) > max(tol(), 1e-6 * length):
        return []
    return [("axis", tuple((pts[0] + pts[-1]) / 2), tuple(along))]


# -- the scene's joints ------------------------------------------------------

def follow(scene) -> list:
    """Bring every joint up to date with where its parts are; the joints."""
    for joint in scene.joints:
        for side in (joint.part, joint.base):
            obj = scene.get(side.id)
            if obj is not None:
                side.follow(obj)
    return scene.joints


def span_of(shape, kind: str, index: int, origin, axis) -> tuple | None:
    """Where an edge or a face begins and ends along an axis, None for one
    with no length that way."""
    edges = (g.edges_of(g.faces_of(shape)[index]) if kind == "face"
             else [g.edges_of(shape)[index]])
    points = np.vstack([g.sample_curve(e, 25) for e in edges])
    along = (points - np.asarray(origin, float)) @ np.asarray(axis, float)
    low, high = float(along.min()), float(along.max())
    return (low, high) if high - low > 10 * tol() else None


def _extent(scene, ids, origin, axis) -> tuple:
    """Where objects begin and end along an axis, from `origin`."""
    a = np.asarray(axis, float)
    side = np.cross(a, np.eye(3)[int(np.argmin(np.abs(a)))])
    side /= np.linalg.norm(side)
    m = np.eye(4)
    m[:3, :3] = [a, side, np.cross(a, side)]
    m[:3, 3] = -m[:3, :3] @ np.asarray(origin, float)
    boxes = [g.bbox(g.apply_matrix(scene.get(i).shape, m)) for i in ids]
    return min(b[0][0] for b in boxes), max(b[1][0] for b in boxes)


def travel(scene, part_id, base_id, origin, axis, span) -> tuple:
    """(low, high) a part can slide along the picked axis. Where the base
    goes on past its end, as at the back of a cabinet, the part stops there.
    At an open end it can come all the way out, unless it is a short one on
    a long rail. (None, None) if it does not fit."""
    start, end = _extent(scene, body(scene, part_id), origin, axis)
    base = _extent(scene, body(scene, base_id), origin, axis)
    slack = max(100 * tol(), 1e-6 * (span[1] - span[0]))
    short = end - start <= (span[1] - span[0]) / 2
    low = span[0] - (start if short or base[0] < span[0] - slack else end)
    high = span[1] - (end if short or base[1] > span[1] + slack else start)
    # never past where it stands, so nothing jumps
    low, high = round(min(low, 0.0), 6), round(max(high, 0.0), 6)
    return (low, high) if high - low > slack else (None, None)


def add(scene, kind, part_id, base_id, origin, axis, span=None) -> Joint:
    names = {j.name for j in scene.joints}
    n = next(n for n in range(1, len(names) + 2)
             if f"{kind} {n:02d}" not in names)
    a = np.asarray(axis, float)
    joint = Joint(uuid.uuid4().hex[:8], f"{kind} {n:02d}", kind,
                  _Side(part_id), _Side(base_id),
                  tuple(float(c) for c in origin),
                  tuple(float(c) for c in a / np.linalg.norm(a)), span=span)
    scene.joints = [*scene.joints, joint]
    follow(scene)
    scene.notify("objects")
    return joint


def remove(scene, joint_id: str):
    scene.joints = [j for j in scene.joints if j.id != joint_id]
    scene.notify("objects")


def change(scene, joint_id: str, **fields):
    scene.joints = [replace(j, **fields) if j.id == joint_id else j
                    for j in scene.joints]
    scene.notify("objects")


def find(scene, name: str) -> Joint | None:
    """A joint by its id or its name."""
    low = name.strip().lower()
    return next((j for j in scene.joints
                 if j.id == name or j.name.lower() == low), None)


def update(scene, joint_id: str):
    """Take the parts as they stand now for how they were joined: the axis
    stays with the base, and the value is 0 again, its home too."""
    for joint in follow(scene):
        if joint.id == joint_id:
            origin, axis = joint.axis_now()
            joint.origin, joint.axis = tuple(origin), tuple(axis)
            joint.home = 0.0
            joint.part.settle()
            joint.base.settle()
    scene.notify("objects")


def body(scene, obj_id: str) -> frozenset:
    """The ids that move with an object: its group, or itself."""
    obj = scene.get(obj_id)
    group = outer_group(obj.group_id) if obj is not None else None
    if group is None:
        return frozenset((obj_id,))
    return frozenset(o.id for o in scene.all()
                     if o.group_id and outer_group(o.group_id) == group)


def linked(scene, obj_id: str, without=None) -> set:
    """The ids of every part joined to an object, directly or through
    others, its own body included; `without` one joint."""
    found, queue = set(), [obj_id]
    while queue:
        oid = queue.pop()
        if oid in found or scene.get(oid) is None:
            continue
        ids = body(scene, oid)
        found |= ids
        for j in scene.joints:
            if j is not without:
                if j.part.id in ids:
                    queue.append(j.base.id)
                if j.base.id in ids:
                    queue.append(j.part.id)
    return found


def _held(scene, ids) -> bool:
    return any(scene.is_locked(scene.get(i)) for i in ids
               if scene.get(i) is not None)


def problem(scene, joint) -> str | None:
    """Why a joint cannot move its parts, or None if it can."""
    if scene.get(joint.part.id) is None or scene.get(joint.base.id) is None:
        return "One of its parts is gone."
    if joint.base.id in body(scene, joint.part.id):
        return "Both parts are in one group."
    if joint.parted():
        return APART
    return None


def moving(scene, joint) -> tuple:
    """(ids, +1 or -1) of what goes when the joint's value changes: the
    part and all that hangs on it, or the base's side if the part's is
    locked. ((), 0) when neither can by itself: both are locked, or the
    joints lead round in a circle."""
    side = linked(scene, joint.part.id, joint)
    if joint.base.id in side:
        return (), 0
    if not _held(scene, side):
        return tuple(sorted(side)), 1
    other = linked(scene, joint.base.id, joint)
    return (tuple(sorted(other)), -1) if not _held(scene, other) else ((), 0)


@dataclass
class Reach:
    """What bringing a joint to a value does."""
    parts: dict                         # object id -> the 4x4 it moves by
    value: float                        # where the joint gets to
    values: dict                        # joint id -> value, of all that change
    blocker: Joint | None = None        # whose limit was in the way
    short: bool = False                 # it did not get all the way


def circle(scene, joint):
    """The `Linkage` a joint is part of, None where it moves on its own."""
    if moving(scene, joint)[0]:
        return None
    from .linkage import Linkage
    kept = getattr(scene, "_linkage", None)
    if (kept is None or kept[0] != scene.revision
            or joint.id not in kept[1].index):
        kept = scene._linkage = (scene.revision, Linkage(
            scene, [joint.part.id, joint.base.id], joint.base.id))
    return kept[1]


def reach(scene, joint, value: float) -> Reach:
    """What moves, and how, to bring a joint to `value`, also from apart.
    In a closed mechanism every other joint gives way within its limits."""
    to = joint.clamped(value)
    ids, sign = moving(scene, joint)
    if ids:
        if sign > 0:
            m = (joint.base.moved @ joint.pose(to)
                 @ np.linalg.inv(joint.part.moved))
        else:
            m = (joint.part.moved @ np.linalg.inv(joint.pose(to))
                 @ np.linalg.inv(joint.base.moved))
        return Reach(dict.fromkeys(ids, square(m)), to, {joint.id: to})
    link = circle(scene, joint)
    i = link.index.get(joint.id)
    if i is None:
        raise g.GeometryError(
            f"{joint.name} cannot move: its parts were moved apart in a "
            "closed mechanism. Undo that, or remove the joint.")
    if link.led != joint.id:
        link.led, link.u = joint.id, np.zeros_like(link.u)
    if joint.kind == HINGE and joint.low is None and joint.high is None:
        to += 360.0 * round((link.value(i) - to) / 360.0)
    stood = link.value(i)
    got = link.go(i, to) if link.driven(i) is not None else stood
    if abs(got - stood) < 1e-3 < abs(to - stood) and link.blocker is None:
        # at the end of its swing only the others can start it off
        ways = link.ways_off(i)
        if not ways and link.driven(i) is None:
            raise g.GeometryError(f"{joint.name} cannot move: the other "
                                  "joints and locked parts hold it.")
        here = link.u
        for link.u in ways:
            if (link.value(i) - stood) * (to - stood) > 0:
                got = link.go(i, to)
                break
        else:
            link.u = here
    return reached(link, i, abs(got - to) > 1e-5)


def reached(link, i: int, short: bool = False) -> Reach:
    """Where a linkage stands now, led by its joint `i`."""
    return Reach({oid: square(m) for oid, m in link.parts().items()},
                 link.value(i), link.values(), link.blocker, short)


def place(scene, parts: dict):
    """Move objects by the 4x4 each has."""
    alike = {}
    for oid, m in parts.items():
        if not np.allclose(m, np.eye(4), rtol=0, atol=1e-12):
            alike.setdefault(m.tobytes(), (m, []))[1].append(oid)
    with scene.batched():
        for m, ids in alike.values():
            scene.move(ids, m)


def set_value(scene, joint, value: float) -> Reach:
    follow(scene)
    done = reach(scene, joint, value)
    place(scene, done.parts)
    follow(scene)
    return done


def all_home(scene):
    """Every joint to its home. In a closed mechanism not all can have
    theirs, and one that was set goes before those left at 0."""
    for joint in sorted(scene.joints, key=lambda j: j.home != 0.0):
        try:
            set_value(scene, joint, joint.home)
        except g.GeometryError:
            continue


def square(m) -> np.ndarray:
    """`m` with its turn made exact again after several were put together."""
    u, _s, vt = np.linalg.svd(m[:3, :3])
    out = np.array(m, float)
    out[:3, :3] = u @ vt
    return out


def joint_of(scene, obj_id: str) -> Joint | None:
    """The joint that moves an object when it is dragged: the one towards
    what stands still, a locked part or else the last base."""
    ids = body(scene, obj_id)
    if _held(scene, ids):
        return None
    mine = [j for j in scene.joints if problem(scene, j) is None
            and (j.part.id in ids or j.base.id in ids)]
    if _held(scene, linked(scene, obj_id)):
        for j in mine:
            go, _sign = moving(scene, j)
            if not ids <= set(go):
                continue
            far = j.base.id if j.part.id in ids else j.part.id
            if _held(scene, linked(scene, far, j)):
                return j
    else:
        j = next((j for j in mine if j.part.id in ids), None)
        if j is None or moving(scene, j)[0]:
            return j
    j = next((j for j in mine if not moving(scene, j)[0]), None)
    if j is None:
        return None
    link = circle(scene, j)
    link.u, link.led = np.zeros_like(link.u), None
    lead = link.lead(obj_id)
    return None if lead is None else link.links[lead[0]].joint


def lit(scene, joint_id: str) -> tuple | None:
    """(ids of the part, the base's id, the two ends of the axis) to show a
    joint by. A slider's axis is as long as the one picked; others reach a
    little past the part, and what a slider runs on."""
    joint = next((j for j in follow(scene) if j.id == joint_id), None)
    if joint is None or scene.get(joint.part.id) is None:
        return None
    ids = body(scene, joint.part.id)
    origin, axis = joint.axis_now()
    if joint.kind == SLIDER and joint.span is not None:
        return (ids, joint.base.id,
                origin + np.array(joint.span).reshape(2, 1) * axis)
    reach_of = set(ids)
    if joint.kind == SLIDER and scene.get(joint.base.id) is not None:
        reach_of.add(joint.base.id)
    lows, highs = zip(*(scene.get(i).bbox() for i in reach_of))
    box = np.array([np.min(lows, axis=0), np.max(highs, axis=0)])
    corners = np.array([[box[i, 0], box[j, 1], box[k, 2]]
                        for i in (0, 1) for j in (0, 1) for k in (0, 1)])
    along = (corners - origin) @ axis
    spare = 0.15 * float(np.linalg.norm(box[1] - box[0]))
    reach = np.array([[min(along.min(), 0.0) - spare],
                      [max(along.max(), 0.0) + spare]])
    return ids, joint.base.id, origin + reach * axis


# -- in the file -------------------------------------------------------------

def to_json(scene) -> list:
    out = []
    for j in follow(scene):
        if scene.get(j.part.id) is None or scene.get(j.base.id) is None:
            continue
        out.append({
            "id": j.id, "name": j.name, "kind": j.kind,
            "origin": list(map(float, j.origin)),
            "axis": list(map(float, j.axis)), "low": j.low, "high": j.high,
            "home": j.home, "span": j.span,
            **{key: {"id": side.id, "marks": side.marks.tolist(),
                     "moved": side.moved.tolist(), "lost": side.lost}
               for key, side in (("part", j.part), ("base", j.base))}})
    return out


def from_json(saved, ids: dict) -> list:
    """The joints a file holds, on the objects `ids` maps its own to."""
    def side(d):
        return _Side(ids[d["id"]],
                     np.array(d["marks"], float).reshape(-1, 3),
                     np.array(d["moved"], float).reshape(4, 4),
                     lost=bool(d.get("lost")))

    out = []
    for d in saved or ():
        try:
            out.append(Joint(
                str(d["id"]), str(d["name"]),
                SLIDER if d["kind"] == SLIDER else HINGE,
                side(d["part"]), side(d["base"]),
                tuple(float(c) for c in d["origin"]),
                tuple(float(c) for c in d["axis"]),
                *(None if d.get(k) is None else float(d[k])
                  for k in ("low", "high")),
                home=float(d.get("home") or 0.0),
                span=tuple(map(float, d["span"])) if d.get("span") else None))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def rescaled(joints, ids: dict, factor: float, taken: set) -> list:
    """Another scene's joints for this one, on the objects `ids` maps its
    own to, lengths times `factor`, named unlike those `taken`."""
    out = []
    for j in joints:
        if j.part.id not in ids or j.base.id not in ids:
            continue
        sides = []
        for side in (j.part, j.base):
            moved = side.moved.copy()
            moved[:3, 3] *= factor
            sides.append(_Side(ids[side.id], None if side.marks is None
                               else side.marks * factor, moved,
                               lost=side.lost))
        limits = {}
        if j.kind == SLIDER:
            limits = {k: None if v is None else v * factor
                      for k, v in (("low", j.low), ("high", j.high),
                                   ("home", j.home))}
        name, n = j.name, 1
        while name in taken:
            n += 1
            name = f"{j.name} ({n})"
        taken.add(name)
        out.append(replace(j, id=uuid.uuid4().hex[:8], name=name,
                           part=sides[0], base=sides[1],
                           origin=tuple(c * factor for c in j.origin),
                           span=j.span and tuple(c * factor for c in j.span),
                           **limits))
    return out
