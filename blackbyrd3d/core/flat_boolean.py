"""Booleans in a plane: closed planar curves and flat surfaces.

Each object becomes the planar face it covers, the boolean runs on those
faces, and the result comes back as surfaces or, when only curves went
in, as curves again. Shared by the boolean commands, BooleanSplit and the
scripting API, so all of them read a curve or a flat surface the same way.
"""

from __future__ import annotations

from . import geometry as g


def region(shape, kind: str):
    """`shape` as a planar face on a true plane, or None if it is not flat.

    A closed planar curve becomes the face it bounds. A flat surface stays
    as it is when its faces already sit on a plane, and is rebuilt from
    its outline when it is a flat NURBS, since coplanar booleans want the
    same kind of surface on both sides.
    """
    try:
        if kind == "curve":
            if not g.is_closed_curve(shape):
                return None
            return g.planar_face(shape)
        if kind not in ("surface", "compound"):
            return None
        faces = g.faces_of(shape)
        if not faces or g.flat_normal(shape) is None:
            return None
        try:
            for f in faces:
                g.face_normal(f)
            return shape
        except g.GeometryError:
            regions = g.planar_regions(g.free_boundaries(shape))
            return regions[0] if len(regions) == 1 else g.make_compound(
                regions)
    except g.GeometryError:
        return None


def regions_of(objs) -> dict | None:
    """{id: face} for a boolean in the plane, or None for one in space.

    It is in the plane when every object is flat and either they share a
    plane or a curve is among them. Flat surfaces on different planes
    still join in space the way they always did.
    """
    out = {}
    for o in objs:
        face = region(o.shape, o.kind)
        if face is None:
            return None
        out[o.id] = face
    if any(o.kind == "curve" for o in objs):
        return out
    return out if len(coplanar(objs, out)) == len(objs) else None


def coplanar(objs, faces: dict) -> list:
    """The objects whose face lies on the first one's plane."""
    normal = g.flat_normal(faces[objs[0].id])
    origin = g.centroid(faces[objs[0].id])
    kept = []
    for o in objs:
        n = g.flat_normal(faces[o.id])
        off = sum((a - b) * k for a, b, k in
                  zip(g.centroid(faces[o.id]), origin, normal))
        if (n is not None and abs(abs(sum(a * b for a, b in zip(n, normal)))
                                  - 1.0) <= 1e-6 and abs(off) <= g.tol()):
            kept.append(o)
    return kept


def pieces(shape, as_curves: bool) -> list:
    """A flat result as separate objects: one surface per face, or with
    `as_curves` one curve per outline, outer loops before holes."""
    shape = g.merge_coplanar_faces(shape)
    if not as_curves:
        return g.faces_of(shape)
    wires = g.free_boundaries(shape)
    wires.sort(key=lambda w: -g.surface_area(g.planar_face(w)))
    return wires
