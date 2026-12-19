"""Files attached by link: a block definition whose geometry stays in its
own file and is read from there each time the drawing opens.

The drawing keeps only where the file is, how big it was and when it
changed, and where each of its copies stands. A point cloud of a hundred
million points costs the drawing a few hundred bytes.
"""

from __future__ import annotations

import os

import numpy as np


def link_info(path: str) -> dict:
    """What the drawing remembers of an attached file."""
    path = os.path.abspath(path)
    stat = os.stat(path)
    return {"path": path, "size": stat.st_size, "mtime": stat.st_mtime}


def to_json(link: dict, project: str | None) -> dict:
    """The link as a file keeps it: its path relative to the drawing too,
    so a project folder moved or synced elsewhere still finds its files."""
    out = dict(link)
    out.pop("rel", None)
    if project:
        try:
            out["rel"] = os.path.relpath(
                link["path"], os.path.dirname(os.path.abspath(project)))
        except ValueError:      # another drive on Windows
            pass
    return out


def resolve(link: dict, project: str | None) -> str | None:
    """Where the attached file is now: beside the drawing as it was, or at
    its old absolute path, or None when it is at neither."""
    found = []
    if link.get("rel") and project:
        found.append(os.path.join(os.path.dirname(os.path.abspath(project)),
                                  link["rel"]))
    if link.get("path"):
        found.append(link["path"])
    for path in found:
        if os.path.isfile(path):
            return os.path.normpath(os.path.abspath(path))
    return None


def read_definition(path: str, units: str, read=None) -> dict:
    """The block definition an attached file makes: every object in it, each
    with its name and the colour it shows in.

    `read(scene, path)` reads the file into a scene, by default
    `import_file`; the app passes one that shows progress. What was read
    once is kept in the cache, so the next open of the drawing reads it
    from there instead of from a slow format such as E57."""
    cached = _from_cache(path, units)
    if cached is not None:
        return cached
    from ..core.scene import Scene
    from . import import_file
    scene = Scene()
    scene.units = units
    if read is None:
        import_file(scene, path)
    else:
        read(scene, path)
    shapes, names, colors = [], [], []
    for obj in scene.all():
        if obj.kind == "picture":
            continue
        shapes.append(obj.shape)
        names.append(obj.name)
        # a scan keeps its own colours rather than its layer's
        colors.append(tuple(obj.color) if obj.color
                      else None if obj.kind == "pointcloud"
                      else tuple(scene.layers.get(obj.layer_id).color))
    if not shapes:
        raise ValueError(f"{os.path.basename(path)} holds nothing to attach.")
    name = os.path.splitext(os.path.basename(path))[0]
    definition = {"name": name, "shapes": shapes, "names": names,
                  "colors": colors, "link": link_info(path)}
    try:
        _to_cache(path, units, definition)
    except Exception:                                      # noqa: BLE001
        pass        # a full disk or a read-only cache costs only speed
    return definition


# -------------------------------------------------------------- the cache

# A drawing of our own reads as fast as its cached copy would.
_UNCACHED = (".byrd", ".serp")
CACHE_LIMIT = 20 * 1024 ** 3
_CACHE_FORMAT = 1


def cache_dir() -> str:
    return os.environ.get("BYRD3D_LINK_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")),
        "blackbyrd3d", "links")


def _cache_paths(path: str, units: str) -> tuple[str, str] | None:
    """(cached drawing, its index) for the file as it is now, in these
    units, read by this release; None for a file not worth caching."""
    if path.lower().endswith(_UNCACHED):
        return None
    import hashlib
    from .. import __version__
    stat = os.stat(path)
    key = "|".join((os.path.normcase(os.path.abspath(path)),
                    str(stat.st_size), str(stat.st_mtime_ns), units,
                    __version__, str(_CACHE_FORMAT)))
    stem = os.path.join(cache_dir(),
                        hashlib.sha1(key.encode("utf-8")).hexdigest())
    return stem + ".byrd", stem + ".json"


