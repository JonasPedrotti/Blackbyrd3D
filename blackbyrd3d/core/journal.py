"""The session journal: what was actually done, written down as it happens.

The command history is an echo for people; this is a recipe for machines.
Every value a command receives — the click already resolved through snaps,
the typed number already parsed, the objects a selection answered with —
is appended to a JSONL file together with the plane and aim it was
resolved against, so that core.replay can re-execute the session headless
and land on the same geometry.

Edits that happen outside any command (a gumball drag, a control point
nudged) are caught by watching the scene while the processor is idle.
Not every idle change is an edit, though: a deferred shape converting on
first read swaps geometry without anyone touching it. The discriminator
is the undo checkpoint — every real edit route checkpoints first, so a
change that arrives without one is bookkeeping and only refreshes the
shadow. A change that arrives with one is written as a delta of exact
BREPs, one delta per checkpoint, so undo peels the same layers on replay
that it peeled live.
"""

from __future__ import annotations

import base64
import functools
import json
import os
import sys
import time

from . import geometry

JOURNAL_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME",
                   os.path.expanduser("~/.local/share")),
    "blackbyrd3d", "journals")

# A session anybody modelled in is never deleted. Only the litter goes:
# a journal that recorded no work at all, left behind by a crash that
# never reached close(). Anything younger than this may still belong to
# a window that is open right now and has yet to do its first thing.
STUB_GRACE = 86400.0

# a journal bigger than this plainly holds more than a stub, and is
# never opened to find out; the scan only ever spares files
_STUB_MAX_BYTES = 4096

# the events that mean somebody built something: a command they ran, an
# edit they made by hand outside any command, or a file they brought in
_WORK = ("cmd", "edit", "import")


def _safe(fn):
    """Losing the recording is a smaller thing than losing the work.

    Everything a journal does runs inside somebody's command or
    somebody's drag, and `flush` is the first thing a command does. A
    throw from here therefore came out of `begin_command` before the
    command had done anything, and the dirty flag survived it, so one
    shape the recorder could not write stopped every command in the
    session from running: delete, hide and move all quietly doing
    nothing, on the whole drawing and not just the shape at fault.

    So a journal that fails stops journalling and says so. It never
    stops the app.
    """
    @functools.wraps(fn)
    def guarded(self, *args, **kwargs):
        if self.broken:
            return None
        try:
            return fn(self, *args, **kwargs)
        except Exception as exc:                           # noqa: BLE001
            self._give_up(exc)
            return None
    return guarded


def _has_work(path: str) -> bool:
    """Did anybody build anything in this session?

    A half-written last line is normal after a crash, and is skipped
    rather than believed; every line before it still counts.
    """
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    if json.loads(line).get("ev") in _WORK:
                        return True
                except ValueError:
                    continue
    except OSError:
        return True                 # unreadable is not the same as empty
    return False


# How closely a fingerprint integrates a volume. The exact measure took
# three seconds on one filleted chair part, after every open, save and
# close; this one takes a fraction of that and lands within a few parts
# in a million, far inside what replay allows.
_FINGERPRINT_EPS = 1e-3


def fingerprint_size(shape, kind: str) -> float:
    """What a fingerprint records as an object's size. Journal and replay
    both measure through here, so they agree however rough it is."""
    if kind == "curve":
        return geometry.curve_length(shape)
    if kind != "solid":
        return 0.0
    from OCP.TopoDS import TopoDS_Shape
    if not isinstance(shape, TopoDS_Shape):
        return geometry.volume(shape)
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, _FINGERPRINT_EPS)
    return props.Mass()


def _shared_key(obj):
    """What an object's size depends on when it places a block's shared
    geometry, else None."""
    from . import blocks
    if obj.block_member is None or not blocks.shareable(obj.shape):
        return None
    trsf = obj.shape.Location().Transformation()
    if not blocks.keeps_sharing(trsf):
        return None
    return (blocks._identity(obj.shape), obj.kind)


def file_stamp(path: str) -> dict:
    """Size and time of a file, to tell later whether it is still the
    file a line of the journal speaks of."""
    try:
        st = os.stat(path)
    except OSError:
        return {}
    return {"size": st.st_size, "mtime": st.st_mtime}


def _b64(shape) -> str:
    return base64.b64encode(geometry.shape_to_bytes(shape)).decode("ascii")


