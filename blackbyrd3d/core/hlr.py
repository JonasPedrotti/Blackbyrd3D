"""Hidden line removal via OCCT HLRBRep.

Projects 3D shapes along a view direction, separating visible edges,
silhouettes (outlines), and hidden edges. Results are 2D curves lying in
the projection plane (z=0 of the projector frame).
"""

from __future__ import annotations

import numpy as np

from . import geometry, occ
from .occ import gp_Ax2, gp_Dir, gp_Pnt


def _projector(origin, view_dir, x_dir):
    from OCP.HLRAlgo import HLRAlgo_Projector
    ax2 = gp_Ax2(gp_Pnt(*[float(c) for c in origin]),
                 gp_Dir(*[float(c) for c in view_dir]),
                 gp_Dir(*[float(c) for c in x_dir]))
    return HLRAlgo_Projector(ax2)


def _projected_edges(compound) -> list:
    """HLR output that selection, measurement, and editing can safely read."""
    if compound is None or compound.IsNull():
        return []
    occ.ensure_curves3d(compound)
    return geometry.edges_of(compound)


def hlr_project(shapes: list, origin, view_dir, x_dir,
                include_hidden: bool = True) -> dict:
    """Run HLR. Returns {'visible': [edges], 'outline': [...], 'hidden': [...]}

    view_dir points from the scene towards the viewer. Output edges lie in
    the projector's XY plane: x along x_dir, y along (view_dir x x_dir).
    """
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape

    algo = HLRBRep_Algo()
    for s in shapes:
        algo.Add(s)
    algo.Projector(_projector(origin, view_dir, x_dir))
    algo.Update()
    algo.Hide()
    conv = HLRBRep_HLRToShape(algo)

    out = {
        "visible": (_projected_edges(conv.VCompound())
                    + _projected_edges(conv.Rg1LineVCompound())),
        "outline": _projected_edges(conv.OutLineVCompound()),
        "hidden": [],
    }
    if include_hidden:
        out["hidden"] = (_projected_edges(conv.HCompound())
                         + _projected_edges(conv.OutLineHCompound())
                         + _projected_edges(conv.Rg1LineHCompound()))
    return out


def edges_to_polylines(edges: list, deflection: float = 0.1) -> list:
    """Tessellate HLR result edges into (N,3) float arrays."""
    from .tessellate import _edge_polyline
    out = []
    for e in edges:
        pts = _edge_polyline(e, deflection)
        if pts is not None and len(pts) >= 2:
            out.append(pts)
    return out


def polylines_2d(polylines: list) -> list:
    """Drop the (≈0) z of projector-frame polylines -> (N,2) arrays."""
    return [p[:, :2].astype(np.float32) for p in polylines]


# ------------------------------------------------------- crash-safe wrapper
#
# OCCT's HLR can segfault on degenerate input (e.g. re-projecting a 2D
# drawing edge-on). A worker process isolates those crashes: the app loses
# one HLR result instead of the session.

import json as _json
import os as _os
import shutil as _shutil
import subprocess as _subprocess
import sys as _sys
import tempfile as _tempfile
import threading as _threading
import contextlib as _contextlib
import time as _time

_waiting = _threading.local()


@_contextlib.contextmanager
def while_waiting(tick):
    """Call `tick()` every few hundredths of a second while this thread
    waits on the worker, so a progress card keeps answering. An exception
    from `tick` stops the pass and drops the worker mid-answer."""
    before = getattr(_waiting, "tick", None)
    _waiting.tick = tick
    try:
        yield
    finally:
        _waiting.tick = before

from ..utils import spawn as _spawn