def _from_cache(path: str, units: str) -> dict | None:
    import json
    try:
        found = _cache_paths(path, units)
        if found is None or not all(os.path.isfile(p) for p in found):
            return None
        drawing, index = found
        with open(index, encoding="utf-8") as f:
            kept = json.load(f)
        from ..core.scene import Scene
        from . import native
        scene = Scene()
        scene.units = units
        native.load_scene(scene, drawing)
        by_id = {o.id: o.shape for o in scene.all()}
        shapes = [by_id.get(i) for i in kept["ids"]]
        if any(s is None for s in shapes):
            return None
        for p in found:
            os.utime(p)     # recently used, so the last to be cleared
    except Exception:                                      # noqa: BLE001
        return None
    return {"name": os.path.splitext(os.path.basename(path))[0],
            "shapes": shapes, "names": kept["names"],
            "colors": [tuple(c) if c else None for c in kept["colors"]],
            "link": link_info(path)}


def _to_cache(path: str, units: str, definition: dict):
    import json
    found = _cache_paths(path, units)
    if found is None:
        return
    drawing, index = found
    os.makedirs(cache_dir(), exist_ok=True)
    from ..core.scene import Scene
    from . import native
    scene = Scene()
    scene.units = units
    ids = []
    with scene.batched():
        for n, shape in enumerate(definition["shapes"]):
            ids.append(scene.add(shape, obj_id=f"m{n:06d}").id)
    native.save_scene(scene, drawing, display_meshes=False)
    tmp = index + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"source": os.path.abspath(path), "ids": ids,
                   "names": definition["names"],
                   "colors": [list(c) if c else None
                              for c in definition["colors"]]}, f)
    os.replace(tmp, index)
    _prune(keep=drawing)


def _prune(keep: str, limit: int | None = None):
    """The least recently used cached files cleared until the cache fits
    in `limit`."""
    limit = CACHE_LIMIT if limit is None else limit
    folder = cache_dir()
    entries = []
    for name in os.listdir(folder):
        if name.endswith(".byrd"):
            full = os.path.join(folder, name)
            stat = os.stat(full)
            entries.append((stat.st_mtime, stat.st_size, full))
    total = sum(size for _t, size, _p in entries)
    for _t, size, full in sorted(entries):
        if total <= limit:
            break
        if os.path.samefile(full, keep):
            continue
        for p in (full, full[:-len(".byrd")] + ".json"):
            try:
                os.remove(p)
            except OSError:
                pass
        total -= size


def placed(base, matrix):
    """A copy of the definition shape `base` placed by `matrix`, for the
    shapes a kernel location cannot place: clouds, meshes, annotation.
    At the identity it is `base` itself, so a scan attached where it was
    surveyed is in memory once."""
    from ..core import blocks
    shape = blocks.place(base, matrix)
    if shape is not None:
        return shape
    if np.allclose(matrix, np.eye(4), rtol=0.0, atol=1e-12):
        return base
    from ..core import geometry as g
    return g.apply_matrix(base, matrix)


_SAMPLES = 256


def _points(shape):
    """The points a cloud or mesh is made of, in world coordinates and in
    the order a transform keeps, or None for any other shape."""
    from ..core.mesh import MeshShape
    from ..core.pointcloud import PointCloudShape
    if isinstance(shape, PointCloudShape):
        return shape.local, shape.origin
    if isinstance(shape, MeshShape):
        return shape.vertices, np.zeros(3)
    return None


