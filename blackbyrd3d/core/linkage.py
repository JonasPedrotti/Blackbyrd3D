"""Closed mechanisms: parts whose joints lead round in a circle.

In a simple chain a joint moves what hangs on it and nothing else changes. In
a circle every joint has to give way to every other, so their values are
solved for together. The motion is followed in small steps from where the
parts stand, which keeps a mechanism from flipping to its other pose.
"""

from __future__ import annotations

import math
import time

import numpy as np

from .tolerance import tol

_STEP = 0.05                 # of the size, and as radians for a hinge
_NOISE = 1e-6                # a direction weaker than this is none


def _shift(p) -> np.ndarray:
    m = np.eye(4)
    m[:3, 3] = p
    return m


def _cross(a, b) -> np.ndarray:
    """The cross products along the last axis: np.cross takes ten times as
    long on one pair, and a drag asks for hundreds."""
    (ax, ay, az), (bx, by, bz) = np.moveaxis(a, -1, 0), np.moveaxis(b, -1, 0)
    return np.stack([ay * bz - az * by, az * bx - ax * bz,
                     ax * by - ay * bx], axis=-1)


def _turn_of(r) -> np.ndarray:
    """The rotation vector of a 3x3."""
    w = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]]) / 2
    s, c = float(np.linalg.norm(w)), (float(np.trace(r)) - 1.0) / 2
    if s > 1e-9:
        return w * (math.atan2(s, c) / s)
    if c > 0:
        return w
    values, vectors = np.linalg.eigh((r + r.T) / 2)
    return math.pi * vectors[:, int(np.argmax(values))]


class _Link:
    """A joint between two nodes, as it stands at the start."""

    def __init__(self, joint, part, base, centre):
        self.joint, self.part, self.base = joint, part, base
        self.slides = joint.kind == "Slider"
        o, a = joint.axis_now()
        self.o, self.a = o - centre, a / np.linalg.norm(a)
        self.start = joint.value()
        off = (joint.base.moved @ joint.pose(self.start)
               @ np.linalg.inv(joint.part.moved))
        # 1e-7 off from the last move is taken up again, not added to
        self.off = _shift(-centre) @ off @ _shift(centre)


