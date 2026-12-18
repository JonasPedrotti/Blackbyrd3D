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
    `import_file`; the app passes one that shows progress."""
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
    return {"name": name, "shapes": shapes, "names": names, "colors": colors,
            "link": link_info(path)}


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