def project_by_shape(shapes: list, origin, view_dir, x_dir,
                     include_hidden: bool = True, in_3d: bool = False) -> dict:
    """One HLR pass over every shape, visible edges kept per input shape.

    Everything goes into a single pass so hidden-line removal is correct
    across all of it, then the visible edges come back out *per input shape*
    via the HLRToShape per-shape overloads — that is what lets each object
    keep its own linetype while still being hidden by objects in front of it.

    `in_3d` leaves the edges where they stand in the model instead of
    flattening them, for what else has to be measured against their depth.
    """
    from OCP.HLRBRep import (HLRBRep_Algo, HLRBRep_HLRToShape,
                             HLRBRep_TypeOfResultingEdge as _Type)

    def edges_for(method, arg):
        try:
            c = method(arg)
        except Exception:                                     # noqa: BLE001
            return []
        return _projected_edges(c)

    algo = HLRBRep_Algo()
    for s in shapes:
        algo.Add(s)
    algo.Projector(_projector(origin, view_dir, x_dir))
    algo.Update()
    algo.Hide()
    conv = HLRBRep_HLRToShape(algo)
    if in_3d:
        types = (_Type.HLRBRep_Sharp, _Type.HLRBRep_OutLine,
                 _Type.HLRBRep_Rg1Line)
        by_shape = [[e for t in types for e in edges_for(
            lambda s, t=t: conv.CompoundOfEdges(s, t, True, True), s)]
            for s in shapes]
        hidden = [e for t in types for e in edges_for(
            lambda t: conv.CompoundOfEdges(t, False, True), t)] \
            if include_hidden else []
        return {"visible": [e for grp in by_shape for e in grp],
                "outline": [], "hidden": hidden, "visible_by_shape": by_shape}

    by_shape = [edges_for(conv.VCompound, s)
                + edges_for(conv.OutLineVCompound, s)
                + edges_for(conv.Rg1LineVCompound, s)
                for s in shapes]
    hidden = []
    if include_hidden:
        hidden = (edges_for(lambda _: conv.HCompound(), None)
                  + edges_for(lambda _: conv.OutLineHCompound(), None)
                  + edges_for(lambda _: conv.Rg1LineHCompound(), None))
    return {"visible": [e for grp in by_shape for e in grp],
            "outline": [], "hidden": hidden, "visible_by_shape": by_shape}