class Linkage:
    """The parts joined to some objects and how they can move together.

    `u` holds how far each joint has gone from its start, hinges as radians
    times `size` so that turning and sliding weigh alike."""

    def __init__(self, scene, seeds, prefer=None):
        from . import joints
        self.blocker = None             # the joint whose limit stopped it
        self.led = None                 # the id of the one that moves the rest
        ids = set()
        for seed in seeds:
            ids |= joints.linked(scene, seed)
        self.nodes, self.node_of = [], {}
        held = set()
        for oid in sorted(ids):
            if oid in self.node_of:
                continue
            body = joints.body(scene, oid)
            if joints._held(scene, body):
                held |= body
            else:
                self._node(body)
        ground = self._node(frozenset(held)) if held else None
        # drawn boxes: they only set a scale, and measuring a turned
        # B-spline part exactly took up to a second each grab
        from .scene import drawn_box
        boxes = np.array([drawn_box(scene.get(i)) for i in ids], float)
        low, high = boxes[:, 0].min(axis=0), boxes[:, 1].max(axis=0)
        self.centre = (low + high) / 2
        self.size = float(np.linalg.norm(high - low)) / 2 or 1.0
        self.slack = max(tol(), 1e-7 * self.size)
        self.middle = [np.mean([np.mean(drawn_box(scene.get(i)), axis=0)
                                for i in body], axis=0) - self.centre
                       if body else self.centre for body in self.nodes]

        self.links, welds = [], []
        for j in scene.joints:
            part, base = (self.node_of.get(s.id) for s in (j.part, j.base))
            if part is None or base is None or part == base:
                continue
            if joints.problem(scene, j) is None:
                self.links.append(_Link(j, part, base, self.centre))
            else:
                welds.append((part, base))
        self.index = {k.joint.id: i for i, k in enumerate(self.links)}
        # (driven, driver, k): u of the driven is k times the driver's
        self.gears, self.gain = [], 1.0
        for i, k in enumerate(self.links):
            if k.joint.drive and k.joint.drive[0] in self.index:
                n = self.index[k.joint.drive[0]]
                ratio = k.joint.drive[1] * self._per(self.links[n]) / (
                    self._per(k))
                if abs(ratio) > 1e-12:
                    self.gears.append((i, n, ratio))
                    self.gain *= max(abs(ratio), 1.0 / abs(ratio))
        self.root = ground if ground is not None else self._last_base(
            self.node_of[prefer if prefer is not None else seeds[0]])
        self._grow(welds)
        self.low = np.array([self._end(k, k.joint.low, -math.inf)
                             for k in self.links])
        self.high = np.array([self._end(k, k.joint.high, math.inf)
                              for k in self.links])
        self.u = np.zeros(len(self.links))
        self._ways = None               # the last answer of `ways_off`
        self._stops = {}                # (link, way) -> where it ends there
        # the joints all at once
        self._slides = np.array([k.slides for k in self.links], bool)
        self._o = np.array([k.o for k in self.links]).reshape(-1, 3)
        self._a = np.array([k.a for k in self.links]).reshape(-1, 3)
        self._about = np.array([[[0, -z, y], [z, 0, -x], [-y, x, 0]]
                                for x, y, z in self._a]).reshape(-1, 3, 3)
        self._about2 = self._about @ self._about

    def _per(self, link) -> float:
        """How much a joint's value changes for each bit of its `u`."""
        return 1.0 if link.slides else math.degrees(1.0 / self.size)

    def _node(self, body) -> int:
        self.nodes.append(body)
        for i in body:
            self.node_of[i] = len(self.nodes) - 1
        return len(self.nodes) - 1

    def _last_base(self, node) -> int:
        """What stands still when nothing is locked: the base of the base."""
        seen = [node]
        while True:
            on = next((k.base for k in self.links if k.part == seen[-1]
                       and k.base not in seen), None)
            if on is None:
                return seen[-1]
            seen.append(on)

    def _end(self, link, end, free):
        if end is None:
            return free
        gone = self.inward(link, end - link.start)
        return min(gone, 0.0) if free < 0 else max(gone, 0.0)

    def _grow(self, welds):
        """A tree from the root to every node; the joints left over close
        the circles."""
        self.paths, self.roots = {self.root: ()}, [self.root]
        self._order, used = [], set()
        queue = [self.root]
        while True:
            while queue:
                at = queue.pop(0)
                for i, k in enumerate(self.links):
                    for near, far, way in ((k.base, k.part, 1),
                                           (k.part, k.base, -1)):
                        if near == at and far not in self.paths:
                            self.paths[far] = (*self.paths[at], (i, way))
                            self._order.append((far, at, i, way))
                            used.add(i)
                            queue.append(far)
            # what only a joint pulled apart holds goes along as it is
            for a, b in welds:
                for near, far in ((a, b), (b, a)):
                    if not queue and near in self.paths and (
                            far not in self.paths):
                        self.paths[far] = self.paths[near]
                        self._order.append((far, near, None, 0))
                        queue.append(far)
            if not queue:
                # parts only geared to these stand still at their own base
                left = next((k for k in self.links if k.part not in self.paths
                             or k.base not in self.paths), None)
                if left is None:
                    break
                other = left.base if left.base not in self.paths else left.part
                root = self._last_base(other)
                root = other if root in self.paths else root
                self.paths[root] = ()
                self.roots.append(root)
                queue.append(root)
        self.closing = [i for i, k in enumerate(self.links)
                        if i not in used and k.part in self.paths
                        and k.base in self.paths]

    # -- values --

    def inward(self, link, by):
        return by if link.slides else math.radians(by) * self.size

    def outward(self, link, u):
        return u if link.slides else math.degrees(u / self.size)

    def value(self, i) -> float:
        return self.links[i].start + self.outward(self.links[i], self.u[i])

    def values(self) -> dict:
        return {k.joint.id: self.value(i) for i, k in enumerate(self.links)}

    # -- where everything is --

    def _placed(self, u) -> tuple:
        """Each node's 4x4 from the start, and each joint's own motion."""
        by = np.where(self._slides, 0.0, u / self.size)[:, None, None]
        own = np.zeros((len(u), 4, 4))
        own[:, 3, 3] = 1.0
        turn = (np.eye(3) + np.sin(by) * self._about
                + (1.0 - np.cos(by)) * self._about2)
        own[:, :3, :3] = turn
        own[:, :3, 3] = (self._o - (turn @ self._o[:, :, None])[:, :, 0]
                         + np.where(self._slides, u, 0.0)[:, None] * self._a)
        at = {root: np.eye(4) for root in self.roots}
        for far, near, i, way in self._order:
            if i is None:
                at[far] = at[near]
            else:
                at[far] = at[near] @ (own[i] if way > 0
                                      else np.linalg.inv(own[i]))
        return at, own

    def _twists(self, at) -> np.ndarray:
        """How each joint carries what is on it: (6, joints) as a turn and
        the speed at the centre."""
        if not self.links:
            return np.zeros((6, 0))
        m = np.array([at.get(k.base, np.eye(4)) for k in self.links])
        a = (m[:, :3, :3] @ self._a[:, :, None])[:, :, 0]
        o = (m[:, :3, :3] @ self._o[:, :, None])[:, :, 0] + m[:, :3, 3]
        turns = ~self._slides[:, None]
        return np.hstack([turns * a / self.size, np.where(
            turns, _cross(o, a) / self.size, a)]).T

    def _of_node(self, twists, node) -> np.ndarray:
        out = np.zeros_like(twists)
        for i, way in self.paths[node]:
            out[:, i] += way * twists[:, i]
        return out

    def _demands(self, u, line=None) -> tuple:
        """(rows, wanted): what a small change of `u` has to do for every
        circle to close, and for `line` to lie on its other line."""
        at, own = self._placed(u)
        twists = self._twists(at)
        rows, wanted = [np.zeros((0, len(u)))], [np.zeros(0)]
        for i in self.closing:
            k = self.links[i]
            to = at[k.base] @ own[i] @ k.off
            off = at[k.part] @ np.linalg.inv(to)
            x = at[k.base][:3, :3] @ k.o + at[k.base][:3, 3]
            go = self._of_node(twists, k.part) - self._of_node(twists, k.base)
            go[:, i] -= twists[:, i]
            speed = go[3:] + _cross(go[:3].T, x).T
            rows += [go[:3] * self.size, speed]
            wanted += [-_turn_of(off[:3, :3]) * self.size,
                       -(off[:3, :3] @ x + off[:3, 3] - x)]
        for i, n, k in self.gears:
            row = np.zeros(len(u))
            row[i], row[n] = 1.0, -k
            rows.append(row[None])
            wanted.append(np.array([k * u[n] - u[i]]))
        if line is not None:
            part, (o1, a1), base, (o2, a2), only_way = line
            p, b = at[part], at[base]
            o1, a1 = p[:3, :3] @ o1 + p[:3, 3], p[:3, :3] @ a1
            o2, a2 = b[:3, :3] @ o2 + b[:3, 3], b[:3, :3] @ a2
            if float(np.dot(a1, a2)) < 0:
                a2 = -a2
            side = np.cross(a1, np.eye(3)[int(np.argmin(np.abs(a1)))])
            side /= np.linalg.norm(side)
            across = np.array([side, np.cross(a1, side)])
            go = self._of_node(twists, part) - self._of_node(twists, base)
            bend = np.cross(a1, a2)
            lean = float(np.linalg.norm(bend))
            if lean > 1e-12:
                bend *= math.atan2(lean, float(np.dot(a1, a2))) / lean
            rows.append(across @ go[:3] * self.size)
            wanted.append(across @ bend * self.size)
            if not only_way:
                rows.append(across @ (go[3:] + _cross(go[:3].T, o1).T))
                wanted.append(across @ (o2 - o1))
        return np.vstack(rows), np.concatenate(wanted)

    def _settle(self, u, fixed=(), line=None, tries=25) -> tuple:
        """(u, whether it closes) with the joints in `fixed` left alone."""
        free = [i for i in range(len(u)) if i not in fixed]
        u, last = u.copy(), math.inf
        for n in range(tries):
            rows, wanted = self._demands(u, line)
            off = float(np.abs(wanted).max()) if len(wanted) else 0.0
            if off < 1e-10 * self.size or (off < self.slack
                                           and off > 0.5 * last):
                return u, True
            if not free or (line is None and n > 5 and off > 0.9 * last):
                break
            last = off
            by = np.linalg.lstsq(rows[:, free], wanted, rcond=_NOISE)[0]
            far = float(np.abs(by).max()) if len(by) else 0.0
            u[free] += by * min(1.0, 0.3 * self.size / max(far, 1e-300))
        rows, wanted = self._demands(u, line)
        return u, not len(wanted) or float(
            np.abs(wanted).max()) < self.slack

    def _over(self, u, but=()) -> int | None:
        """The joint furthest past one of its limits."""
        past = np.maximum(u - self.high, self.low - u)
        past[list(but)] = -math.inf
        i = int(np.argmax(past)) if len(past) else 0
        return i if len(past) and past[i] > 1e-9 * self.size else None

    def _within(self, u, fixed, line=None) -> tuple:
        """`_settle` with every limit kept: (u or None, the joint in the
        way)."""
        fixed, stuck = list(fixed), None
        while True:
            new, ok = self._settle(u, fixed, line)
            if not ok:
                return None, stuck
            over = self._over(new, fixed)
            if over is None:
                return new, stuck
            stuck = over
            u = u.copy()
            u[over] = np.clip(new[over], self.low[over], self.high[over])
            fixed.append(over)

    # -- moving --

    def freedom(self) -> np.ndarray:
        """The ways it can go from here, as rows."""
        rows, _ = self._demands(self.u)
        if not len(rows):
            return np.eye(len(self.u))
        _u, s, vt = np.linalg.svd(rows)
        rank = int(np.sum(s > _NOISE * max(float(s[0]), 1e-300)))
        return vt[rank:]

    def driven(self, i) -> np.ndarray | None:
        """What everything does for each bit joint `i` moves, or None where
        it cannot."""
        free = self.freedom()
        pull = free[:, i]
        size = float(pull @ pull)
        return None if size < 1e-8 else free.T @ pull / size

    def at_dead(self, i) -> bool:
        """Whether joint `i` is at the end of its swing, where it stands
        still for a moment whichever way the others go."""
        free = np.linalg.norm(self.freedom(), axis=0)
        k = self.links[i]
        near = [free[n] for n, o in enumerate(self.links)
                if {o.part, o.base} & {k.part, k.base}]
        return bool(free[i] < 0.25 * max(near, default=0.0))

    def ways_off(self, i) -> list:
        """The states a little further on either way from where joint `i` is
        at the end of its swing, the one nearest to how the parts were
        joined first."""
        if self._ways is not None and self._ways[0] == i and float(
                np.abs(self._ways[1] - self.u).max()) < 2e-3 * self.size:
            return self._ways[2]
        was, k = self.u, self.links[i]
        free = np.linalg.norm(self.freedom(), axis=0)
        near = [n for n, o in enumerate(self.links) if n != i
                and {o.part, o.base} & {k.part, k.base} and free[n] > 0.1]
        near.sort(key=lambda n: (k.part not in (
            self.links[n].part, self.links[n].base), -free[n]))
        found = []
        for n in near:
            for way in (1, -1):
                self.u, start = was, self.links[n].start
                for by in (0.15, 0.6, 1.4):
                    self.go(n, start + self.outward(
                        self.links[n], was[n] + way * by * self.size))
                    if abs(self.u[i] - was[i]) > 1e-5 * self.size:
                        found.append(self.u)
            if found:
                break
        self.u, self.blocker = was, None
        joined = np.array([self.inward(o, o.start) for o in self.links])
        found.sort(key=lambda u: float(np.linalg.norm(u + joined)))
        self._ways = (i, was.copy(), found)
        return found

    def lead(self, obj_id, point=None) -> tuple | None:
        """(i, speed) of the joint to lead with when an object is dragged by
        a point, given as it stood at the start: of the object's own joints
        that move it, the one that tells best how far it has gone. `speed`
        is how the point moves for each bit of that joint's `u`."""
        node = self.node_of[obj_id]
        if node in self.roots or node not in self.paths:
            return None
        at, _own = self._placed(self.u)
        twists = self._of_node(self._twists(at), node)
        free = self.freedom()
        m = at[node]
        x = self.middle[node] if point is None else (
            np.asarray(point, float) - self.centre)
        x = m[:3, :3] @ x + m[:3, 3]
        # the joint it was put on with is the one that says most
        own = next((i for i, k in enumerate(self.links) if k.part == node),
                   None)
        found = []
        for i, k in enumerate(self.links):
            pull = free[:, i]
            much = float(pull @ pull)
            if node not in (k.part, k.base) or much < 1e-8:
                continue
            goes = free.T @ pull / much
            twist = twists @ goes
            speed = twist[3:] + _cross(twist[:3], x)
            # turning where it stands counts as well
            moves = (float(np.linalg.norm(twist[3:]))
                     + float(np.linalg.norm(twist[:3])) * self.size
                     ) / float(np.linalg.norm(goes))
            found.append((moves, much * (20 if i == own else 1), i, speed))
        most = max((f[0] for f in found), default=0.0)
        if most < 1e-6:
            return None
        return max((f for f in found if f[0] > 0.2 * most),
                   key=lambda f: f[1])[2:]

    def motion(self, obj_id, i) -> tuple | None:
        """(turn, speed) of an object's middle for each bit of joint `i`'s
        `u`, None where that joint stands still."""
        free, node = self.freedom(), self.node_of[obj_id]
        pull = free[:, i]
        much = float(pull @ pull)
        if much < 1e-8 or node not in self.paths:
            return None
        at, _own = self._placed(self.u)
        twist = self._of_node(self._twists(at), node) @ (free.T @ pull / much)
        x = at[node][:3, :3] @ self.middle[node] + at[node][:3, 3]
        return twist[:3], twist[3:] + _cross(twist[:3], x)

    def slider_of(self, obj_id) -> int | None:
        """The slider an object is on, as a cylinder's rod or barrel, if it
        can move."""
        node, free = self.node_of[obj_id], self.freedom()
        return next((i for i, k in enumerate(self.links)
                     if k.slides and node in (k.part, k.base)
                     and float(free[:, i] @ free[:, i]) > 1e-8), None)

    def along(self, obj_id, i) -> np.ndarray:
        """The way slider `i` runs now, as it pushes this object."""
        axis = self._twists(self._placed(self.u)[0])[3:, i]
        return axis if self.links[i].part == self.node_of[obj_id] else -axis

    def go(self, i, value) -> float:
        """Bring joint `i` to a value, or as near as the others let it;
        where it got to."""
        self.blocker = None
        end = self.inward(self.links[i], value - self.links[i].start)
        end = float(np.clip(end, self.low[i], self.high[i]))
        way = 1 if end > self.u[i] else -1
        stop = self._stops.get((i, way))
        if stop is not None and (end - stop[0]) * way >= 0 and (
                abs(self.u[i] - stop[0]) <= 1e-9 * self.size):
            self.blocker = stop[1]
            return self.value(i)
        step, least = _STEP * self.size, 1e-7 * self.size
        while abs(end - self.u[i]) > 1e-12 * self.size:
            by = min(step, abs(end - self.u[i]))
            u = self.u.copy()
            u[i] = end if by == abs(end - self.u[i]) else u[i] + way * by
            new, stuck = self._within(u, (i,))
            # a leap is the mechanism flipping over; at the end of a swing the
            # others go by the root of what is left
            near = self.gain * max(12 * by, 1.5 * math.sqrt(by * self.size)
                                   if by < 1e-3 * self.size else 0.0)
            if new is not None and float(np.abs(new - self.u).max()) <= near:
                self.u = new
                step = min(2 * step, _STEP * self.size)
                continue
            if stuck is not None:
                # as far as that joint's limit exactly
                u = self.u.copy()
                u[stuck] = (self.high if new is None and self._nearer_high(
                    stuck, i, way) else self.low)[stuck]
                last, ok = self._settle(u, (stuck,))
                if ok and self._over(last, (stuck,)) is None and (
                        -1e-9 * self.size <= (last[i] - self.u[i]) * way
                        <= by * (1 + 1e-9)):
                    self.u = last
                    self.blocker = self.links[stuck].joint
                    break
            step = by / 2
            if step < least:
                if stuck is not None:
                    self.blocker = self.links[stuck].joint
                break
        if abs(end - self.u[i]) > 1e-9 * self.size:
            self._stops[i, way] = (self.u[i], self.blocker)
        return self.value(i)

    def _nearer_high(self, stuck, i, way) -> bool:
        goes = self.driven(i)
        if goes is None or abs(goes[stuck]) < 1e-12:
            return (self.high[stuck] - self.u[stuck]
                    < self.u[stuck] - self.low[stuck])
        return goes[stuck] * way > 0

    def close(self, part_id, one, base_id, other, only_way=False) -> bool:
        """Bring the axis `one` of a part onto `other` of another, each as
        (point, direction), moving every joint as little as it takes."""
        def line(u):
            return (self.node_of[part_id], (np.asarray(one[0]) - self.centre,
                                            np.asarray(one[1], float)),
                    self.node_of[base_id], (np.asarray(other[0]) - self.centre,
                                            np.asarray(other[1], float)),
                    only_way)
        start, rng = self.u, np.random.default_rng(3)
        for nudge in (0.0, 0.02, 0.05, 0.1, 0.2, 0.3):
            # parts drawn in one straight line do not know which way to fold
            u = start + nudge * self.size * rng.uniform(-1, 1, len(start))
            new, ok = self._settle(np.clip(u, self.low, self.high), (),
                                   line(u), 80)
            if ok and self._over(new) is not None:
                new, _stuck = self._within(np.clip(u, self.low, self.high),
                                           (), line(u))
                ok = new is not None
            if ok:
                self.u = new
                return True
        return False

    def pull(self, obj_id, point, target, across, tries=30,
             budget=0.03) -> bool:
        """Bring `point` of an object, as it stood at the start, towards
        `target` along the directions `across` (rows), with every joint
        between it and what stands still, each moving as little as it
        takes and within its limits. False where nothing moves it."""
        node = self.node_of.get(obj_id)
        if node is None or node in self.roots or node not in self.paths:
            return False
        start, until = self.u, time.monotonic() + budget
        p0 = np.asarray(point, float) - self.centre
        goal = np.asarray(target, float) - self.centre
        across = np.atleast_2d(np.asarray(across, float))
        u, moved = self.u.copy(), False
        for _ in range(tries):
            if moved and time.monotonic() > until:
                break                   # the next move of the mouse goes on
            at, _own = self._placed(u)
            m = at[node]
            p = m[:3, :3] @ p0 + m[:3, 3]
            off = across @ (goal - p)
            if float(np.abs(off).max()) < 1e-4 * self.size:
                break
            go = self._of_node(self._twists(at), node)
            rows = across @ (go[3:] + _cross(go[:3].T, p).T)
            # only the ways that keep each circle shut and gears meshed
            self.u = u
            free = self.freedom().T
            if not free.shape[1]:
                break
            j = rows @ free
            damp = (0.05 * float(np.abs(j).max())) ** 2 + 1e-300
            by = free @ np.linalg.solve(j.T @ j + damp * np.eye(j.shape[1]),
                                        j.T @ off)
            far = float(np.abs(by).max())
            if far < 1e-9 * self.size:
                break
            by *= min(1.0, 0.1 * self.size / far)
            new, _stuck = self._within(np.clip(u + by, self.low, self.high),
                                       ())
            if new is None:
                break
            gain = float(np.abs(off).max())
            at, _own = self._placed(new)
            q = at[node][:3, :3] @ p0 + at[node][:3, 3]
            if float(np.abs(across @ (goal - q)).max()) >= gain * (1 - 1e-6):
                break                   # as near as it comes
            u, moved = new, True
        self.u = u if moved else start
        return moved

    def aim(self, obj_id, point, beam, target, goal, tries=80) -> tuple:
        """Bring `point` of an object, as it stood at the start, onto
        `target` with its direction `beam` along `goal`, as a robot holds
        its tool: the turn about the beam is left free, so the joints move
        as little as they can. (reached, how far off in mm, how far off in
        degrees); `u` stays where it got to."""
        node = self.node_of.get(obj_id)
        if node is None or node in self.roots or node not in self.paths:
            return False, math.inf, math.inf
        p0 = np.asarray(point, float) - self.centre
        b0 = np.asarray(beam, float) / np.linalg.norm(beam)
        goal_p = np.asarray(target, float) - self.centre
        goal_b = np.asarray(goal, float) / np.linalg.norm(goal)
        u = self.u.copy()

        def off_at(u):
            m = self._placed(u)[0][node]
            p, b = m[:3, :3] @ p0 + m[:3, 3], m[:3, :3] @ b0
            return p, b, np.concatenate([goal_p - p,
                                         self.size * (goal_b - b)])

        p, b, off = off_at(u)
        for _ in range(tries):
            if (np.linalg.norm(off[:3]) < 1e-3
                    and np.linalg.norm(off[3:]) < 1e-5 * self.size):
                break
            at, _own = self._placed(u)
            go = self._of_node(self._twists(at), node)
            turn, move = go[:3], go[3:] + _cross(go[:3].T, p).T
            # the beam swings as the turn crosses it
            rows = np.vstack([move, self.size * _cross(turn.T, b).T])
            self.u = u
            free = self.freedom().T
            if not free.shape[1]:
                break
            j = rows @ free
            damp = (0.01 * float(np.abs(j).max())) ** 2 + 1e-300
            by = free @ np.linalg.solve(j.T @ j + damp * np.eye(j.shape[1]),
                                        j.T @ off)
            far = float(np.abs(by).max())
            if far < 1e-12 * self.size:
                break
            by *= min(1.0, 0.2 * self.size / far)
            new, _stuck = self._within(np.clip(u + by, self.low, self.high),
                                       ())
            if new is None:
                break
            q, c, again = off_at(new)
            if np.linalg.norm(again) >= np.linalg.norm(off) * (1 - 1e-9):
                break                   # as near as it comes
            u, p, b, off = new, q, c, again
        self.u = u
        miss = float(np.linalg.norm(off[:3]))
        bent = math.degrees(math.acos(max(-1.0, min(1.0, float(b @ goal_b)))))
        return miss < 0.5 and bent < 1.0, miss, bent

    def part_path(self, u) -> dict:
        """object id -> 4x4 in the world for a state between."""
        at, _own = self._placed(u)
        to, back = _shift(self.centre), _shift(-self.centre)
        out = {}
        for node, m in at.items():
            if not np.allclose(m, np.eye(4), rtol=0, atol=1e-12):
                out.update(dict.fromkeys(self.nodes[node], to @ m @ back))
        return out

    def placed(self, obj_id) -> np.ndarray:
        """The 4x4 one object moves by from the start, without working out
        every other."""
        at, _own = self._placed(self.u)
        m = at.get(self.node_of.get(obj_id))
        if m is None:
            return np.eye(4)
        return _shift(self.centre) @ m @ _shift(-self.centre)

    def parts(self) -> dict:
        """object id -> 4x4 from where it stood at the start."""
        return self.part_path(self.u)
