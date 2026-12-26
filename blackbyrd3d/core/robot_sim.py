"""A robot running its tool along paths: where each joint stands at each
point, worked out from the robot's own joints, and what it cannot reach.

The robot is any chain of joints a tool centre point rides on (Tool in
commands/toolpath.py). Nothing here changes the drawing: a run is a list of
joint states to draw the parts at.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import toolpath
from .linkage import Linkage

LIFT = 20.0                 # mm the tool comes in and leaves along its axis
WELD_SPEED = 40.0           # mm a second along a path
TURN_SPEED = 90.0           # degrees a second, the fastest joint between
TRIES = 24                  # other starts tried where a point is not reached
FLIP = 30.0                 # degrees one joint may swing between two points


@dataclass
class Stop:
    """One point the tool is brought to."""
    u: np.ndarray               # the joints, as the linkage counts them
    at: np.ndarray              # where the tool centre point should be
    path: str                   # the id of the path it is on
    on_path: bool               # on the path, or coming in or leaving
    reached: bool
    t: float = 0.0              # seconds from the start of the run


@dataclass
class Run:
    link: Linkage
    stops: list = field(default_factory=list)
    flips: list = field(default_factory=list)   # (path id, point)

    @property
    def length(self) -> float:
        return self.stops[-1].t if self.stops else 0.0

    def missed(self) -> list:
        return [s for s in self.stops if s.on_path and not s.reached]

    def missed_spans(self) -> list:
        """(start, end, path id) for each run of points in a row on one
        path that are out of reach."""
        out, last = [], None
        for stop in self.stops:
            if stop.on_path and not stop.reached:
                if out and last is not None and last.path == stop.path \
                        and not (last.on_path and last.reached):
                    out[-1][1] = stop.t
                else:
                    out.append([stop.t, stop.t, stop.path])
            last = stop
        return [tuple(span) for span in out]

    def u_at(self, t: float) -> np.ndarray:
        """The joints `t` seconds into the run, eased between stops."""
        stops = self.stops
        if not stops:
            return self.link.u
        if t <= stops[0].t:
            return stops[0].u
        for a, b in zip(stops, stops[1:]):
            if t <= b.t:
                f = (t - a.t) / max(b.t - a.t, 1e-9)
                return a.u + f * (b.u - a.u)
        return stops[-1].u

    def parts_at(self, t: float) -> dict:
        return self.link.part_path(self.u_at(t))


def _reach(link, tcp_id, at, beam, target, goal, rng) -> bool:
    """Bring the tool there from where the joints stand; failing that, from
    other starts, keeping what lies nearest to where they stood."""
    was = link.u.copy()
    ok, _miss, _bent = link.aim(tcp_id, at, beam, target, goal)
    if ok:
        return True
    best, best_gap = None, math.inf
    low = np.maximum(link.low, -2 * math.pi * link.size)
    high = np.minimum(link.high, 2 * math.pi * link.size)
    for _ in range(TRIES):
        link.u = rng.uniform(low, high)
        ok, _miss, _bent = link.aim(tcp_id, at, beam, target, goal, tries=150)
        if ok:
            gap = float(np.abs(link.u - was).max())
            if gap < best_gap:
                best, best_gap = link.u.copy(), gap
    link.u = was if best is None else best
    if best is None:
        link.aim(tcp_id, at, beam, target, goal)
    return best is not None


def plan(scene, tcp, paths) -> Run:
    """The run of the tool `tcp` along `paths` in turn, each at its own
    tool angle: in along the tool's axis, along the path, out again."""
    link = Linkage(scene, [tcp.id])
    at, beam = toolpath.tcp_of(tcp)
    run = Run(link)
    start = link.u.copy()
    run.stops.append(Stop(start.copy(), at, "", False, True))
    rng = np.random.default_rng(7)
    for path in paths:
        lead, tilt = toolpath.angles(path)
        along = toolpath.ways(path.shape, toolpath.parts_at(scene, path))
        if not along:
            continue
        aims = [(p, toolpath.tool_axis(t, w, lead, tilt))
                for p, t, w in along]
        legs = ([(aims[0][0] + LIFT * aims[0][1], aims[0][1], False)]
                + [(p, a, True) for p, a in aims]
                + [(aims[-1][0] + LIFT * aims[-1][1], aims[-1][1], False)])
        last = None
        for target, axis, on in legs:
            ok = _reach(link, tcp.id, at, beam, target, -axis, rng)
            u = link.u.copy()
            if on and last is not None and ok:
                swing = max(abs(link.outward(k, d)) for k, d in
                            zip(link.links, u - last))
                if swing > FLIP:
                    run.flips.append((path.id, target))
            run.stops.append(Stop(u, np.asarray(target, float), path.id, on,
                                  ok))
            last = u if on else last
    link.u = start
    _time(run)
    return run


def _time(run):
    t = 0.0
    for a, b in zip(run.stops, run.stops[1:]):
        if b.on_path and a.path == b.path:
            t += max(float(np.linalg.norm(b.at - a.at)) / WELD_SPEED, 0.02)
        else:
            turn = max((abs(run.link.outward(k, d)) for k, d in
                        zip(run.link.links, b.u - a.u)), default=0.0)
            t += max(turn / TURN_SPEED, 0.3)
        b.t = t


def sections(run) -> list:
    """The run in spans, (start, end, path id), the id empty for the
    moves between paths and in and out of them."""
    spans = []
    for a, b in zip(run.stops, run.stops[1:]):
        on = b.path if (a.on_path and b.on_path and a.path == b.path) else ""
        if spans and spans[-1][2] == on:
            spans[-1][1] = b.t
        else:
            spans.append([a.t, b.t, on])
    return [tuple(s) for s in spans]


SCAN_STEP = 0.1             # seconds between two looks for clashes


class Scan:
    """Looks along a whole run for parts that run into each other, one
    moment a call, so it can go on between frames."""

    def __init__(self, scene, run, step: float = SCAN_STEP):
        self.scene, self.run = scene, run
        count = max(1, math.ceil(run.length / step))
        self.times = [run.length * i / count for i in range(count + 1)]
        self.found: list = []
        self.start = {o.id: o.shape for o in scene.all() if o.kind == "solid"}
        self.memo: dict = {}

    @property
    def done(self) -> bool:
        return len(self.found) == len(self.times)

    @property
    def upto(self) -> float:
        """How far into the run it has looked."""
        return self.times[len(self.found) - 1] if self.found else 0.0

    def step(self):
        if self.done:
            return
        from . import joints
        t = self.times[len(self.found)]
        parts = joints.squared(self.run.parts_at(t))
        self.found.append(joints.clashes(self.scene, parts, self.start,
                                         self.memo))

    def all(self):
        while not self.done:
            self.step()
        return self

    def at(self, t: float):
        """The clashes at the look nearest `t`, None if not looked yet."""
        count = len(self.times) - 1
        i = round(min(max(t / max(self.run.length, 1e-9), 0.0), 1.0) * count)
        return self.found[i] if i < len(self.found) else None

    def spans(self, bridge: int = 2) -> list:
        """(start, end, ids) for each stretch where parts run into each
        other, whichever they are, gaps of up to `bridge` looks closed."""
        out, free = [], 0
        for t, ids in zip(self.times, self.found):
            if not ids:
                free += 1
                continue
            if out and free <= bridge:
                out[-1][1] = t
                out[-1][2] = out[-1][2] | ids
            else:
                out.append([t, t, frozenset(ids)])
            free = 0
        return [tuple(span) for span in out]

    def seen(self) -> set:
        return set().union(*self.found) if self.found else set()