def _shifted_by(obj, old) -> list | None:
    """The twelve numbers of the move `obj` was last given (Scene.move),
    when that move took it from `old` to the shape it has now; else
    None."""
    came = obj.__dict__.get("_came")
    if came is None or came[0] is not obj._shape or came[1] != id(old):
        return None
    return list(came[2])


def _moved_by(old, new) -> list | None:
    """The 3x4 matrix `new` is `old` moved by, as twelve numbers, when it
    is the same geometry under another location; else None.

    What a turn or a move of a curve makes now: written out whole, a
    floor plan of sixteen thousand curves took a second to record."""
    came = getattr(new, "moved_from", None)
    if came is not None:
        # text and hatches say what they were made from (geometry.made_from)
        return list(came[1]) if came[0]() is old else None
    from . import blocks
    if (not blocks.shareable(old) or not blocks.shareable(new)
            or not new.IsPartner(old)
            or new.Orientation() != old.Orientation()):
        return None
    trsf = new.Location().Multiplied(old.Location().Inverted())         .Transformation()
    return [trsf.Value(r, c) for r in (1, 2, 3) for c in (1, 2, 3, 4)]


def _cp_dict(cp) -> dict:
    return {"o": [round(float(v), 9) for v in cp.origin],
            "n": [round(float(v), 9) for v in cp.normal],
            "x": [round(float(v), 9) for v in cp.xdir]}