def matrix_between(base, shape) -> np.ndarray | None:
    """The 4x4 matrix that takes the cloud or mesh `base` to `shape`, or
    None when `shape` is not `base` moved, turned or scaled, as when
    points were taken out of it."""
    if shape is base:
        return np.eye(4)
    a, b = _points(base), _points(shape)
    if a is None or b is None or type(base) is not type(shape):
        return None
    (pa, oa), (pb, ob) = a, b
    n = len(pa)
    if n != len(pb) or n < 4:
        return None
    idx = np.unique(np.linspace(0, n - 1, min(n, _SAMPLES)).astype(np.int64))
    src = np.asarray(pa[idx], np.float64)
    dst = np.asarray(pb[idx], np.float64)
    # Centred first, which keeps survey coordinates out of the solve.
    cs, cd = src.mean(axis=0), dst.mean(axis=0)
    linear, _res, rank, _sv = np.linalg.lstsq(src - cs, dst - cd, rcond=None)
    if rank < 3:
        return None
    linear = linear.T
    fit = (src - cs) @ linear.T + cd
    extent = float(np.ptp(dst, axis=0).max()) or 1.0
    if np.abs(fit - dst).max() > 1e-5 * extent + 1e-6:
        return None
    matrix = np.eye(4)
    matrix[:3, :3] = linear
    # world = local + origin on both sides
    matrix[:3, 3] = (cd + ob) - linear @ (cs + oa)
    return matrix


def placement(scene, obj) -> np.ndarray | None:
    """Where an attached file's member `obj` places its definition shape,
    or None when it is not a placed copy of it any more."""
    bd = scene.block_defs.get(obj.block_id)
    if not bd or not bd.get("link") or obj.block_member is None:
        return None
    shapes = bd.get("shapes", ())
    if not 0 <= obj.block_member < len(shapes):
        return None
    found = scene.instance_base(obj)
    if found is not None:
        return found[1]
    return matrix_between(shapes[obj.block_member], obj.shape)


def changed(link: dict, path: str) -> bool:
    """Whether the file at `path` is no longer the one the link read."""
    try:
        stat = os.stat(path)
    except OSError:
        return False
    return (stat.st_size != link.get("size")
            or stat.st_mtime != link.get("mtime"))


def relink(scene, bid: str, path: str, read=None) -> int:
    """Attached block `bid` read from `path` instead, a file that went
    missing or one that changed: every copy keeps where it stands, its
    layer and its group. A copy that has geometry of its own by now, as a
    scan with points taken out, stays as it is. Returns the copies placed."""
    from ..commands.organize import place_block
    from ..core import blocks
    definition = read_definition(path, scene.units, read)
    copies = {}
    kept = scene.unresolved_links.get(bid)
    if kept is not None:
        name = kept["def"]["name"]
        for od in kept["objects"]:
            key = od.get("group") or od.get("id")
            copies.setdefault(key, (blocks.unflat(od["instance"]["matrix"]),
                                    od.get("layer"), od.get("group")))
    else:
        name = scene.block_defs[bid]["name"]
        for obj in [o for o in scene.all() if o.block_id == bid]:
            matrix = placement(scene, obj)
            if matrix is None:
                scene.update(obj.id, block_member=None)
                continue
            copies.setdefault(obj.group_id or obj.id,
                              (matrix, obj.layer_id, obj.group_id))
            scene.remove(obj.id)
    scene.unresolved_links.pop(bid, None)
    scene.block_defs[bid] = {**definition, "name": name}
    layers = {la.id for la in scene.layers.all()}
    for matrix, layer, group in copies.values():
        if layer not in layers:
            layer = None
        place_block(scene, bid, matrix, layer_id=layer, group_id=group)
    scene.notify("objects")
    return len(copies)


def embed(scene, bid: str):
    """Attached block `bid` kept in the drawing from now on, as any other
    block: its geometry is saved with the drawing and its file no longer
    read. The copies stay as they are; those of a scan or a mesh are
    copies of their own, as such copies of any block are."""
    from ..core import blocks
    bd = scene.block_defs[bid]
    scene.block_defs[bid] = {k: v for k, v in bd.items() if k != "link"}
    for obj in scene.all():
        if (obj.block_id == bid and obj.block_member is not None
                and not blocks.shareable(obj.shape)):
            scene.update(obj.id, block_member=None)
    scene.notify("objects")
