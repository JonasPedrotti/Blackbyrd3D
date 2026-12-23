"""How finely the mesh formats (STL, OBJ, 3MF, FBX) mesh a shape."""

from __future__ import annotations

from contextlib import contextmanager

from ..core.tessellate import FACE_ANGLE, default_deflection, tessellate

# Multipliers on the adaptive display deflection: smaller is finer.
QUALITY = {
    "draft": 2.5,
    "standard": 1.0,
    "fine": 0.25,
    "ultra": 0.1,
}
MESH_EXTS = (".stl", ".obj", ".3mf", ".fbx")

_kept: dict | None = None


@contextmanager
def meshes_kept():
    """Inside, a shape is meshed once per quality: the preview, the file
    size and the export itself share it."""
    global _kept
    outer = _kept
    _kept = {} if outer is None else outer
    try:
        yield
    finally:
        _kept = outer


def export_mesh(shape, quality: str = "standard",
                deflection: float | None = None):
    """The DisplayMesh an export writes for `shape`. An explicit
    `deflection` (chord tolerance in model units) overrides `quality`."""
    if _kept is not None:
        key = (id(shape), quality, deflection)
        held = _kept.get(key)
        if held is None or held[0] is not shape:
            held = _kept[key] = (shape, _meshed(shape, quality, deflection))
        return held[1]
    return _meshed(shape, quality, deflection)


def _meshed(shape, quality, deflection):
    factor = QUALITY.get(quality, 1.0)
    defl = (deflection if deflection is not None
            else default_deflection(shape) * factor)
    # coarser presets loosen the angle too, or it alone would set the mesh
    return tessellate(_unmeshed(shape), defl, FACE_ANGLE * max(factor, 1.0))


def _unmeshed(shape):
    """The shape without the mesh OpenCascade keeps on it: a finer one left
    there by the display or an earlier export is reused for any coarser
    request, so Draft came out as fine as Ultra."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    # our own shapes (text, hatch, dimensions) mesh themselves
    if not type(shape).__module__.endswith(".TopoDS"):
        return shape
    return BRepBuilderAPI_Copy(shape, False, False).Shape()
