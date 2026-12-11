"""Reading a big STEP file in a process of its own.

OpenCascade reads and converts a STEP file in two long calls that hold the
interpreter throughout, so on the interface thread the window stopped
answering until Windows offered to close it, and a thread of our own would
hold it just the same. A spawned process reads the file instead and sends
its parts back while the window keeps drawing its card and hears Cancel.

The geometry comes back as one binary compound, every definition's shape
first and then every placed part, so a part placed many times is still one
piece of geometry here, as it was there.
"""

from __future__ import annotations

import multiprocessing as mp
import os

from .progress import Progress

# Below this a file reads in about the time the process takes to start
MIN_PROCESS_BYTES = 4 * 1024 * 1024


def wanted(path: str) -> bool:
    from ..utils.spawn import spawn_executable
    if os.environ.get("BYRD3D_STEP_IN_PROCESS") == "1":
        return False
    if spawn_executable() is None:
        return False
    try:
        return os.path.getsize(path) >= MIN_PROCESS_BYTES
    except OSError:
        return False


def read(path: str, units: str, notes: list | None, progress=None):
    """What step.import_step_items answers, or ("flat", shapes) for a file
    holding no assembly, read in a spawned process."""
    from ..utils.spawn import spawn_executable
    report = progress or Progress()
    ctx = mp.get_context("spawn")
    ctx.set_executable(spawn_executable())
    receiver, sender = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(path, units, sender), daemon=True)
    proc.start()
    sender.close()
    try:
        stage = (0.01, "Starting the reader…")
        report(*stage)
        while True:
            try:
                if not receiver.poll(0.05):
                    # a heartbeat: the card paints and Cancel is heard
                    report(*stage)
                    continue
                message = receiver.recv()
            except (EOFError, BrokenPipeError):
                raise IOError(f"The STEP reader stopped: {path}") from None
            kind = message[0]
            if kind == "stage":
                stage = (message[1], message[2])
                report(*stage)
            elif kind == "error":
                raise IOError(message[1])
            elif kind == "done":
                _, data, described, said = message
                if notes is not None:
                    notes.extend(said)
                report(0.92, "Unpacking the shapes…")
                return _unpack(data, described)
    finally:
        receiver.close()
        if proc.is_alive():
            proc.terminate()
        proc.join(timeout=2)


def _child(path, units, conn):
    """The spawned reader: read, then send everything in one message."""
    try:
        from . import step

        def stage(fraction, message):
            conn.send(("stage", fraction, message))

        said = []
        reporting = Progress(stage)
        items = step.import_step_items(path, units, said, reporting)
        if items is None:
            items = [(None, shape, {}) for shape in
                     step.import_step(path, units, said, reporting)]
            flat = True
        else:
            flat = False
        stage(0.85, "Handing the shapes over…")
        conn.send(("done", *_pack(items, flat), said))
    except Exception as exc:                                 # noqa: BLE001
        conn.send(("error", f"Could not read STEP file: {exc}"))
    finally:
        conn.close()


def _pack(items, flat: bool):
    """(bytes of one compound, [(name, meta, index)]): the definitions'
    shapes first, each once, then the placed parts; a meta's block names
    its shapes by their place in that compound."""
    from ..core import geometry
    shapes, at = [], {}

    def index(shape):
        key = id(shape)
        if key not in at:
            at[key] = len(shapes)
            shapes.append(shape)
        return at[key]

    described = []
    for name, shape, meta in items:
        own = dict(meta)
        block = meta.get("block")
        if block:
            own["block"] = {**block, "shapes": [index(s)
                                                for s in block["shapes"]]}
        described.append((name, own, None))
    for n, (_name, shape, _meta) in enumerate(items):
        described[n] = (*described[n][:2], index(shape))
    data = geometry.shape_to_bytes(geometry.make_compound(shapes))
    return data, ("flat" if flat else "items", described)


def _unpack(data, described):
    from OCP.TopoDS import TopoDS_Iterator
    from ..core import blocks, geometry
    compound = geometry.shape_from_bytes(data)
    shapes = []
    it = TopoDS_Iterator(compound)
    while it.More():
        shapes.append(blocks.moved(it.Value(), _identity()))
        it.Next()
    kind, rows = described
    if kind == "flat":
        return "flat", [shapes[i] for _name, _meta, i in rows]
    defs = {}
    out = []
    for name, meta, i in rows:
        block = meta.get("block")
        if block:
            # one list per definition, as the importer shares it
            listed = defs.setdefault(block["id"],
                                     [shapes[k] for k in block["shapes"]])
            meta = {**meta, "block": {**block, "shapes": listed}}
        out.append((name, shapes[i], meta))
    return "items", out


def _identity():
    from OCP.gp import gp_Trsf
    return gp_Trsf()