class _HlrWorker:
    def __init__(self):
        self.proc = None
        self.busy = False

    def _ensure(self) -> bool:
        """Start the worker if it isn't running. False if it cannot be started.

        The command comes from `spawn` rather than from sys.executable: in an
        installed build sys.executable is the application, and asking it to run
        `-m blackbyrd3d.core.hlr` opened another copy of the app instead — one
        per hidden-line pass, so one per click.
        """
        if self.proc is not None and self.proc.poll() is None:
            return True
        cmd = _spawn.hlr_worker_command()
        if cmd is None:
            return False
        env = dict(_os.environ)
        env["BYRD3D_NO_RPC"] = "1"    # a helper does not answer for the app
        self.proc = _subprocess.Popen(
            cmd, stdin=_subprocess.PIPE, stdout=_subprocess.PIPE,
            stderr=_subprocess.DEVNULL, env=env, text=True,
            encoding="utf-8")   # pin the pipe protocol, not the OS locale
        return True

    def _answer(self, timeout: float) -> str:
        """The worker's reply, or "" if it stopped talking.

        A segfaulted worker leaves a pipe that never closes and never speaks;
        reading it straight left the GUI frozen with nothing to wake it.
        """
        got = []

        def read():
            try:
                got.append(self.proc.stdout.readline())
            except (OSError, ValueError):     # the pipe went with the worker
                got.append("")

        reader = _threading.Thread(target=read, daemon=True)
        reader.start()
        tick = getattr(_waiting, "tick", None)
        if tick is None:
            reader.join(timeout)
        else:
            # at least once, however quick the answer: a Cancel already
            # pressed is heard before the next detail starts
            end = _time.monotonic() + timeout
            while True:
                reader.join(0.03)
                tick()
                if not reader.is_alive() or _time.monotonic() >= end:
                    break
        return got[0] if got else ""

    def _drop(self):
        try:
            self.proc.kill()
        except Exception:                                     # noqa: BLE001
            pass
        self.proc = None

    def project(self, shapes: list, origin, view_dir, x_dir,
                include_hidden: bool = True, timeout: float = 120.0,
                in_3d: bool = False) -> dict:
        """Like hlr_project, but crash-isolated. Empty result on failure.

        Returns `visible_by_shape`: one visible-edge list per input shape, in
        order — computed from a single HLR pass so occlusion is correct across
        all shapes. `visible` is their flattened union (backward compatible)."""
        empty = {"visible": [], "outline": [], "hidden": [],
                 "visible_by_shape": []}
        if not shapes:
            return empty
        from . import geometry
        if self.busy or not self._ensure():
            # Nothing to spawn but the app itself. Losing crash isolation is
            # bad; opening a copy of the app per pass is worse. Busy: a
            # repaint while a print waits on the worker asked again.
            try:
                return project_by_shape(shapes, origin, view_dir, x_dir,
                                        include_hidden, in_3d)
            except Exception:                                 # noqa: BLE001
                return empty
        tmp = _tempfile.mkdtemp(prefix="serp_hlr_")
        in_path = _os.path.join(tmp, "in.brep")
        vis_prefix = _os.path.join(tmp, "vis_")     # per-shape: vis_0.brep …
        h_path = _os.path.join(tmp, "hid.brep")
        try:
            occ.brep_write(geometry.make_compound(shapes), in_path)
            req = _json.dumps({
                "in": in_path, "vis": vis_prefix, "hid": h_path,
                "origin": list(map(float, origin)),
                "view_dir": list(map(float, view_dir)),
                "x_dir": list(map(float, x_dir)),
                "include_hidden": include_hidden,
                "in_3d": in_3d,
            })
            self.busy = True
            try:
                self.proc.stdin.write(req + "\n")
                self.proc.stdin.flush()
                line = self._answer(timeout)
            except (BrokenPipeError, OSError):
                line = ""
            except BaseException:
                # stopped from tick(): its answer must not reach the next ask
                self._drop()
                raise
            finally:
                self.busy = False
            parts = line.strip().split()
            if not parts or parts[0] != "ok":
                # crashed, errored, or went quiet: start a fresh one next time
                self._drop()
                return empty
            n = int(parts[1]) if len(parts) > 1 else 0
            by_shape = []
            for i in range(n):
                p = f"{vis_prefix}{i}.brep"
                by_shape.append(geometry.edges_of(occ.brep_read(p))
                                if _os.path.exists(p) else [])
            hidden = (geometry.edges_of(occ.brep_read(h_path))
                      if include_hidden and _os.path.exists(h_path) else [])
            return {"visible": [e for grp in by_shape for e in grp],
                    "outline": [], "hidden": hidden,
                    "visible_by_shape": by_shape}
        finally:
            _shutil.rmtree(tmp, ignore_errors=True)


_worker = _HlrWorker()


def hlr_project_safe(shapes: list, origin, view_dir, x_dir,
                     include_hidden: bool = True, in_3d: bool = False) -> dict:
    # A hatch is drawn as its fill, not round its edge, on a sheet as on
    # screen (#92): its lines go in, its boundary does not.
    from .hatch import HatchShape
    shapes = [s.drawn() if isinstance(s, HatchShape) else s for s in shapes]
    return _worker.project(shapes, origin, view_dir, x_dir, include_hidden,
                           in_3d=in_3d)


def _worker_streams():
    """The pipes the parent handed us, whatever the app thinks of them.

    An installed build is windowed and has no console, so PyInstaller leaves
    sys.stdin and sys.stdout as None. Fds 0 and 1 are real pipes all the same —
    the parent opened them — so the worker uses them directly. `closefd=False`
    because they are not ours to close.
    """
    # Not a context manager: these live as long as the worker does.
    stdin = (_sys.stdin if _sys.stdin is not None
             else open(0, closefd=False,               # noqa: SIM115
                       encoding="utf-8"))
    stdout = (_sys.stdout if _sys.stdout is not None
              else open(1, "w", closefd=False,         # noqa: SIM115
                        encoding="utf-8"))
    return stdin, stdout