class SessionJournal:
    VERSION = 1

    def __init__(self, path: str):
        self.path = path
        self.broken = False          # gave up recording; the app carries on
        self.failure: Exception | None = None
        self._f = open(path, "a", buffering=1,     # line-buffered: crash-safe
                       encoding="utf-8")
        self.scene = None
        self.history = None
        self.processor = None
        self._shadow: dict = {}
        self._note_shadow: dict = {}
        self._dirty = False
        self._flushing = False
        self._paused = 0                 # see pause
        self._in_command = False
        self._recorded = False       # has anybody built anything yet?
        self._cmd_ids_at_start: set = set()
        self._cmd_layouts_at_start: set = set()
        self._pending_ckpts: list[str] = []
        self._last_cp = None
        self._sizes: dict = {}       # id -> (shape, kind, size), see write_fingerprint
        self._from_file: dict = {}   # id -> shape as a file gave it
        from .. import __version__
        self._write({"ev": "session", "ver": self.VERSION,
                     "app": __version__})

    @classmethod
    def maybe(cls, directory: str):
        """A journal in `directory`, or None if journalling is off.

        Sweeps abandoned stubs on the way in. It used to keep only the
        newest forty and drop the rest, which is how a cache behaves,
        not how a recipe does: a run of short sessions could evict a
        week of real modelling. Nothing with work in it is ever removed
        to make room, at any age or any count.
        """
        if os.environ.get("BYRD3D_NO_JOURNAL"):
            return None
        os.makedirs(directory, exist_ok=True)
        cls._sweep_stubs(directory)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return cls(os.path.join(directory, f"{stamp}-{os.getpid()}.jsonl"))

    @staticmethod
    def _sweep_stubs(directory: str):
        cutoff = time.time() - STUB_GRACE
        for name in os.listdir(directory):
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(directory, name)
            try:
                st = os.stat(path)
                if st.st_mtime > cutoff or st.st_size > _STUB_MAX_BYTES:
                    continue
                if _has_work(path):
                    continue
                os.unlink(path)
            except OSError:
                pass

    def attach(self, processor, scene, history):
        self.processor = processor
        self.scene = scene
        self.history = history
        processor.journal = self
        scene.add_listener(self._on_scene, ("objects", "layouts"))
        history.on_checkpoint = self._on_checkpoint
        history.on_discard = self._on_discard
        self._refresh_shadow()

    # -- what the processor reports --

    @_safe
    def begin_command(self, name: str, ctx):
        """A command is starting: flush idle edits, note the ground truth."""
        self.flush()
        # a marker that never found its edit is not coming back: the UI
        # cannot start a command while a drag is still in flight
        self._pending_ckpts.clear()
        self._in_command = True
        self._cmd_ids_at_start = set(self.scene.objects)
        self._cmd_layouts_at_start = {lay.id for lay in self.scene.layouts}
        e = {"ev": "cmd", "name": name,
             "space": getattr(ctx.viewport, "space", "model"),
             "sel": [o.id for o in ctx.selection.objects()],
             "sub": [list(s) for s in getattr(ctx.selection,
                                              "subobjects", [])]}
        cp = self._current_cp(ctx)
        if cp is not None:
            e["cp"] = cp
            self._last_cp = cp
        self._write(e)

    @_safe
    def value(self, value, ctx):
        """One resolved answer, with the plane and aim it resolved under."""
        e: dict = {"ev": "val", "v": self._encode(value)}
        if isinstance(value, list):
            # a selection answer carries the sub-objects held alongside it
            # (a control point clicked mid-request never passed through the
            # request, so the ids alone would replay to a different scene)
            sub = [list(s) for s in getattr(ctx.selection, "subobjects", [])]
            if sub:
                e["sub"] = sub
        cp = self._current_cp(ctx)
        if cp is not None and cp != self._last_cp:
            e["cp"] = cp
            self._last_cp = cp
        aim = self._current_aim(ctx)
        if aim is not None:
            e["aim"] = aim
        self._write(e)

    @_safe
    def option(self, name: str, value: str):
        self._write({"ev": "opt", "name": name, "value": value})

    @_safe
    def cancelled(self):
        self._write({"ev": "cancel"})

    @_safe
    def finish(self, success: bool):
        made = [oid for oid in self.scene._order
                if oid not in self._cmd_ids_at_start]
        layouts = [lay.id for lay in self.scene.layouts
                   if lay.id not in self._cmd_layouts_at_start]
        self._write({"ev": "fin", "ok": bool(success), "made": made,
                     "layouts": layouts})
        self._in_command = False
        self._refresh_shadow()
        self._dirty = False

    # -- what the scene and history report --

    @_safe
    def _on_scene(self):
        if not self._in_command and not self._flushing:
            self._dirty = True

    @_safe
    def _on_checkpoint(self, label: str):
        if self._in_command:
            return                       # the command's own; fin covers it
        self.flush()                     # what came before belongs before
        self._pending_ckpts.append(label)

    @_safe
    def _on_discard(self):
        if self._in_command:
            return
        if self._pending_ckpts:
            self._pending_ckpts.pop()    # a drag that went back to zero

    @_safe
    def note_load(self, path: str):
        """A file was opened outside any command (menu, welcome screen).

        Recorded as one named event instead of a BREP dump of everything
        the file held; replay re-imports the file itself.
        """
        if self._pending_ckpts:
            self._pending_ckpts.pop()    # the open's own checkpoint
        made = [oid for oid in self.scene._order if oid not in self._shadow]
        self._from_file = {}
        self._remember_from_file(made)
        self._write({"ev": "load", "path": path, "made": made,
                     **file_stamp(path)})
        self._refresh_shadow()
        self._dirty = False

    @_safe
    def note_import(self, path: str):
        """A file was imported outside any command (menu, drop).

        One named event, as an open is: replay imports the file again.
        Written out as a delta, every object in it went into the journal
        as an exact BREP, one temporary file apiece, and a drawing of
        twenty thousand lines held the window up for minutes.
        """
        if self._pending_ckpts:
            self._pending_ckpts.pop()    # the import's own checkpoint
        made = [oid for oid in self.scene._order if oid not in self._shadow]
        self._remember_from_file(made)
        self._write({"ev": "import", "path": path, "made": made,
                     **file_stamp(path)})
        self._refresh_shadow()
        self._dirty = False

    def _remember_from_file(self, ids):
        """What a replay reads from the same file again, so a fingerprint
        need not measure it: an exact box of every object in a big drawing
        held the window up for ten seconds after it opened."""
        for oid in ids:
            obj = self.scene.objects.get(oid)
            if obj is not None and obj.shape_ready:
                self._from_file[oid] = obj.shape

    @_safe
    def note_document(self, path: str):
        """The scene is now exactly what `path` holds: it was saved or
        opened. Recovery starts from here while the file is unchanged."""
        self.flush()
        self._write({"ev": "doc", "path": path, **file_stamp(path)})

    @_safe
    def note_autosave(self, path: str):
        """The autosave at `path` holds the scene as of this line."""
        self.flush()
        self._write({"ev": "autosaved", "path": path, **file_stamp(path)})

    def pause(self):
        """A context in which nothing is flushed: a file being read in.

        Reading pumps the event loop to keep its progress bar moving, and
        the quiet-period timer would otherwise catch the drawing half in
        and write what it had so far as edits. `note_import` or
        `note_load` says what came in once it has.
        """
        from contextlib import contextmanager

        @contextmanager
        def paused():
            self._paused += 1
            try:
                yield
            finally:
                self._paused -= 1

        return paused()

    @_safe
    def flush(self):
        """Write the settled idle delta, if there is one.

        Called when a command starts, when a new checkpoint arrives, on a
        UI quiet-period timer, and on close — never per mouse move, so a
        drag lands as one delta, not four hundred. Never while `pause`d.
        """
        if self._flushing or not self._dirty or self._paused:
            return
        self._flushing = True
        try:
            made, chg, moved, gone = self._delta()
            notes = [[lid, values] for lid, values in self._note_state().items()
                     if values != self._note_shadow.get(lid, [])]
            if not (made or chg or moved or gone or notes):
                # conversions only. The markers stay: a drag that has
                # not moved yet still owns its checkpoint.
                self._refresh_shadow()
                self._dirty = False
                return
            for label in self._pending_ckpts:
                self._write({"ev": "ckpt", "label": label})
            self._pending_ckpts.clear()
            event = {"ev": "edit", "made": made, "chg": chg, "gone": gone,
                     "notes": notes}
            if moved:
                event["mv"] = moved
            self._write(event)
            self._refresh_shadow()
            self._dirty = False
        finally:
            self._flushing = False

    @_safe
    def write_fingerprint(self):
        """A checkable summary of the scene, for replay verification."""
        self.flush()
        objs = []
        sizes = {}
        # a block placed many times is measured once: turning and moving
        # leave a volume and a length as they were
        by_geometry = {}
        for o in self.scene.all():
            if not o.shape_ready:
                # Measuring it would convert it: on a file whose hidden
                # layers hold hundreds of hatches that was minutes of
                # work after every open, and what deferring exists to avoid.
                objs.append({"id": o.id, "kind": o.kind, "deferred": True})
                continue
            if self._from_file.get(o.id) is o.shape:
                objs.append({"id": o.id, "kind": o.kind, "file": True})
                continue
            known = self._sizes.get(o.id)
            if known is not None and known[0] is o.shape and known[1] == o.kind:
                size = known[2]
            else:
                shared = _shared_key(o)
                size = by_geometry.get(shared) if shared else None
                if size is None:
                    try:
                        size = fingerprint_size(o.shape, o.kind)
                    except Exception:                      # noqa: BLE001
                        size = 0.0
                    if shared:
                        by_geometry[shared] = size
            sizes[o.id] = (o.shape, o.kind, size)
            try:
                mn, mx = o.bbox()
            except Exception:                              # noqa: BLE001
                mn = mx = (0.0, 0.0, 0.0)
            objs.append({"id": o.id, "kind": o.kind,
                         "size": round(float(size), 6),
                         "bb": [round(float(v), 6) for v in (*mn, *mx)]})
        self._sizes = sizes
        self._write({"ev": "fp", "objects": objs})

    @_safe
    def close(self):
        """Close the file, and take it away if it recorded nothing.

        Opening the app, looking at it and closing it again should not
        leave anything behind for the next launch to sweep up.
        """
        if self._f.closed:
            return
        self.flush()                 # a settled drag still counts as work
        self._shutdown()

    def _give_up(self, exc: Exception):
        """Stop recording, keep what was recorded, say so once.

        The rest of the session is not journalled: a recording with a
        hole in it would replay into the wrong model, and quietly
        wrong is the one thing this file may never be. The marker goes
        in so `replay --check` can name the moment it stopped.
        """
        self.broken = True
        self.failure = exc
        try:
            if not self._f.closed:
                self._write({"ev": "broken", "why": f"{type(exc).__name__}: "
                                                    f"{exc}"})
            self._shutdown()
        except Exception:                                  # noqa: BLE001
            pass
        print(f"blackbyrd3d: journalling stopped, {type(exc).__name__}: "
              f"{exc}", file=sys.stderr)

    def _shutdown(self):
        if self._f.closed:
            return
        self._f.close()
        if not self._recorded:
            try:
                os.unlink(self.path)
            except OSError:
                pass

    # -- internals --

    def _delta(self):
        """What changed since the shadow, conversions filtered out.

        The shadow holds the very _shape object each id had, so it knows
        exactly which changes are a DeferredShape realising — geometry
        swapped by bookkeeping, not by anybody's hand — and those are
        never edits. It used to be inferred from the undo checkpoint,
        and a drag held still past the flush timer had already spent
        its checkpoint, so the movement after the pause was swallowed
        and the replay put the object wherever the timer had caught it.
        """
        from .deferred import DeferredShape
        made, chg, moved, gone = [], [], [], []
        realised = False
        source = None
        for oid in self.scene._order:
            obj = self.scene.objects[oid]
            if oid not in self._shadow:
                # an object that is itself still a promise was put there
                # by a load, not a hand; note_load covers those
                if not isinstance(obj._shape, DeferredShape):
                    if source is None:
                        source = self._sources()
                    made.append([oid, obj.name,
                                 source(obj) or _b64(obj.shape)])
            elif obj._shape is not self._shadow[oid]:
                if isinstance(self._shadow[oid], DeferredShape):
                    realised = True
                else:
                    by = _shifted_by(obj, self._shadow[oid])
                    if by is None:
                        by = _moved_by(self._shadow[oid], obj._shape)
                    if by is not None:
                        moved.append([oid, by])
                    else:
                        chg.append([oid, _b64(obj.shape)])
        for oid in self._shadow:
            if oid not in self.scene.objects:
                if isinstance(self._shadow[oid], DeferredShape):
                    realised = True     # converted to nothing, removed
                else:
                    gone.append(oid)
        if realised and not self._pending_ckpts:
            # realise can add siblings (one shape converting to two);
            # with no drag in flight, whatever appeared came from it
            made = []
        return made, chg, moved, gone

    def _sources(self):
        """A function from a new object to [the id of the object
        it copies, the twelve numbers it was moved by], None when it copies
        nothing here. Written out whole, the copy of a floor plan of
        sixteen thousand curves took over a second to record."""
        from . import blocks
        from .deferred import DeferredShape
        shared, own = {}, {}
        for oid, shape in self._shadow.items():
            if isinstance(shape, DeferredShape):
                continue
            own[id(shape)] = oid

        def source(obj):
            shape = obj._shape
            came = obj.__dict__.get("_came")
            if came is not None and came[0] is shape and came[1] in own:
                return [own[came[1]], came[2]]
            made_from = getattr(shape, "moved_from", None)
            if made_from is not None:
                oid = own.get(id(made_from[0]()))
            elif blocks.shareable(shape):
                # copied, then moved again before this was written
                if not shared:
                    shared.update((blocks._identity(s), i) for i, s
                                  in self._shadow.items()
                                  if blocks.shareable(s))
                oid = shared.get(blocks._identity(shape))
            else:
                oid = None
            by = None if oid is None else _moved_by(self._shadow[oid], shape)
            return None if by is None else [oid, by]
        return source

    def _refresh_shadow(self):
        self._shadow = {oid: self.scene.objects[oid]._shape
                        for oid in self.scene._order}
        self._note_shadow = self._note_state()

    def _note_state(self):
        # The same note fields as native layout files. Typography and position
        # are scalar values, so a copy also detects in-place Properties edits.
        return {lay.id: [vars(note).copy() for note in lay.notes]
                for lay in self.scene.layouts}

    @staticmethod
    def _encode(value):
        if value is None:
            return None
        if isinstance(value, str):
            return {"s": value}
        if isinstance(value, (int, float)):
            return {"n": float(value)}
        if isinstance(value, dict):
            return {"data": value}
        if isinstance(value, (list,)):
            return {"ids": [o if isinstance(o, str) else o.id
                            for o in value]}
        return {"p": [float(c) for c in value][:3]}

    @staticmethod
    def _current_cp(ctx):
        try:
            return _cp_dict(ctx.cplane)
        except Exception:                                  # noqa: BLE001
            return None

    @staticmethod
    def _current_aim(ctx):
        """The (base, direction) pair a typed number would run along."""
        try:
            aim = ctx.aim_direction()
        except Exception:                                  # noqa: BLE001
            return None
        if aim is None:
            return None
        base, d = aim
        return [[round(float(v), 9) for v in base],
                [round(float(v), 9) for v in d]]

    def _write(self, event: dict):
        # one choke point, so the flag can never disagree with the file
        if event["ev"] in _WORK:
            self._recorded = True
        event["t"] = round(time.time(), 3)
        self._f.write(json.dumps(event) + "\n")