def _worker_main():
    """Entry point of the isolated HLR worker process.

    A request per line of stdin, an answer per line of stdout; shapes travel
    as .brep files because they do not fit down a pipe."""
    from . import geometry
    from OCP.TopoDS import TopoDS_Iterator

    stdin, stdout = _worker_streams()
    for raw in stdin:
        try:
            req = _json.loads(raw)
            comp = occ.brep_read(req["in"])
            inputs = []
            it = TopoDS_Iterator(comp)
            while it.More():
                inputs.append(it.Value())
                it.Next()

            out = project_by_shape(inputs, req["origin"], req["view_dir"],
                                   req["x_dir"], req["include_hidden"],
                                   req.get("in_3d", False))
            for i, vis in enumerate(out["visible_by_shape"]):
                if vis:
                    occ.brep_write(geometry.make_compound(vis),
                                   f"{req['vis']}{i}.brep")
            if out["hidden"]:
                occ.brep_write(geometry.make_compound(out["hidden"]),
                               req["hid"])
            stdout.write(f"ok {len(inputs)}\n")
        except Exception as exc:                              # noqa: BLE001
            stdout.write(f"err {type(exc).__name__}\n")
        stdout.flush()


def dash_segments(polyline: np.ndarray, dash: float = 2.0,
                  gap: float = 1.2) -> np.ndarray:
    """Split a polyline into dash segment pairs (K,2,C) for hidden lines.

    Works in absolute arc length with integer dash indices, so it cannot
    loop regardless of floating-point round-off.
    """
    return dash_polylines([polyline], dash, gap)


def dash_polylines(polylines, dash: float = 2.0,
                   gap: float = 1.2) -> np.ndarray:
    """`dash_segments` for many polylines at once, as one (K,2,C) array;
    each polyline starts its pattern afresh."""
    width = np.asarray(polylines[0]).shape[-1] if len(polylines) else 3
    none = np.zeros((0, 2, width), np.float32)
    polys = [np.asarray(p, float) for p in polylines if len(p) >= 2]
    if not polys:
        return none
    a = np.concatenate([p[:-1] for p in polys])
    b = np.concatenate([p[1:] for p in polys])
    length = np.linalg.norm(b - a, axis=1)
    owner = np.repeat(np.arange(len(polys)), [len(p) - 1 for p in polys])
    keep = length >= 1e-12
    a, b, length, owner = a[keep], b[keep], length[keep], owner[keep]
    if not len(a):
        return none
    # arc length at each segment's start, counted along its own polyline
    end = np.cumsum(length)
    starts = np.r_[True, owner[1:] != owner[:-1]]
    base = np.maximum.accumulate(np.where(starts, end - length, 0.0))
    s0 = end - length - base
    s1 = s0 + length
    period = dash + gap
    first = np.floor(s0 / period).astype(np.int64)
    count = np.floor(s1 / period).astype(np.int64) - first + 1
    seg = np.repeat(np.arange(len(a)), count)
    k = first[seg] + np.arange(len(seg)) - np.repeat(np.cumsum(count) - count,
                                                    count)
    cs = np.maximum(k * period, s0[seg])
    ce = np.minimum(k * period + dash, s1[seg])
    on = ce - cs > 1e-9
    seg, cs, ce = seg[on], cs[on], ce[on]
    if not len(seg):
        return none
    direction = (b - a) / length[:, None]
    head = a[seg] + direction[seg] * (cs - s0[seg])[:, None]
    tail = a[seg] + direction[seg] * (ce - s0[seg])[:, None]
    return np.stack([head, tail], axis=1).astype(np.float32)


if __name__ == "__main__":
    _worker_main()
